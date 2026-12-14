"""Video failu meklēšana mapē (rekursīvi)."""
from __future__ import annotations

import os
from pathlib import Path


def scan_folder(root, extensions) -> list:
    """Atgriež sakārtotu sarakstu ar video failu ceļiem."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Mape nav atrasta: {root}")
    exts = {e.lower() if e.startswith(".") else "." + e.lower() for e in extensions}
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if Path(name).suffix.lower() in exts:
                found.append(Path(dirpath) / name)
    return sorted(found)
