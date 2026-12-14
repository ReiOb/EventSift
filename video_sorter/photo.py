"""Fotoattēlu EXIF metadatu nolasīšana, kvalitātes analīze un sērijveida (burst) dublikātu noteikšana."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import ExifTags, Image, ImageOps

from .metadata import MetadataError, parse_filename_datetime
from .models import VideoMetadata

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}

_HEIF_READY = False


def ensure_heif_registered() -> bool:
    """Reģistrē HEIC/HEIF atbalstu Pillow bibliotēkā, ja pillow-heif ir uzstādīts."""
    global _HEIF_READY
    if _HEIF_READY:
        return True
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        _HEIF_READY = True
        return True
    except ImportError:
        return False


def is_photo_path(path, photo_extensions=None) -> bool:
    exts = {e.lower() if e.startswith(".") else "." + e.lower()
            for e in (photo_extensions or PHOTO_EXTENSIONS)}
    return Path(path).suffix.lower() in exts


def parse_exif_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    s = str(value).strip().strip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S%z"):
        try:
            dt = datetime.strptime(s[:19], fmt[:17]) if fmt.endswith("%z") else datetime.strptime(s, fmt)
            return dt if dt.year >= 1990 else None
        except ValueError:
            continue
    return None


def _to_deg(value) -> Optional[float]:
    try:
        d, m, s = (float(x) for x in value)
        return d + (m / 60.0) + (s / 3600.0)
    except Exception:
        return None


def _extract_exif_gps(exif) -> Optional[tuple]:
    gps_ifd = None
    try:
        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
    except Exception:
        gps_ifd = exif.get(34853)
    if not isinstance(gps_ifd, dict) or not gps_ifd:
        return None
    lat = _to_deg(gps_ifd.get(2))
    lon = _to_deg(gps_ifd.get(4))
    if lat is None or lon is None:
        return None
    if str(gps_ifd.get(1, "N")).upper().startswith("S"):
        lat = -lat
    if str(gps_ifd.get(3, "E")).upper().startswith("W"):
        lon = -lon
    if -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0.0 and lon == 0.0):
        return (round(lat, 6), round(lon, 6))
    return None


def _clean_tag_str(val) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip().strip("\x00").strip()
    return s or None


def read_photo_metadata(path) -> VideoMetadata:
    """Nolasa fotoattēla izšķirtspēju, EXIF uzņemšanas laiku, ierīci un GPS."""
    p = Path(path)
    ensure_heif_registered()
    try:
        with Image.open(p) as img:
            fmt_name = (img.format or p.suffix.lstrip(".")).lower()
            exif = img.getexif()
            # Ņemam vērā EXIF orientāciju (5..8 maina platumu un augstumu vietām)
            width, height = img.size
            orientation = exif.get(274)
            if orientation in (5, 6, 7, 8):
                width, height = height, width

            exif_sub = {}
            try:
                exif_sub = exif.get_ifd(ExifTags.IFD.Exif) or {}
            except Exception:
                pass

            raw_dt = (
                exif_sub.get(36867)  # DateTimeOriginal
                or exif_sub.get(36868)  # DateTimeDigitized
                or exif.get(36867)
                or exif.get(306)  # DateTime
            )
            created = parse_exif_datetime(raw_dt)
            source = "exif"
            if created is None:
                fn_dt = parse_filename_datetime(p.name)
                if fn_dt is not None:
                    created, source = fn_dt, "filename"
            if created is None:
                created = datetime.fromtimestamp(p.stat().st_mtime)
                source = "mtime"

            make = _clean_tag_str(exif.get(271))
            model = _clean_tag_str(exif.get(272))
            if make and model and model.lower().startswith(make.lower()):
                make = None  # lai neveidojas "Canon Canon EOS R6"
            gps = _extract_exif_gps(exif)
    except Exception as exc:
        raise MetadataError(f"Neizdevās nolasīt fotoattēlu: {p} ({exc})") from exc

    return VideoMetadata(
        creation_time=created,
        time_source=source,
        media_type="photo",
        make=make,
        model=model,
        width=int(width),
        height=int(height),
        fps=0.0,
        duration=0.0,
        bitrate=0,
        codec=fmt_name,
        gps=gps,
    )


def compute_dhash(gray_img_pil: Image.Image) -> str:
    """Aprēķina 64 bitu uztveres jaucējkodu (difference hash, 16 hex simboli).

    Izmanto BOX (laukuma vidējo) samazināšanu uz 9x8, lai izplūdis un ass vienas ainas
    uzņēmums dotu vienādu jaucējkodu bez pikseļu Moiré/aliasing kļūdām.
    """
    import numpy as np

    small = np.asarray(gray_img_pil.resize((9, 8), Image.Resampling.BOX), dtype=np.int16)
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(small[row, col + 1] > small[row, col])
    return f"{bits:016x}"


def hamming_distance(hash_a: Optional[str], hash_b: Optional[str]) -> int:
    """Bitu atšķirību skaits starp diviem 64 bitu dHash kodiem (0 = identiski, >12 = dažādi)."""
    if not hash_a or not hash_b:
        return 64
    try:
        return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()
    except ValueError:
        return 64


def _to_rgb_no_warn(raw_img: Image.Image) -> Image.Image:
    """Pārvērš jebkuru Pillow attēlu (iesk. P/RGBA caurspīdīgos PNG) par tīru RGB bez brīdinājumiem."""
    img = ImageOps.exif_transpose(raw_img)
    if img.mode == "P":
        img = img.convert("RGBA")
    if img.mode in ("RGBA", "LA"):
        bg = Image.new("RGBA", img.size, (128, 128, 128, 255))
        img = Image.alpha_composite(bg, img.convert("RGBA")).convert("RGB")
    elif img.mode != "RGB":
        img = img.convert("RGB")
    return img


def analyze_photo(path, acfg: dict) -> dict:
    """Aprēķina fotoattēla asumu (Laplacian variance), spilgtumu un 64 bitu dHash."""
    import cv2
    import numpy as np

    p = Path(path)
    ensure_heif_registered()
    try:
        with Image.open(p) as raw_img:
            img = _to_rgb_no_warn(raw_img).convert("L")
            dhash = compute_dhash(img)
            w, h = img.size
            max_w = int(acfg.get("resize_width", 480))
            if w > max_w:
                new_h = max(1, int(round(h * max_w / w)))
                img = img.resize((max_w, new_h), Image.Resampling.BOX)
            gray = np.asarray(img, dtype=np.uint8)
    except Exception as exc:
        raise MetadataError(f"Neizdevās analizēt fotoattēla pikseļus: {p} ({exc})") from exc

    sharp_val = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    bright_val = float(gray.mean())
    return {
        "sharpness": [sharp_val],
        "brightness": [bright_val],
        "motion": [],
        "dhash": dhash,
    }


def detect_photo_bursts(items: list, bcfg: dict) -> int:
    """Atrod pēc laika un dHash līdzīgas sērijveida fotogrāfijas un atzīmē asāko/labāko kadru.

    Atgriež atrasto sēriju (ar >= 2 foto) skaitu.
    """
    photos = [i for i in items if i.is_photo]
    for it in items:
        it.burst_id = None
        it.burst_best = True
        it.warnings = [w for w in it.warnings if not w.startswith("Sērijas #")]

    if not bcfg.get("enabled", True) or len(photos) < 2:
        return 0

    max_gap_s = float(bcfg.get("max_gap_seconds", 45.0))
    max_hamming = int(bcfg.get("max_hamming", 10))
    ordered = sorted(photos, key=lambda i: (i.start_time, str(i.path)))

    clusters: list[list] = []
    cur: list = []
    for ph in ordered:
        if not ph.dhash:
            continue
        if cur:
            dt = (ph.start_time - cur[-1].start_time).total_seconds()
            min_dist = min(hamming_distance(ph.dhash, prev.dhash) for prev in cur[-3:])
            if dt <= max_gap_s and min_dist <= max_hamming:
                cur.append(ph)
                continue
            if len(cur) >= 2:
                clusters.append(cur)
        cur = [ph]
    if len(cur) >= 2:
        clusters.append(cur)

    for b_idx, grp in enumerate(clusters, start=1):
        best = max(grp, key=lambda i: (i.score, i.subscores.sharpness or 0.0, i.metadata.width * i.metadata.height))
        for ph in grp:
            ph.burst_id = b_idx
            ph.burst_best = (ph is best)
            if not ph.burst_best:
                ph.warnings.append(f"Sērijas #{b_idx} dublikāts (ieteikts: {best.path.name}).")
    return len(clusters)
