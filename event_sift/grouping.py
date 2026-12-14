"""Video grupēšana notikumos (nav atkarīga no UI)."""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

from .models import Event, VideoItem

# Bezsaistes Latvijas vietu katalogs (nosaukums, platums, garums, rādiuss km)
LV_PLACES = (
    ("Rīga", 56.9496, 24.1052, 20.0),
    ("Jūrmala", 56.9680, 23.7704, 15.0),
    ("Jelgava", 56.6511, 23.7214, 15.0),
    ("Liepāja", 56.5047, 21.0108, 16.0),
    ("Ventspils", 57.3937, 21.5647, 15.0),
    ("Daugavpils", 55.8747, 26.5362, 18.0),
    ("Rēzekne", 56.5099, 27.3331, 15.0),
    ("Valmiera", 57.5385, 25.4242, 15.0),
    ("Cēsis", 57.3119, 25.2749, 14.0),
    ("Sigulda", 57.1537, 24.8595, 14.0),
    ("Ogre", 56.8162, 24.6140, 12.0),
    ("Ikšķile", 56.8340, 24.4968, 8.0),
    ("Saulkrasti", 57.2622, 24.4147, 12.0),
    ("Kuldīga", 56.9687, 21.9613, 15.0),
    ("Tukums", 56.9676, 23.1555, 14.0),
    ("Talsi", 57.2456, 22.5814, 14.0),
    ("Bauska", 56.4079, 24.1944, 14.0),
    ("Jēkabpils", 56.4994, 25.8573, 15.0),
    ("Līvāni", 56.3543, 26.1758, 12.0),
    ("Madona", 56.8533, 26.2169, 15.0),
    ("Alūksne", 57.4214, 27.0466, 15.0),
    ("Gulbene", 57.1776, 26.7529, 15.0),
    ("Saldus", 56.6636, 22.4881, 15.0),
    ("Dobele", 56.6237, 23.2787, 14.0),
    ("Limbaži", 57.5129, 24.7194, 14.0),
    ("Aizkraukle", 56.6048, 25.2553, 13.0),
    ("Krāslava", 55.8951, 27.1680, 14.0),
    ("Ludza", 56.5396, 27.7189, 14.0),
    ("Balvi", 57.1313, 27.2658, 14.0),
    ("Preiļi", 56.2944, 26.7246, 14.0),
    ("Smiltene", 57.4244, 25.9016, 14.0),
    ("Kolkasrags", 57.7586, 22.5944, 12.0),
)


def effective_gap_minutes(gcfg: dict) -> float:
    """Faktiskais laika sprīdis = gap_minutes × jutīguma koeficients.

    Augsts jutīgums -> īsāks sprīdis -> vairāk (sīkāku) notikumu.
    """
    return float(gcfg["gap_minutes"]) * float(gcfg["sensitivity_factors"][gcfg["sensitivity"]])


def haversine_km(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def _split_by_gap(items: list, gap: timedelta, use_gps: bool, radius_km: float) -> list:
    """Sadala laika secībā sakārtotus video grupās. gap=timedelta.max -> tikai GPS dalījums."""
    groups, cur = [], []
    cur_end, anchor_gps = None, None
    for it in sorted(items, key=lambda i: i.start_time):
        if cur:
            too_late = (it.start_time - cur_end) > gap
            too_far = bool(use_gps and anchor_gps and it.metadata.gps
                           and haversine_km(anchor_gps, it.metadata.gps) > radius_km)
            if too_late or too_far:
                groups.append(cur)
                cur, cur_end, anchor_gps = [], None, None
        cur.append(it)
        cur_end = it.end_time if cur_end is None else max(cur_end, it.end_time)
        if anchor_gps is None and it.metadata.gps:
            anchor_gps = it.metadata.gps
    if cur:
        groups.append(cur)
    return groups


def _group_dbscan(items: list, eps_minutes: float) -> list:
    """Alternatīva: DBSCAN pār sākuma laikiem (minūtēs), min_samples=1."""
    from sklearn.cluster import DBSCAN
    import numpy as np

    ordered = sorted(items, key=lambda i: i.start_time)
    t0 = ordered[0].start_time
    x = np.array([[(i.start_time - t0).total_seconds() / 60.0] for i in ordered])
    labels = DBSCAN(eps=eps_minutes, min_samples=1).fit_predict(x)
    buckets: dict = {}
    for item, label in zip(ordered, labels):
        buckets.setdefault(int(label), []).append(item)
    return list(buckets.values())


def group_items(items: list, cfg: dict) -> list:
    """Sagrupē video notikumos; uzstāda item.event_id; atgriež Event sarakstu."""
    if not items:
        return []
    g = cfg["grouping"]
    gap_min = effective_gap_minutes(g)
    gap = timedelta(minutes=gap_min)
    use_gps, radius = g["use_gps"], g["gps_radius_km"]

    partitions = [items]
    if g["use_device"]:  # katra ierīce tiek grupēta atsevišķi
        by_dev: dict = {}
        for it in items:
            by_dev.setdefault(it.device or "nezināma", []).append(it)
        partitions = list(by_dev.values())

    groups: list = []
    for part in partitions:
        if g["method"] == "dbscan":
            base = _group_dbscan(part, gap_min)
            for grp in base:
                groups.extend(_split_by_gap(grp, timedelta.max, use_gps, radius) if use_gps else [grp])
        else:
            groups.extend(_split_by_gap(part, gap, use_gps, radius))
    return make_events(groups, suggest_names=bool(g.get("suggest_names", False)))


def place_from_gps(coords: list) -> Optional[str]:
    """Atrod tuvāko Latvijas apdzīvoto vietu vai noformē kompaktas GPS koordinātas."""
    if not coords:
        return None
    lat = sum(c[0] for c in coords) / len(coords)
    lon = sum(c[1] for c in coords) / len(coords)
    center = (lat, lon)
    best_name, best_dist = None, float("inf")
    for name, plat, plon, radius_km in LV_PLACES:
        dist = haversine_km(center, (plat, plon))
        if dist <= radius_km and dist < best_dist:
            best_name, best_dist = name, dist
    if best_name:
        return best_name
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}{ns}_{abs(lon):.2f}{ew}"


def date_context_label(start: datetime, end: datetime) -> str:
    """Atgriež svētku, vairāku dienu vai diennakts laika birku latviešu valodā."""
    md = (start.month, start.day)
    if md == (1, 1) or (md == (12, 31) and start.hour >= 18):
        return "Jaungads"
    if md in ((6, 23), (6, 24)):
        return "Līgo_Jāņi"
    if md in ((5, 4), (11, 18)):
        return "Valsts_svētki"
    if md in ((12, 24), (12, 25), (12, 26)):
        return "Ziemassvētki"
    if end.date() > start.date() and (end - start) > timedelta(hours=12):
        return f"līdz_{end:%m-%d}"
    h = start.hour
    if 5 <= h < 12:
        return "Rīts"
    if 12 <= h < 17:
        return "Diena"
    if 17 <= h < 23:
        return "Vakars"
    return "Nakts"


def suggest_event_name(event_id: int, items: list) -> str:
    """Ģenerē cilvēkam lasāmu notikuma nosaukumu no datuma, laika un GPS vietas."""
    ordered = sorted(items, key=lambda i: i.start_time)
    start = ordered[0].start_time
    end = max(i.end_time for i in ordered)
    parts = [f"Notikums_{event_id:02d}", f"{start:%Y-%m-%d}"]
    place = place_from_gps([i.metadata.gps for i in ordered if i.metadata.gps])
    if place:
        parts.append(place)
    parts.append(date_context_label(start, end))
    return "_".join(parts)


def make_events(groups: list, suggest_names: bool = False) -> list:
    groups = [sorted(g, key=lambda i: i.start_time) for g in groups if g]
    groups.sort(key=lambda g: g[0].start_time)
    events = []
    for n, grp in enumerate(groups, start=1):
        default_name = f"Notikums_{n:02d}_{grp[0].start_time:%Y-%m-%d}"
        suggested = suggest_event_name(n, grp)
        name = suggested if suggest_names else default_name
        ev = Event(id=n, name=name, items=grp, suggested_name=suggested)
        for it in grp:
            it.event_id = n
        events.append(ev)
    return events
