"""Konfigurācijas ielāde (config.yaml) ar noklusējuma vērtībām."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Optional

import yaml


class ConfigError(ValueError):
    """Nepareiza konfigurācija."""


DEFAULT_CONFIG: dict = {
    "media_mode": "video",  # video | both | photo
    "extensions": [".mp4", ".mov", ".mkv", ".avi", ".mts", ".m2ts", ".ts"],
    "photo_extensions": [".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"],
    "ffprobe_path": None,  # None = meklēt PATH
    "cache": {"enabled": True, "path": ".video_sorter_cache.sqlite"},
    "grouping": {
        "method": "time_gap",  # time_gap | dbscan
        "gap_minutes": 30,
        "sensitivity": "medium",  # low | medium | high
        "sensitivity_factors": {"low": 2.0, "medium": 1.0, "high": 0.5},
        "use_device": False,
        "use_gps": False,
        "gps_radius_km": 1.0,
        "suggest_names": False,
    },
    "scoring": {
        "weights": {
            "technical": 0.25,
            "duration": 0.15,
            "motion": 0.20,
            "sharpness": 0.30,
            "exposure": 0.10,
        },
        "use_exposure": True,
        "technical": {"ref_width": 1920, "ref_height": 1080,
                      "ref_bitrate_mbps": 8.0, "resolution_share": 0.6},
        "photo_technical": {"ref_megapixels": 12.0},
        "duration": {"min_ok": 3, "ideal_min": 6, "ideal_max": 60, "max_ok": 300},
        "motion": {"zero_low": 0.3, "full_low": 3.0, "full_high": 25.0, "zero_high": 70.0},
        "sharpness": {"ref_variance": 500.0},
        "exposure": {"zero_low": 15, "full_low": 70, "full_high": 180, "zero_high": 245},
        "burst": {"enabled": True, "max_gap_seconds": 45.0, "max_hamming": 10},
    },
    "analysis": {
        "sample_fps": 1.0,
        "max_frames": 40,
        "resize_width": 480,
        "backend": "auto",  # auto | opencv | ffmpeg
        "ffmpeg_extensions": [".mts", ".m2ts", ".ts", ".avi", ".mkv"],
        "workers": 4,
    },
    "organizer": {"rename": False},
}


def deep_merge(base: dict, override: dict) -> dict:
    """Rekursīvi apvieno vārdnīcas (override pārraksta base)."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def validate_config(cfg: dict) -> None:
    if cfg.get("media_mode", "video") not in ("video", "both", "photo"):
        raise ConfigError("media_mode jābūt 'video', 'both' vai 'photo'.")
    g = cfg["grouping"]
    if g["method"] not in ("time_gap", "dbscan"):
        raise ConfigError("grouping.method jābūt 'time_gap' vai 'dbscan'.")
    if g["sensitivity"] not in g["sensitivity_factors"]:
        raise ConfigError("grouping.sensitivity jābūt 'low', 'medium' vai 'high'.")
    if g["gap_minutes"] <= 0:
        raise ConfigError("grouping.gap_minutes jābūt > 0.")
    w = cfg["scoring"]["weights"]
    if any(v < 0 for v in w.values()) or sum(w.values()) <= 0:
        raise ConfigError("scoring.weights: svariem jābūt ≥ 0 un summai > 0.")
    d = cfg["scoring"]["duration"]
    if not (0 < d["min_ok"] < d["ideal_min"] <= d["ideal_max"] < d["max_ok"]):
        raise ConfigError("scoring.duration: jābūt min_ok < ideal_min <= ideal_max < max_ok.")
    if cfg["analysis"].get("backend", "auto") not in ("auto", "opencv", "ffmpeg"):
        raise ConfigError("analysis.backend jābūt 'auto', 'opencv' vai 'ffmpeg'.")


def active_extensions(cfg: dict) -> list:
    """Atgriež meklējamo failu paplašinājumu sarakstu atbilstoši media_mode."""
    mode = cfg.get("media_mode", "video")
    if mode == "photo":
        return list(cfg["photo_extensions"])
    if mode == "both":
        return list(cfg["extensions"]) + list(cfg["photo_extensions"])
    return list(cfg["extensions"])


def load_config(path: Optional[str] = None) -> dict:
    """Ielādē konfigurāciju. path=None -> tikai noklusējuma vērtības."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path is not None:
        p = Path(path)
        if not p.is_file():
            raise ConfigError(f"Konfigurācijas fails nav atrasts: {p}")
        try:
            with open(p, "r", encoding="utf-8") as f:
                user_cfg = yaml.safe_load(f) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"Nederīgs YAML failā {p}: {exc}") from exc
        cfg = deep_merge(cfg, user_cfg)
    validate_config(cfg)
    return cfg


def save_scoring_weights(path, weights: dict, use_exposure: bool) -> Path:
    """Saglabā pielāgotos vērtēšanas svarus config.yaml failā, saglabājot pārējos laukus."""
    p = Path(path)
    data: dict = {}
    if p.is_file():
        with open(p, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    sc = data.setdefault("scoring", {})
    sc["weights"] = {k: round(float(v), 3) for k, v in weights.items()}
    sc["use_exposure"] = bool(use_exposure)
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
    return p
