"""Pilns analīzes cikls: skenēšana -> metadati -> kadru analīze -> vērtējums."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from .cache import AnalysisCache, analysis_signature
from .metadata import FfprobeNotFoundError, find_ffprobe, read_metadata
from .models import VideoItem
from .scanner import scan_folder
from .scoring import analyze_video, compute_subscores, compute_total, ffmpeg_from_ffprobe


def _compute_uncached(path: Path, meta, stats, cfg: dict, ffprobe_cmd: str):
    """Iegūst trūkstošos metadatus un kadru statistiku (drošs izsaukšanai darba pavedienā)."""
    t0 = time.perf_counter()
    warnings = []
    if meta is None:
        meta = read_metadata(path, ffprobe_cmd)
    if stats is None:
        try:
            ffmpeg_cmd = ffmpeg_from_ffprobe(ffprobe_cmd)
            stats = analyze_video(path, meta, cfg["analysis"], ffmpeg_cmd)
        except Exception as exc:  # kadru analīze neizdevās -> vērtējam bez tās
            warnings.append(f"Kadru analīze neizdevās: {exc}")
            stats = None
    elapsed = time.perf_counter() - t0
    return meta, stats, warnings, elapsed


def _build_item(path: Path, meta, stats, extra_warnings: list, elapsed: float, cfg: dict) -> VideoItem:
    warnings = list(extra_warnings)
    if meta.time_source == "mtime":
        warnings.append("Nav creation_time; izmantots faila izmaiņu laiks.")
    elif meta.time_source == "filename":
        warnings.append("Nav creation_time; laiks nolasīts no faila nosaukuma.")
    sub = compute_subscores(meta, stats, cfg)
    return VideoItem(
        path=path,
        metadata=meta,
        subscores=sub,
        score=compute_total(sub, cfg),
        processing_time=elapsed,
        warnings=warnings,
    )


def analyze_file(path: Path, cfg: dict, ffprobe_cmd: str, cache=None) -> VideoItem:
    sig = analysis_signature(cfg)
    meta = stats = None
    if cache is not None:
        meta, stats = cache.get(path, sig)
    fresh = meta is None or stats is None
    meta, stats, warnings, elapsed = _compute_uncached(path, meta, stats, cfg, ffprobe_cmd)
    if cache is not None and fresh:
        cache.put(path, sig, meta, stats)
    return _build_item(path, meta, stats, warnings, elapsed, cfg)


def analyze_folder(folder, cfg: dict, use_cache: bool = True, show_progress: bool = True,
                   progress_cb=None):
    """Atgriež (items, problems); problems = [(ceļš, kļūdas teksts)].

    Izmanto paralēlus darba pavedienus (cfg['analysis']['workers']), bet SQLite kešu lasa/raksta
    galvenajā pavedienā, lai nebūtu bloķēšanās.
    """
    ffprobe_cmd = find_ffprobe(cfg.get("ffprobe_path"))  # met FfprobeNotFoundError
    files = scan_folder(folder, cfg["extensions"])
    sig = analysis_signature(cfg)
    workers = max(1, int(cfg.get("analysis", {}).get("workers", 4)))

    cache = None
    if use_cache and cfg["cache"]["enabled"]:
        cache = AnalysisCache(cfg["cache"]["path"])

    items_by_idx: dict[int, VideoItem] = {}
    problems: list[tuple[Path, str]] = []
    todo: list[tuple[int, Path, object, object]] = []
    done_count = 0
    total_files = len(files)

    try:
        for idx, f in enumerate(files):
            meta = stats = None
            if cache is not None:
                try:
                    meta, stats = cache.get(f, sig)
                except OSError as exc:
                    problems.append((f, str(exc)))
                    continue
            if meta is not None and stats is not None:
                items_by_idx[idx] = _build_item(f, meta, stats, [], 0.0, cfg)
                done_count += 1
                if progress_cb:
                    progress_cb(done_count, total_files)
            else:
                todo.append((idx, f, meta, stats))

        if todo:
            pbar = tqdm(total=total_files, initial=done_count, disable=not show_progress,
                        unit="video", desc="Analīze")
            try:
                if workers == 1 or len(todo) == 1:
                    for idx, f, meta, stats in todo:
                        try:
                            m, st, warn, elapsed = _compute_uncached(f, meta, stats, cfg, ffprobe_cmd)
                            if cache is not None:
                                cache.put(f, sig, m, st)
                            items_by_idx[idx] = _build_item(f, m, st, warn, elapsed, cfg)
                        except FfprobeNotFoundError:
                            raise
                        except Exception as exc:
                            problems.append((f, str(exc)))
                        done_count += 1
                        pbar.update(1)
                        if progress_cb:
                            progress_cb(done_count, total_files)
                else:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        fut_map = {
                            pool.submit(_compute_uncached, f, meta, stats, cfg, ffprobe_cmd): (idx, f)
                            for idx, f, meta, stats in todo
                        }
                        for fut in as_completed(fut_map):
                            idx, f = fut_map[fut]
                            try:
                                m, st, warn, elapsed = fut.result()
                                if cache is not None:
                                    cache.put(f, sig, m, st)
                                items_by_idx[idx] = _build_item(f, m, st, warn, elapsed, cfg)
                            except FfprobeNotFoundError:
                                raise
                            except Exception as exc:
                                problems.append((f, str(exc)))
                            done_count += 1
                            pbar.update(1)
                            if progress_cb:
                                progress_cb(done_count, total_files)
            finally:
                pbar.close()
    finally:
        if cache is not None:
            cache.close()

    ordered_items = [items_by_idx[i] for i in sorted(items_by_idx)]
    return ordered_items, problems
