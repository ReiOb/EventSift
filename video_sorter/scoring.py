"""Video lietderības vērtēšana (0–100) ar izskaidrojamiem apakšvērtējumiem."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

# Apklusina OpenCV/FFmpeg dekodera paziņojumus (jāiestata pirms cv2 importa)
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")

from .models import SubScores, VideoMetadata

WEIGHT_KEYS = ("technical", "duration", "motion", "sharpness", "exposure")


class AnalysisError(RuntimeError):
    """Neizdevās analizēt kadrus."""


# ---------- tīrās vērtēšanas funkcijas (testējamas bez OpenCV) ----------

def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def trapezoid(x: float, zero_low: float, full_low: float, full_high: float, zero_high: float) -> float:
    """0 ārpus (zero_low, zero_high), 1 intervālā [full_low, full_high], lineāri starp tiem."""
    if x <= zero_low or x >= zero_high:
        return 0.0
    if full_low <= x <= full_high:
        return 1.0
    if x < full_low:
        return (x - zero_low) / (full_low - zero_low)
    return (zero_high - x) / (zero_high - full_high)


def score_technical(width: int, height: int, bitrate: int, tcfg: dict) -> float:
    ref_px = tcfg["ref_width"] * tcfg["ref_height"]
    res = min(1.0, (width * height) / ref_px) if ref_px else 0.0
    if bitrate <= 0:
        return clamp(100 * res)
    br = min(1.0, bitrate / (tcfg["ref_bitrate_mbps"] * 1_000_000))
    share = tcfg["resolution_share"]
    return clamp(100 * (share * res + (1 - share) * br))


def score_duration(seconds: float, dcfg: dict) -> float:
    lo, i_lo, i_hi, hi = dcfg["min_ok"], dcfg["ideal_min"], dcfg["ideal_max"], dcfg["max_ok"]
    if seconds <= 0:
        return 0.0
    if seconds < lo:
        return 40.0 * seconds / lo
    if seconds < i_lo:
        return 40.0 + 60.0 * (seconds - lo) / (i_lo - lo)
    if seconds <= i_hi:
        return 100.0
    if seconds <= hi:
        return 100.0 - 60.0 * (seconds - i_hi) / (hi - i_hi)
    return max(10.0, 40.0 * hi / seconds)


def score_sharpness(variances: list, scfg: dict) -> Optional[float]:
    """Laplacian variance mediāna, logaritmiski normēta pret ref_variance."""
    if not variances:
        return None
    v = sorted(variances)[len(variances) // 2]
    return clamp(100 * math.log1p(v) / math.log1p(scfg["ref_variance"]))


def score_motion(diffs: list, mcfg: dict) -> Optional[float]:
    """Vidējā kadru starpība (0–255 skalā) -> trapecveida vērtējums."""
    if not diffs:
        return None
    m = sum(diffs) / len(diffs)
    return 100 * trapezoid(m, mcfg["zero_low"], mcfg["full_low"], mcfg["full_high"], mcfg["zero_high"])


def score_exposure(brightness: list, ecfg: dict) -> Optional[float]:
    if not brightness:
        return None
    vals = [trapezoid(b, ecfg["zero_low"], ecfg["full_low"], ecfg["full_high"], ecfg["zero_high"])
            for b in brightness]
    return 100 * sum(vals) / len(vals)


def score_photo_technical(width: int, height: int, ptcfg: dict) -> float:
    ref_px = float(ptcfg.get("ref_megapixels", 12.0)) * 1_000_000.0
    if ref_px <= 0 or width <= 0 or height <= 0:
        return 0.0
    return clamp(100.0 * min(1.0, (width * height) / ref_px))


def compute_subscores(meta: VideoMetadata, stats: Optional[dict], cfg: dict) -> SubScores:
    """stats = {'sharpness': [...], 'brightness': [...], 'motion': [...]} vai None."""
    sc = cfg["scoring"]
    if meta.media_type == "photo":
        sub = SubScores(
            technical=score_photo_technical(meta.width, meta.height, sc.get("photo_technical", {})),
            duration=None,
            motion=None,
        )
        if stats:
            sub.sharpness = score_sharpness(stats.get("sharpness", []), sc["sharpness"])
            if sc.get("use_exposure", True):
                sub.exposure = score_exposure(stats.get("brightness", []), sc["exposure"])
        return sub

    sub = SubScores(
        technical=score_technical(meta.width, meta.height, meta.bitrate, sc["technical"]),
        duration=score_duration(meta.duration, sc["duration"]),
    )
    if stats:
        sub.sharpness = score_sharpness(stats.get("sharpness", []), sc["sharpness"])
        sub.motion = score_motion(stats.get("motion", []), sc["motion"])
        if sc.get("use_exposure", True):
            sub.exposure = score_exposure(stats.get("brightness", []), sc["exposure"])
    return sub


def compute_total(sub: SubScores, cfg: dict) -> float:
    """Svērtais vidējais; trūkstošie/izslēgtie rādītāji tiek izlaisti un svari pārnormēti."""
    sc = cfg["scoring"]
    weights = sc["weights"]
    use_exp = sc.get("use_exposure", True)
    values = sub.to_dict()
    num = den = 0.0
    for key in WEIGHT_KEYS:
        if key == "exposure" and not use_exp:
            continue
        val, w = values.get(key), float(weights.get(key, 0))
        if val is None or w <= 0:
            continue
        num += w * val
        den += w
    return round(num / den, 1) if den > 0 else 0.0


def recompute_scores(items: list, cfg: dict) -> None:
    """Pārrēķina kopējo vērtējumu no jau saglabātajiem apakšvērtējumiem (<1 ms, bez kadru lasīšanas)."""
    for it in items:
        it.score = compute_total(it.subscores, cfg)


# ---------- kadru analīze ----------

def _quiet_cv2():
    import cv2
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
    except AttributeError:
        pass
    return cv2


def _accumulate(gray, prev, sharp: list, bright: list, motion: list) -> None:
    cv2 = _quiet_cv2()
    sharp.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
    bright.append(float(gray.mean()))
    if prev is not None:
        motion.append(float(cv2.absdiff(gray, prev).mean()))


def analyze_frames(path, acfg: dict) -> dict:
    """Paņem ~sample_fps kadrus sekundē (ne vairāk kā max_frames, vienmērīgi pa visu video).

    Atgriež sarakstus: asums (Laplacian variance), spilgtums, kustība (kadru starpība).
    """
    cv2 = _quiet_cv2()
    import numpy as np

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise AnalysisError(f"OpenCV nevar atvērt failu: {path}")
    sharp, bright, motion = [], [], []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if total <= 0 or fps <= 0:
            raise AnalysisError(f"Nevar noteikt kadru skaitu/FPS: {path}")
        seconds = total / fps
        n = int(max(2, min(acfg["max_frames"], seconds * acfg["sample_fps"])))
        n = min(n, total)
        positions = np.linspace(0, max(total - 2, 0), n).astype(int)
        prev = None
        for pos in positions:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(pos))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            if w > acfg["resize_width"]:
                scale = acfg["resize_width"] / w
                frame = cv2.resize(frame, (acfg["resize_width"], max(1, int(h * scale))),
                                   interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            _accumulate(gray, prev, sharp, bright, motion)
            prev = gray
    finally:
        cap.release()
    if not sharp:
        raise AnalysisError(f"Neizdevās nolasīt nevienu kadru: {path}")
    return {"sharpness": sharp, "brightness": bright, "motion": motion}


def ffmpeg_from_ffprobe(ffprobe_cmd: str) -> str:
    """Atrod ffmpeg izpildfailu blakus ffprobe vai sistēmas PATH."""
    p = Path(ffprobe_cmd)
    if p.parent != Path("."):
        candidate = p.with_name(p.name.replace("ffprobe", "ffmpeg"))
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg") or "ffmpeg"


def target_size(width: int, height: int, max_width: int) -> tuple:
    """Izvades izmērs (pāra skaitļi) kadru analīzei."""
    out_w = min(max_width, width)
    out_w -= out_w % 2
    out_w = max(out_w, 2)
    out_h = max(2, int(round(height * out_w / width / 2)) * 2)
    return out_w, out_h


def analyze_frames_ffmpeg(path, acfg: dict, ffmpeg_cmd: str, width: int, height: int,
                          duration: float) -> dict:
    """Kadru analīze caur ffmpeg (~sample_fps kadri/s).

    Īsiem video veic vienu secīgu dekodēšanu; gariem video (> max_frames / sample_fps)
    atlasa vienmērīgi izvietotus 1 s logus ar ātro -ss meklēšanu, lai nelasītu simtiem MB
    un lai kustība vienmēr tiktu mērīta ~1/sample_fps sekunžu solī.
    """
    import numpy as np

    if width <= 0 or height <= 0:
        raise AnalysisError(f"Nav izšķirtspējas ffmpeg analīzei: {path}")
    out_w, out_h = target_size(width, height, acfg["resize_width"])
    sample_fps = float(acfg["sample_fps"])
    max_frames = int(acfg["max_frames"])
    frame_size = out_w * out_h

    # Garš video -> ātrie meklēšanas logi (katrā logā 2 kadri ar sample_fps soli)
    if duration > 0 and sample_fps > 0 and (duration * sample_fps) > (max_frames * 1.25):
        n_windows = max(3, min(10, max_frames // 2))
        margin = min(1.5, duration * 0.05)
        hi = max(margin, duration - max(1.5 / sample_fps, margin))
        starts = np.linspace(margin, hi, n_windows)
        vf = f"yadif=0:-1:1,fps={sample_fps:.5f},scale={out_w}:{out_h},format=gray"
        sharp, bright, motion = [], [], []
        for ss in starts:
            cmd = [ffmpeg_cmd, "-v", "error", "-noautorotate", "-ss", f"{float(ss):.2f}",
                   "-i", str(path), "-an", "-vf", vf, "-frames:v", "2", "-f", "rawvideo", "-"]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=120)
            except FileNotFoundError as exc:
                raise AnalysisError("ffmpeg nav atrasts (jābūt blakus ffprobe).") from exc
            except subprocess.TimeoutExpired:
                continue
            k = len(proc.stdout) // frame_size
            if k <= 0:
                continue
            chunk = np.frombuffer(proc.stdout[: k * frame_size], dtype=np.uint8).reshape(k, out_h, out_w)
            prev = None
            for gray in chunk:
                _accumulate(gray, prev, sharp, bright, motion)
                prev = gray
        if sharp:
            return {"sharpness": sharp, "brightness": bright, "motion": motion}

    fps = sample_fps
    if duration > 0:
        fps = min(fps, max_frames / duration)
        fps = max(fps, 2.0 / duration)  # vismaz 2 kadri kustības aprēķinam
    vf = f"yadif=0:-1:1,fps={fps:.5f},scale={out_w}:{out_h},format=gray"
    cmd = [ffmpeg_cmd, "-v", "error", "-noautorotate", "-i", str(path), "-an",
           "-vf", vf, "-frames:v", str(max_frames + 5), "-f", "rawvideo", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=900)
    except FileNotFoundError as exc:
        raise AnalysisError("ffmpeg nav atrasts (jābūt blakus ffprobe).") from exc
    except subprocess.TimeoutExpired as exc:
        raise AnalysisError(f"ffmpeg pārsniedza laika limitu: {path}") from exc
    n = len(proc.stdout) // frame_size
    if n == 0:
        err = proc.stderr.decode("utf-8", "replace").strip()[:200]
        raise AnalysisError(f"ffmpeg neatgrieza kadrus: {path} ({err})")
    data = np.frombuffer(proc.stdout[: n * frame_size], dtype=np.uint8).reshape(n, out_h, out_w)
    sharp, bright, motion, prev = [], [], [], None
    for gray in data:
        _accumulate(gray, prev, sharp, bright, motion)
        prev = gray
    return {"sharpness": sharp, "brightness": bright, "motion": motion}


def analyze_video(path, meta: VideoMetadata, acfg: dict, ffmpeg_cmd: str) -> dict:
    """Izvēlas kadru analīzes metodi: backend = auto | opencv | ffmpeg.

    auto: .mts/.avi/.mkv u.c. (acfg['ffmpeg_extensions']) -> ffmpeg, pārējie -> OpenCV;
    ja pirmā metode neizdodas, tiek mēģināta otra.
    """
    backend = acfg.get("backend", "auto")
    ext = Path(path).suffix.lower()

    def via_opencv():
        return analyze_frames(path, acfg)

    def via_ffmpeg():
        return analyze_frames_ffmpeg(path, acfg, ffmpeg_cmd, meta.width, meta.height, meta.duration)

    if backend == "opencv":
        order = [via_opencv]
    elif backend == "ffmpeg":
        order = [via_ffmpeg]
    elif ext in [e.lower() for e in acfg.get("ffmpeg_extensions", [])]:
        order = [via_ffmpeg, via_opencv]
    else:
        order = [via_opencv, via_ffmpeg]
    last = None
    for fn in order:
        try:
            return fn()
        except Exception as exc:
            last = exc
    raise AnalysisError(str(last))
