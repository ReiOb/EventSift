"""Metadatu iegūšana ar ffprobe (subprocess + JSON)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .models import VideoMetadata

FFPROBE_MISSING_MSG = (
    "ffprobe nav atrasts. Instalē FFmpeg un pievieno mapi 'bin' sistēmas PATH "
    "(pārbaude: ffprobe -version), vai norādi ceļu config.yaml → ffprobe_path."
)


class FfprobeNotFoundError(RuntimeError):
    """ffprobe nav atrasts."""


class MetadataError(RuntimeError):
    """Neizdevās nolasīt metadatus (bojāts fails vai nav video straumes)."""


def find_ffprobe(custom_path: Optional[str] = None) -> str:
    if custom_path:
        if Path(custom_path).is_file():
            return str(custom_path)
        raise FfprobeNotFoundError(f"Norādītais ffprobe ceļš neeksistē: {custom_path}")
    found = shutil.which("ffprobe")
    if not found:
        raise FfprobeNotFoundError(FFPROBE_MISSING_MSG)
    return found


def run_ffprobe(path, ffprobe_cmd: str = "ffprobe", timeout: int = 60) -> dict:
    cmd = [ffprobe_cmd, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as exc:
        raise FfprobeNotFoundError(FFPROBE_MISSING_MSG) from exc
    except subprocess.TimeoutExpired as exc:
        raise MetadataError(f"ffprobe pārsniedza laika limitu: {path}") from exc
    if proc.returncode != 0:
        raise MetadataError(f"Fails bojāts vai nelasāms: {path} ({proc.stderr.strip()[:200]})")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise MetadataError(f"Nederīga ffprobe izvade: {path}") from exc


def parse_creation_time(value: Optional[str]) -> Optional[datetime]:
    """Pārvērš ffprobe laika tekstu par lokālo datetime bez laika joslas."""
    if not value:
        return None
    value = value.split(";")[0]  # dažiem failiem ir "laiks1;laiks2"
    s = value.strip().replace("Z", "+00:00")
    s = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), s, count=1)
    dt = None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.year < 1990:  # tipiski 1904/1970 = "nav iestatīts"
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone().replace(tzinfo=None)
        except (OSError, OverflowError, ValueError):
            dt = dt.replace(tzinfo=None)
    return dt


_ISO6709 = re.compile(r"^\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")
_AVCHD_MDPM_UUID = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66")
_FILENAME_PATTERNS = (
    # WhatsApp Video 2026-08-24 at 11.37.23.mp4 / Screen Recording 2024-05-01 at 09.12.05.mov
    re.compile(r"(20\d{2})-(\d{2})-(\d{2})\D+(?:at\s+)?(\d{2})[.:-](\d{2})[.:-](\d{2})", re.I),
    # VID_20240501_142300.mp4 / PXL_20240501_142300123.mp4 / 20240501_142300.mp4
    re.compile(r"(?:^|\D)(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})(?:\D|$)"),
)


def _bcd(byte_val: int) -> int:
    return ((byte_val >> 4) * 10) + (byte_val & 0x0F)


def parse_avchd_mdpm_datetime(raw: bytes) -> Optional[datetime]:
    """Nolasa uzņemšanas datumu/laiku no AVCHD (.MTS/.M2TS/.TS) H.264 SEI MDPM bloka.

    AVCHD kameras (Sony, Panasonic, Canon) nesaglabā creation_time MP4 tagos, bet gan
    BCD kodētos H.264 SEI blokos (0x18 un 0x19), kas bieži ir sadalīti starp 192 baitu TS paketēm.
    """
    if len(raw) < 384:
        return None
    if raw[4] == 0x47 and raw[196] == 0x47:
        pkt_size, sync_off = 192, 4
    elif raw[0] == 0x47 and raw[188] == 0x47:
        pkt_size, sync_off = 188, 0
    else:
        return None

    pids: dict[int, bytearray] = {}
    for pos in range(0, len(raw) - pkt_size + 1, pkt_size):
        pkt = raw[pos + sync_off : pos + pkt_size]
        if pkt[0] != 0x47:
            continue
        pid = ((pkt[1] & 0x1F) << 8) | pkt[2]
        if pid in (0x0000, 0x0001, 0x001F, 0x1FFF):
            continue
        afc = (pkt[3] >> 4) & 0x03
        idx = 4 + (1 + pkt[4] if afc in (2, 3) and len(pkt) > 4 else 0)
        if afc in (1, 3) and idx < len(pkt):
            buf = pids.setdefault(pid, bytearray())
            if len(buf) < 98304:
                buf.extend(pkt[idx:])

    for buf in pids.values():
        clean = bytes(buf).replace(b"\x00\x00\x03", b"\x00\x00")
        loc = clean.find(_AVCHD_MDPM_UUID + b"MDPM")
        if loc == -1 or loc + 21 > len(clean):
            continue
        pos = loc + 20
        count = clean[pos]
        pos += 1
        tag18 = tag19 = None
        for _ in range(count):
            if pos + 5 > len(clean):
                break
            tag, payload = clean[pos], clean[pos + 1 : pos + 5]
            pos += 5
            if tag == 0x18:
                tag18 = payload
            elif tag == 0x19:
                tag19 = payload
        if tag18 and tag19:
            year = _bcd(tag18[1]) * 100 + _bcd(tag18[2])
            month = _bcd(tag18[3])
            day, hour, minute, sec = (_bcd(b) for b in tag19)
            try:
                dt = datetime(year, month, day, hour, minute, sec)
                return dt if dt.year >= 1990 else None
            except ValueError:
                return None
    return None


def read_avchd_datetime(path: Path) -> Optional[datetime]:
    if path.suffix.lower() not in (".mts", ".m2ts", ".ts"):
        return None
    try:
        with open(path, "rb") as f:
            return parse_avchd_mdpm_datetime(f.read(262144))
    except OSError:
        return None


def parse_filename_datetime(filename: str) -> Optional[datetime]:
    """Atpazīst datumu/laiku faila nosaukumā (piem., WhatsApp Video, VID_YYYYMMDD_HHMMSS)."""
    for pat in _FILENAME_PATTERNS:
        m = pat.search(filename)
        if not m:
            continue
        try:
            dt = datetime(*(int(g) for g in m.groups()))
            if dt.year >= 1990:
                return dt
        except ValueError:
            continue
    return None


def parse_gps(tags: dict) -> Optional[tuple]:
    for key in ("com.apple.quicktime.location.iso6709", "location", "location-eng"):
        raw = tags.get(key)
        if not raw:
            continue
        m = _ISO6709.match(raw)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return (lat, lon)
    return None


def _parse_fps(stream: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = stream.get(key) or ""
        try:
            if "/" in raw:
                num, den = raw.split("/")
                if float(den) != 0:
                    val = float(num) / float(den)
                    if val > 0:
                        return round(val, 3)
            elif raw:
                val = float(raw)
                if val > 0:
                    return val
        except ValueError:
            continue
    return 0.0


def _to_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_ffprobe(
    data: dict,
    fallback_time: datetime,
    avchd_time: Optional[datetime] = None,
    filename_time: Optional[datetime] = None,
) -> VideoMetadata:
    """Tīra funkcija: ffprobe JSON -> VideoMetadata (viegli testējama).

    Laika avotu prioritāte:
      1) konteinera/straumes creation_time tags
      2) AVCHD (.MTS/.M2TS) H.264 SEI MDPM laika zīmogs
      3) datums/laiks faila nosaukumā (piem., WhatsApp, VID_YYYYMMDD_HHMMSS)
      4) faila izmaiņu laiks (mtime - garums)
    """
    streams = data.get("streams") or []
    video = None
    for s in streams:
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic"):
            video = s
            break
    if video is None:
        raise MetadataError("Failā nav video straumes.")

    fmt = data.get("format") or {}
    tags: dict = {}
    for source in (fmt.get("tags"), video.get("tags")):
        for k, v in (source or {}).items():
            tags.setdefault(str(k).lower(), str(v))

    duration = _to_float(fmt.get("duration")) or _to_float(video.get("duration"))
    bitrate = int(_to_float(fmt.get("bit_rate")) or _to_float(video.get("bit_rate")))
    if not bitrate and duration > 0 and fmt.get("size"):
        bitrate = int(_to_float(fmt.get("size")) * 8 / duration)

    created = parse_creation_time(tags.get("creation_time"))
    source = "creation_time"
    if created is None and avchd_time is not None:
        created = avchd_time
        source = "avchd_mdpm"
    if created is None and filename_time is not None:
        created = filename_time
        source = "filename"
    if created is None:
        created = fallback_time - timedelta(seconds=duration)
        source = "mtime"

    make = tags.get("com.apple.quicktime.make") or tags.get("make") or tags.get("com.android.manufacturer")
    model = tags.get("com.apple.quicktime.model") or tags.get("model") or tags.get("com.android.model")

    return VideoMetadata(
        creation_time=created,
        time_source=source,
        make=make,
        model=model,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=_parse_fps(video),
        duration=duration,
        bitrate=bitrate,
        codec=video.get("codec_name") or "",
        gps=parse_gps(tags),
    )


def read_metadata(path, ffprobe_cmd: str = "ffprobe") -> VideoMetadata:
    path = Path(path)
    data = run_ffprobe(path, ffprobe_cmd)
    mtime = datetime.fromtimestamp(path.stat().st_mtime)
    return parse_ffprobe(
        data,
        mtime,
        avchd_time=read_avchd_datetime(path),
        filename_time=parse_filename_datetime(path.name),
    )
