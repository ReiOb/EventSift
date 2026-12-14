"""Rīka automātiskās atlases salīdzināšana ar manuālu atlasi (precision / recall / F1)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd

_TRUTHY = {"1", "true", "yes", "y", "ja", "jā", "j", "x", "ok"}


def _norm_path(value: str) -> str:
    return str(value).replace("\\", "/").lower().strip()


def _parse_bool_flag(val) -> bool:
    if pd.isna(val):
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return float(val) > 0
    return str(val).strip().lower() in _TRUTHY


def load_manual_selection(
    csv_path,
    items: list,
    root: Optional[Path] = None,
    manual_min: float = 4.0,
) -> tuple[set, list]:
    """Ielasa manuālo atlasi no CSV un sasaista ar analizētajiem VideoItem.

    Atbalsta 3 CSV formātus:
      1) kolonna 'selected' (1/0, true/false, jā/nē),
      2) kolonna 'manual_score' (1–5; atlasīts, ja >= manual_min, noklusējums 4.0),
      3) tikai kolonna 'file' (katrs uzskaitītais fails skaitās manuāli atlasīts).

    Atgriež (selected_paths: set[Path], unmatched_names: list[str]).
    """
    df = pd.read_csv(csv_path)
    cols = {c.lower().strip(): c for c in df.columns}
    if "file" not in cols:
        raise ValueError("CSV failā jābūt kolonnai 'file'.")
    file_col = cols["file"]
    sel_col = cols.get("selected")
    score_col = cols.get("manual_score")

    by_rel: dict[str, Path] = {}
    by_name: dict[str, list[Path]] = {}
    for it in items:
        resolved = it.path.resolve()
        if root is not None:
            try:
                rel = resolved.relative_to(Path(root).resolve()).as_posix().lower()
                by_rel[rel] = it.path
            except ValueError:
                pass
        by_rel[_norm_path(str(it.path))] = it.path
        by_name.setdefault(it.path.name.lower(), []).append(it.path)

    selected: set[Path] = set()
    unmatched: list[str] = []
    for _, row in df.iterrows():
        raw_name = str(row[file_col]).strip()
        if not raw_name or raw_name.lower() == "nan":
            continue
        key = _norm_path(raw_name)
        matched_path = by_rel.get(key)
        if matched_path is None:
            cands = by_name.get(key.split("/")[-1], [])
            matched_path = cands[0] if len(cands) == 1 else None
        if matched_path is None:
            unmatched.append(raw_name)
            continue

        if sel_col is not None:
            is_sel = _parse_bool_flag(row[sel_col])
        elif score_col is not None:
            try:
                is_sel = float(row[score_col]) >= manual_min
            except (TypeError, ValueError):
                is_sel = False
        else:
            is_sel = True

        if is_sel:
            selected.add(matched_path)

    return selected, unmatched


def save_manual_selection(
    csv_path,
    items: list,
    selected_paths: set,
    root: Optional[Path] = None,
) -> Path:
    """Saglabā lietotāja atzīmēto manuālo atlasi CSV failā."""
    p = Path(csv_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for it in items:
        rel_name = it.path.name
        if root is not None:
            try:
                rel_name = it.path.resolve().relative_to(Path(root).resolve()).as_posix()
            except ValueError:
                pass
        rows.append({
            "file": rel_name,
            "selected": 1 if it.path in selected_paths else 0,
            "tool_score": it.score,
            "event_id": it.event_id,
        })
    pd.DataFrame(rows).to_csv(p, index=False, encoding="utf-8-sig")
    return p


def compare_selection(items: list, selected_paths: set, min_score: float) -> dict:
    """Salīdzina rīka atlasi (score >= min_score) ar manuālo atlasi (selected_paths)."""
    tp = fp = fn = tn = 0
    fp_files: list[str] = []
    fn_files: list[str] = []
    for it in items:
        manual_yes = it.path in selected_paths
        tool_yes = it.score >= min_score
        if manual_yes and tool_yes:
            tp += 1
        elif tool_yes and not manual_yes:
            fp += 1
            fp_files.append(f"{it.path.name} ({it.score:.1f})")
        elif manual_yes and not tool_yes:
            fn += 1
            fn_files.append(f"{it.path.name} ({it.score:.1f})")
        else:
            tn += 1

    total = len(items)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    accuracy = (tp + tn) / total if total else 0.0
    return {
        "threshold": float(min_score),
        "total_count": total,
        "manual_count": tp + fn,
        "tool_count": tp + fp,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "accuracy": accuracy,
        "fp_files": fp_files,
        "fn_files": fn_files,
    }


def sweep_selection_thresholds(
    items: list,
    selected_paths: set,
    step: float = 1.0,
) -> tuple[list[dict], dict]:
    """Izmēģina sliekšņus 0..100 un atrod optimālo slieksni ar augstāko F1."""
    rows: list[dict] = []
    best: Optional[dict] = None
    t = 0.0
    while t <= 100.0 + 1e-9:
        res = compare_selection(items, selected_paths, round(t, 2))
        row = {k: res[k] for k in ("threshold", "precision", "recall", "f1", "accuracy", "tp", "fp", "fn", "tn")}
        rows.append(row)
        if best is None or (row["f1"], row["precision"]) > (best["f1"], best["precision"]):
            best = row
        t += step
    return rows, (best or rows[0])
