"""Datu struktūras (neatkarīgas no UI)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional


@dataclass
class VideoMetadata:
    """Video metadati no ffprobe."""

    creation_time: datetime  # uzņemšanas sākums (lokālais laiks, bez laika joslas)
    time_source: str = "creation_time"  # "creation_time" | "exif" | "avchd_mdpm" | "filename" | "mtime"
    media_type: str = "video"  # "video" vai "photo"
    make: Optional[str] = None
    model: Optional[str] = None
    width: int = 0
    height: int = 0
    fps: float = 0.0
    duration: float = 0.0  # sekundes
    bitrate: int = 0  # biti sekundē
    codec: str = ""
    gps: Optional[tuple] = None  # (lat, lon)

    @property
    def device(self) -> Optional[str]:
        parts = [p for p in (self.make, self.model) if p]
        return " ".join(parts) if parts else None

    @property
    def end_time(self) -> datetime:
        return self.creation_time + timedelta(seconds=self.duration)

    def to_dict(self) -> dict:
        return {
            "creation_time": self.creation_time.isoformat(),
            "time_source": self.time_source,
            "media_type": self.media_type,
            "make": self.make,
            "model": self.model,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "duration": self.duration,
            "bitrate": self.bitrate,
            "codec": self.codec,
            "gps": list(self.gps) if self.gps else None,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "VideoMetadata":
        d = dict(d)
        d.setdefault("media_type", "video")
        d["creation_time"] = datetime.fromisoformat(d["creation_time"])
        if d.get("gps"):
            d["gps"] = tuple(d["gps"])
        return cls(**d)


@dataclass
class SubScores:
    """Apakšvērtējumi (0–100). None = nav aprēķināts / izslēgts."""

    technical: Optional[float] = None
    duration: Optional[float] = None
    motion: Optional[float] = None
    sharpness: Optional[float] = None
    exposure: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "technical": self.technical,
            "duration": self.duration,
            "motion": self.motion,
            "sharpness": self.sharpness,
            "exposure": self.exposure,
        }


@dataclass
class VideoItem:
    path: Path
    metadata: VideoMetadata
    subscores: SubScores = field(default_factory=SubScores)
    score: float = 0.0
    event_id: Optional[int] = None
    processing_time: float = 0.0  # sekundes (mērījumiem evaluate.py)
    warnings: list = field(default_factory=list)
    dhash: Optional[str] = None  # 64 bitu uztveres jaucējkods (foto sērijām)
    burst_id: Optional[int] = None  # sērijveida foto grupas numurs
    burst_best: bool = True  # vai šis ir labākais/asākais kadrs sērijā

    @property
    def media_type(self) -> str:
        return self.metadata.media_type

    @property
    def is_photo(self) -> bool:
        return self.metadata.media_type == "photo"

    @property
    def start_time(self) -> datetime:
        return self.metadata.creation_time

    @property
    def end_time(self) -> datetime:
        return self.metadata.end_time

    @property
    def duration(self) -> float:
        return self.metadata.duration

    @property
    def device(self) -> Optional[str]:
        return self.metadata.device


@dataclass
class Event:
    id: int
    name: str
    items: list = field(default_factory=list)
    suggested_name: str = ""

    @property
    def start_time(self) -> datetime:
        return min(i.start_time for i in self.items)

    @property
    def end_time(self) -> datetime:
        return max(i.end_time for i in self.items)

    @property
    def time_range(self) -> tuple:
        return (self.start_time, self.end_time)
