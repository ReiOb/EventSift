"""Eksports uz CSV un JSON (montāžas programmām: DaVinci Resolve, Premiere u.c.)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd


def item_to_row(item, event_names: Optional[dict] = None) -> dict:
    m = item.metadata
    s = item.subscores
    r = lambda v: None if v is None else round(v, 1)
    return {
        "file": item.path.name,
        "path": str(item.path.resolve()),
        "media_type": m.media_type,
        "event_id": item.event_id,
        "event_name": (event_names or {}).get(item.event_id),
        "start": item.start_time.isoformat(sep=" ", timespec="seconds"),
        "end": item.end_time.isoformat(sep=" ", timespec="seconds"),
        "time_source": m.time_source,
        "duration_s": round(m.duration, 2),
        "device": item.device,
        "width": m.width,
        "height": m.height,
        "fps": m.fps,
        "bitrate_kbps": round(m.bitrate / 1000),
        "codec": m.codec,
        "gps_lat": m.gps[0] if m.gps else None,
        "gps_lon": m.gps[1] if m.gps else None,
        "burst_id": item.burst_id,
        "burst_best": item.burst_best if item.burst_id is not None else None,
        "score": item.score,
        "score_technical": r(s.technical),
        "score_duration": r(s.duration),
        "score_motion": r(s.motion),
        "score_sharpness": r(s.sharpness),
        "score_exposure": r(s.exposure),
    }


def items_to_dataframe(items: list, events: Optional[list] = None) -> pd.DataFrame:
    names = {e.id: e.name for e in (events or [])}
    return pd.DataFrame([item_to_row(i, names) for i in items])


def export_csv(path, items: list, events: Optional[list] = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig, lai Excel pareizi rāda latviešu burtus
    items_to_dataframe(items, events).to_csv(path, index=False, encoding="utf-8-sig")
    return path


def export_json(path, items: list, events: Optional[list] = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    names = {e.id: e.name for e in (events or [])}
    by_event: dict = {}
    for it in items:
        by_event.setdefault(it.event_id, []).append(item_to_row(it, names))
    payload = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "events": [
            {"id": eid, "name": names.get(eid), "videos": rows}
            for eid, rows in sorted(by_event.items(), key=lambda kv: (kv[0] is None, kv[0]))
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path
