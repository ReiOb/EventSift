"""SQLite kešs: metadati un kadru statistika (nevis gala vērtējumi,
tāpēc svaru maiņa neprasa atkārtotu analīzi)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Optional

from .models import VideoMetadata


CACHE_ALGO_VERSION = 2


def analysis_signature(cfg: dict) -> str:
    """Paraksts tikai no pikseļu analīzi ietekmējošajiem parametriem (workers kešu neinvalidē)."""
    acfg = {k: v for k, v in cfg["analysis"].items() if k != "workers"}
    acfg["_v"] = CACHE_ALGO_VERSION
    raw = json.dumps(acfg, sort_keys=True)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


class AnalysisCache:
    def __init__(self, db_path):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS analysis ("
            "path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER,"
            "meta TEXT, stats TEXT, stats_sig TEXT)"
        )
        self.conn.commit()

    @staticmethod
    def _key(path) -> tuple:
        st = os.stat(path)
        return str(Path(path).resolve()), st.st_size, st.st_mtime_ns

    def get(self, path, sig: str) -> tuple:
        """Atgriež (VideoMetadata|None, stats|None)."""
        key, size, mtime = self._key(path)
        row = self.conn.execute(
            "SELECT size, mtime_ns, meta, stats, stats_sig FROM analysis WHERE path=?", (key,)
        ).fetchone()
        if not row or row[0] != size or row[1] != mtime:
            return None, None
        meta = VideoMetadata.from_dict(json.loads(row[2])) if row[2] else None
        stats = json.loads(row[3]) if (row[3] and row[4] == sig) else None
        return meta, stats

    def put(self, path, sig: str, meta: VideoMetadata, stats: Optional[dict]) -> None:
        key, size, mtime = self._key(path)
        self.conn.execute(
            "INSERT OR REPLACE INTO analysis VALUES (?,?,?,?,?,?)",
            (key, size, mtime, json.dumps(meta.to_dict()),
             json.dumps(stats) if stats else None, sig),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
