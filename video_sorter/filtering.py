"""Filtrēšana un kārtošana (neatkarīga no UI)."""
from __future__ import annotations

from typing import Optional

SORT_KEYS = {
    "score": lambda i: i.score,
    "date": lambda i: i.start_time,
    "duration": lambda i: i.duration,
    "name": lambda i: i.path.name.lower(),
    "event": lambda i: (i.event_id or 0, i.start_time),
    "resolution": lambda i: i.metadata.width * i.metadata.height,
    "sharpness": lambda i: i.subscores.sharpness or 0,
    "motion": lambda i: i.subscores.motion or 0,
}


def filter_items(
    items: list,
    min_score: Optional[float] = None,
    event_id: Optional[int] = None,
    device: Optional[str] = None,
    media_type: Optional[str] = None,
    hide_burst_duplicates: bool = False,
) -> list:
    out = []
    for it in items:
        if min_score is not None and it.score < min_score:
            continue
        if event_id is not None and it.event_id != event_id:
            continue
        if device is not None and device.lower() not in (it.device or "").lower():
            continue
        if media_type is not None and it.media_type != media_type:
            continue
        if hide_burst_duplicates and it.burst_id is not None and not it.burst_best:
            continue
        out.append(it)
    return out


def sort_items(items: list, key: str = "date", descending: bool = False) -> list:
    if key not in SORT_KEYS:
        raise ValueError(f"Nezināma kārtošanas atslēga: {key}. Pieejams: {', '.join(SORT_KEYS)}")
    return sorted(items, key=SORT_KEYS[key], reverse=descending)
