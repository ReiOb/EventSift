"""Mapju struktūras veidošana: Gads/Notikums_nr_datums (dry-run / kopēt / pārvietot)."""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

MODES = ("dry-run", "copy", "move")


@dataclass
class PlannedAction:
    src: Path
    dst: Path
    event_id: int


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip()


def plan_organization(events: list, dest, rename: bool = False,
                      allowed: Optional[list] = None) -> list:
    """Sagatavo darbību sarakstu (nekas netiek mainīts diskā).

    allowed: ja norādīts, tikai šie VideoItem tiek iekļauti (piem., pēc filtra).
    """
    dest = Path(dest)
    allowed_paths = {i.path for i in allowed} if allowed is not None else None
    used: set = set()
    plan = []
    for ev in events:
        folder = dest / f"{ev.start_time.year}" / _safe(ev.name)
        for it in ev.items:
            if allowed_paths is not None and it.path not in allowed_paths:
                continue
            fname = it.path.name
            if rename:
                fname = f"{it.start_time:%Y%m%d_%H%M%S}_{fname}"
            target = folder / _safe(fname)
            n = 1
            while target in used or target.exists():
                target = folder / f"{Path(fname).stem}_{n}{Path(fname).suffix}"
                n += 1
            used.add(target)
            plan.append(PlannedAction(it.path, target, ev.id))
    return plan


def execute_plan(plan: list, mode: str = "dry-run",
                 log: Callable[[str], None] = print) -> tuple:
    """Izpilda plānu. Atgriež (veiksmīgi, kļūdas[(src, teksts)])."""
    if mode not in MODES:
        raise ValueError(f"Nezināms režīms: {mode}. Pieejams: {', '.join(MODES)}")
    done, errors = 0, []
    for act in plan:
        if mode == "dry-run":
            log(f"[DRY-RUN] {act.src}  ->  {act.dst}")
            done += 1
            continue
        try:
            act.dst.parent.mkdir(parents=True, exist_ok=True)
            if mode == "copy":
                shutil.copy2(act.src, act.dst)
            else:
                shutil.move(str(act.src), str(act.dst))
            done += 1
        except OSError as exc:
            errors.append((act.src, str(exc)))
    return done, errors
