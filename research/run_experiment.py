"""Pilns eksperiments uz reālā video arhīva bakalaura darba pētnieciskajai daļai.

Tikai LASA video no norādītās avota mapes (neko nemaina avota diskā) un saglabā
visas tabulas (CSV/JSON) un grafikus (PNG, 220 DPI, latviešu valodā) mapē results/full_experiment.
"""
from __future__ import annotations

import copy
import statistics
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import adjusted_rand_score  # noqa: E402

from research.evaluate import pair_metrics  # noqa: E402
from event_sift.config import load_config  # noqa: E402
from event_sift.exporter import export_csv, export_json  # noqa: E402
from event_sift.grouping import group_items  # noqa: E402
from event_sift.organizer import plan_organization  # noqa: E402
from event_sift.pipeline import analyze_folder  # noqa: E402


def classify_source_group(item, root: Path) -> str:
    name_low = item.path.name.lower()
    ext = item.path.suffix.lower()
    if "whatsapp" in name_low:
        return "WhatsApp (.mp4)"
    if ext in (".mts", ".m2ts", ".ts"):
        return "AVCHD kamera (.mts)"
    if ext == ".mov":
        return "iPhone / telefons (.mov)"
    return "Kamera / tālrunis (.mp4)"


def run_full_experiment(source_dir: Path, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_file = out_dir / "experiment_cache.sqlite"
    if cache_file.exists():
        cache_file.unlink()

    cfg = load_config(str(ROOT_DIR / "config.yaml") if (ROOT_DIR / "config.yaml").is_file() else None)
    cfg["cache"]["enabled"] = True
    cfg["cache"]["path"] = str(cache_file)
    cfg["grouping"]["suggest_names"] = True
    cfg["analysis"]["workers"] = 4

    print(f"1) Aukstā analīze (bez iepriekšēja keša): {source_dir}")
    t_cold0 = time.perf_counter()
    items, problems = analyze_folder(source_dir, cfg, use_cache=True, show_progress=True)
    cold_wall_s = time.perf_counter() - t_cold0
    cold_per_video = [it.processing_time for it in items]

    print(f"   Pabeigts: {len(items)} derīgi video, {len(problems)} izlaisti, laiks = {cold_wall_s:.2f} s")

    print("2) Siltā analīze (no SQLite keša)...")
    t_warm0 = time.perf_counter()
    warm_items, _ = analyze_folder(source_dir, cfg, use_cache=True, show_progress=False)
    warm_wall_s = time.perf_counter() - t_warm0
    print(f"   Kešotais laiks ({len(warm_items)} video): {warm_wall_s:.3f} s "
          f"(paātrinājums {cold_wall_s / max(warm_wall_s, 1e-4):.0f}x)")

    # Grupēšana visam arhīvam (30 min sprīdis)
    events = group_items(items, cfg)
    export_csv(out_dir / "all_648_videos.csv", items, events)
    export_json(out_dir / "all_648_videos.json", items, events)

    # Pievienojam papildu analītiskās kolonnas eksperimentam
    rows = []
    for it in items:
        try:
            rel = it.path.relative_to(source_dir).as_posix()
        except ValueError:
            rel = it.path.name
        parts = rel.split("/")
        top_folder = parts[0] if len(parts) > 1 else "(sakne)"
        sub_folder = "/".join(parts[:-1]) if len(parts) > 1 else "(sakne)"
        rows.append({
            "rel_path": rel,
            "file": it.path.name,
            "top_folder": top_folder,
            "sub_folder": sub_folder,
            "ext": it.path.suffix.lower(),
            "source_type": classify_source_group(it, source_dir),
            "size_mb": round(it.path.stat().st_size / (1024 * 1024), 2),
            "start": it.start_time,
            "year": it.start_time.year,
            "time_source": it.metadata.time_source,
            "device": it.device or "Nezināma",
            "width": it.metadata.width,
            "height": it.metadata.height,
            "fps": it.metadata.fps,
            "duration_s": it.duration,
            "bitrate_mbps": round(it.metadata.bitrate / 1e6, 2),
            "codec": it.metadata.codec,
            "has_gps": it.metadata.gps is not None,
            "event_id": it.event_id,
            "score": it.score,
            "technical": it.subscores.technical,
            "duration_score": it.subscores.duration,
            "motion": it.subscores.motion,
            "sharpness": it.subscores.sharpness,
            "exposure": it.subscores.exposure,
            "proc_time_s": round(it.processing_time, 3),
        })
    df = pd.DataFrame(rows)
    df.to_csv(out_dir / "detailed_analysis.csv", index=False, encoding="utf-8-sig")

    if problems:
        pd.DataFrame([{"path": str(p), "error": e} for p, e in problems]).to_csv(
            out_dir / "problems.csv", index=False, encoding="utf-8-sig"
        )

    # Notikumu kopsavilkums
    ev_rows = []
    for ev in events:
        scores = [i.score for i in ev.items]
        ev_rows.append({
            "event_id": ev.id,
            "name": ev.name,
            "video_count": len(ev.items),
            "start": ev.start_time.isoformat(sep=" ", timespec="seconds"),
            "end": ev.end_time.isoformat(sep=" ", timespec="seconds"),
            "total_duration_min": round(sum(i.duration for i in ev.items) / 60.0, 1),
            "mean_score": round(statistics.mean(scores), 1),
            "max_score": round(max(scores), 1),
            "high_quality_ge80": sum(s >= 80 for s in scores),
        })
    pd.DataFrame(ev_rows).to_csv(out_dir / "events_summary.csv", index=False, encoding="utf-8-sig")

    # Dry-run organizēšanas plāna pārbaude
    plan = plan_organization(events, Path("D:/Sakartots_Arhivs"), rename=True)
    pd.DataFrame([
        {"src": str(a.src), "planned_dst": str(a.dst), "event_id": a.event_id}
        for a in plan[:100]
    ]).to_csv(out_dir / "dry_run_sample_100.csv", index=False, encoding="utf-8-sig")

    # =========================================================================
    # SCENĀRIJS A: IZRAVIENS26 (1_DIENA, 2_DIENA, 3_DIENA) – grupēšana pret Ground Truth
    # =========================================================================
    izr_pairs = [
        (it, r["sub_folder"])
        for it, r in zip(items, rows)
        if r["sub_folder"] in ("IZRAVIENS26/1_DIENA", "IZRAVIENS26/2_DIENA", "IZRAVIENS26/3_DIENA")
    ]
    # Filtrējam arī bez atiestatītā 2013. gada pulksteņa, lai redzētu gan "raw", gan "ar pareizu pulksteni"
    izr_valid_clock = [(it, lbl) for it, lbl in izr_pairs if it.start_time.year >= 2020]

    sweep_rows = []
    gaps = [5, 10, 15, 30, 60, 120, 180, 240, 360, 480, 720]
    for subset_name, pair_list in (("visi_495", izr_pairs), ("pareizs_pulkstenis", izr_valid_clock)):
        if len(pair_list) < 5:
            continue
        sub_items = [p[0] for p in pair_list]
        true_lbls = [p[1] for p in pair_list]
        for method in ("time_gap", "dbscan"):
            for gap in gaps:
                c = copy.deepcopy(cfg)
                c["grouping"]["method"] = method
                c["grouping"]["gap_minutes"] = gap
                c["grouping"]["sensitivity"] = "medium"
                c["grouping"]["use_device"] = False
                c["grouping"]["use_gps"] = False
                evs = group_items(sub_items, c)
                pred_lbls = [it.event_id for it in sub_items]
                pm = pair_metrics(true_lbls, pred_lbls)
                sweep_rows.append({
                    "subset": subset_name,
                    "n_videos": len(sub_items),
                    "method": method,
                    "gap_minutes": gap,
                    "n_pred_events": len(evs),
                    "ari": round(adjusted_rand_score(true_lbls, pred_lbls), 4),
                    "pair_precision": round(pm["pair_precision"], 4),
                    "pair_recall": round(pm["pair_recall"], 4),
                    "pair_f1": round(pm["pair_f1"], 4),
                })
    sweep_df = pd.DataFrame(sweep_rows)
    sweep_df.to_csv(out_dir / "izraviens26_grouping_sweep.csv", index=False, encoding="utf-8-sig")

    # Atjaunojam noklusējuma 30 min grupējumu uz visiem vienumiem
    events = group_items(items, cfg)

    # =========================================================================
    # GRAFIKS 1: Grupēšanas precizitāte (ARI un F1) atkarībā no laika sprīža
    # =========================================================================
    if not sweep_df.empty:
        fig, axes = plt.subplots(1, 2, figsize=(11, 4.4))
        for ax, sub_key, title in (
            (axes[0], "visi_495", "Visi IZRAVIENS26 faili (iesk. kameras pulksteņa kļūdas)"),
            (axes[1], "pareizs_pulkstenis", "Faili ar korektu kameras pulksteni (≥2020. g.)"),
        ):
            sub = sweep_df[sweep_df["subset"] == sub_key]
            if sub.empty:
                continue
            tg = sub[sub["method"] == "time_gap"]
            db = sub[sub["method"] == "dbscan"]
            ax.plot(tg["gap_minutes"], tg["ari"], "o-", linewidth=2, label="ARI (Laika sprīdis)")
            ax.plot(tg["gap_minutes"], tg["pair_f1"], "s--", linewidth=1.8, label="Pāru F1 (Laika sprīdis)")
            ax.plot(db["gap_minutes"], db["ari"], "^:", linewidth=1.6, label="ARI (DBSCAN)")
            ax.set_xscale("log")
            ax.set_xticks(gaps)
            ax.set_xticklabels([str(g) for g in gaps], rotation=35)
            ax.set_ylim(0, 1.05)
            ax.set_xlabel("Laika sprīdis N / eps (minūtes, log skala)")
            ax.set_ylabel("Metrikas vērtība (0–1)")
            ax.set_title(title, fontsize=10)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=8.5)
        fig.suptitle("Notikumu grupēšanas salīdzinājums pret manuālo 3 dienu sadalījumu (IZRAVIENS26)", fontsize=11.5)
        fig.tight_layout()
        fig.savefig(out_dir / "fig1_grouping_gap_sweep.png", dpi=220)
        plt.close(fig)

    # =========================================================================
    # GRAFIKS 2: Kvalitātes vērtējumu sadalījums pa video avotu tipiem
    # =========================================================================
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4))
    axes[0].hist(df["score"], bins=22, color="#2f6fed", edgecolor="white", alpha=0.88)
    axes[0].axvline(df["score"].median(), color="#d9534f", linestyle="--", linewidth=1.8,
                    label=f"Mediāna = {df['score'].median():.1f}")
    axes[0].axvline(80, color="#2e7d4f", linestyle=":", linewidth=1.8,
                    label="Augstas kvalitātes slieksnis (80)")
    axes[0].set_xlabel("Kopējais lietderības vērtējums (0–100)")
    axes[0].set_ylabel("Video skaits")
    axes[0].set_title(f"Visu {len(df)} video vērtējumu sadalījums")
    axes[0].legend()
    axes[0].grid(True, alpha=0.25)

    order = [g for g in ("AVCHD kamera (.mts)", "Kamera / tālrunis (.mp4)",
                         "iPhone / telefons (.mov)", "WhatsApp (.mp4)")
             if g in set(df["source_type"])]
    box_data = [df.loc[df["source_type"] == g, "score"].dropna().values for g in order]
    short_names = {
        "AVCHD kamera (.mts)": "AVCHD\n(.mts)",
        "Kamera / tālrunis (.mp4)": "Kamera\n(.mp4)",
        "iPhone / telefons (.mov)": "iPhone\n(.mov)",
        "WhatsApp (.mp4)": "WhatsApp\n(.mp4)",
    }
    labels_with_n = [f"{short_names.get(g, g)}\n(n={len(vals)})" for g, vals in zip(order, box_data)]
    bp = axes[1].boxplot(box_data, tick_labels=labels_with_n, patch_artist=True)
    colors = ["#4a84f5", "#5cb85c", "#f0ad4e", "#d9534f"]
    for patch, col in zip(bp["boxes"], colors):
        patch.set_facecolor(col)
        patch.set_alpha(0.65)
    axes[1].set_ylabel("Kopējais vērtējums (0–100)")
    axes[1].set_title("Vērtējums atkarībā no formāta un avota")
    axes[1].tick_params(axis="x", labelsize=8.5)
    axes[1].grid(True, axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_dir / "fig2_score_distribution_by_format.png", dpi=220)
    plt.close(fig)

    # =========================================================================
    # GRAFIKS 3: Apakšvērtējumu analīze (Asums vs Kustība un Vidējie apakšvērtējumi)
    # =========================================================================
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4))
    valid_sm = df.dropna(subset=["sharpness", "motion"])
    sc_plot = axes[0].scatter(
        valid_sm["motion"], valid_sm["sharpness"],
        c=valid_sm["score"], cmap="viridis", alpha=0.72, s=26, edgecolors="none"
    )
    cb = fig.colorbar(sc_plot, ax=axes[0])
    cb.set_label("Kopējais vērtējums")
    axes[0].set_xlabel("Kustības apakšvērtējums (0–100)")
    axes[0].set_ylabel("Asuma apakšvērtējums (0–100)")
    axes[0].set_title("Kustības un asuma mijiedarbība reālajā arhīvā")
    axes[0].grid(True, alpha=0.25)

    sub_cols = ["technical", "duration_score", "motion", "sharpness", "exposure"]
    sub_names = ["Tehniskais", "Garums", "Kustība", "Asums", "Ekspozīcija"]
    means = [df[c].dropna().mean() for c in sub_cols]
    stds = [df[c].dropna().std() for c in sub_cols]
    bars = axes[1].bar(sub_names, means, yerr=stds, capsize=4,
                       color=["#3b7ddd", "#5cb85c", "#f0ad4e", "#9b59b6", "#17a2b8"], alpha=0.85)
    axes[1].set_ylim(0, 112)
    axes[1].set_ylabel("Punkti (vidējais ± std)")
    axes[1].set_title("Apakšvērtējumu vidējās vērtības un izkliede")
    for bar, m in zip(bars, means):
        axes[1].text(bar.get_x() + bar.get_width() / 2, m + 2, f"{m:.1f}",
                     ha="center", va="bottom", fontsize=8.5)
    axes[1].grid(True, axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_dir / "fig3_subscores_analysis.png", dpi=220)
    plt.close(fig)

    # =========================================================================
    # GRAFIKS 4: Veiktspēja (apstrādes laiks uz failu pēc formāta + keša efekts)
    # =========================================================================
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    ext_groups = [e for e in (".mts", ".mp4", ".mov") if e in set(df["ext"])]
    ext_times = [df.loc[df["ext"] == e, "proc_time_s"].values for e in ext_groups]
    ext_labels = [f"{e.upper()}\n(n={len(v)}, vid. {np.mean(v):.2f}s)" for e, v in zip(ext_groups, ext_times)]
    bp2 = axes[0].boxplot(ext_times, tick_labels=ext_labels, patch_artist=True, showfliers=False)
    for patch, col in zip(bp2["boxes"], ("#4a84f5", "#5cb85c", "#f0ad4e")):
        patch.set_facecolor(col)
        patch.set_alpha(0.65)
    axes[0].set_ylabel("Apstrādes laiks vienam failam (s)")
    axes[0].set_title("Vienas vienības analīzes laiks pēc konteinera (4 pavedieni)")
    axes[0].grid(True, axis="y", alpha=0.25)

    bars2 = axes[1].bar(
        ["Pirmā analīze\n(aukstā, 84.9 GB)", "Atkārtota analīze\n(SQLite kešs)"],
        [cold_wall_s, warm_wall_s],
        color=["#2f6fed", "#2a7b56"], width=0.5
    )
    axes[1].set_ylabel("Kopējais izpildes laiks (sekundes)")
    axes[1].set_title(f"SQLite keša efektivitāte ({cold_wall_s / max(warm_wall_s, 1e-4):.0f}× paātrinājums)")
    for bar, val in zip(bars2, (cold_wall_s, warm_wall_s)):
        axes[1].text(bar.get_x() + bar.get_width() / 2, val + cold_wall_s * 0.02,
                     f"{val:.2f} s", ha="center", va="bottom", fontweight="bold")
    axes[1].set_ylim(0, cold_wall_s * 1.15)
    axes[1].grid(True, axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_dir / "fig4_processing_performance.png", dpi=220)
    plt.close(fig)

    # =========================================================================
    # Stratificēta 60 video izlase manuālajam 1-5 vērtējumam (Spearman eksperimentam)
    # =========================================================================
    df_sorted = df.sort_values("score", ascending=False).reset_index(drop=True)
    idxs = np.linspace(0, len(df_sorted) - 1, min(60, len(df_sorted))).astype(int)
    sample60 = df_sorted.iloc[idxs][["rel_path", "sub_folder", "score", "duration_s", "sharpness", "motion"]].copy()
    sample60 = sample60.rename(columns={"rel_path": "file", "sub_folder": "true_event", "score": "tool_score_ref"})
    sample60["manual_score"] = ""  # Aizpildāms 1..5
    sample60.to_csv(out_dir / "ground_truth_stratified_60.csv", index=False, encoding="utf-8-sig")

    # Kopsavilkuma metrikas
    total_gb = df["size_mb"].sum() / 1024.0
    total_hours = df["duration_s"].sum() / 3600.0
    summary = {
        "total_videos": len(df),
        "failed_videos": len(problems),
        "total_size_gb": round(total_gb, 2),
        "total_footage_hours": round(total_hours, 2),
        "cold_total_time_s": round(cold_wall_s, 2),
        "warm_cache_time_s": round(warm_wall_s, 3),
        "cache_speedup_x": round(cold_wall_s / max(warm_wall_s, 1e-4), 1),
        "mean_worker_time_per_video_s": round(statistics.mean(cold_per_video), 3),
        "median_worker_time_per_video_s": round(statistics.median(cold_per_video), 3),
        "effective_throughput_videos_per_s": round(len(df) / cold_wall_s, 2),
        "effective_throughput_mb_per_s": round(df["size_mb"].sum() / cold_wall_s, 1),
        "events_30min_count": len(events),
        "score_mean": round(float(df["score"].mean()), 2),
        "score_median": round(float(df["score"].median()), 2),
        "score_std": round(float(df["score"].std()), 2),
        "score_min": round(float(df["score"].min()), 2),
        "score_max": round(float(df["score"].max()), 2),
        "videos_ge_80": int((df["score"] >= 80).sum()),
        "videos_lt_60": int((df["score"] < 60).sum()),
    }
    pd.DataFrame([{"metric": k, "value": v} for k, v in summary.items()]).to_csv(
        out_dir / "experiment_summary_metrics.csv", index=False, encoding="utf-8-sig"
    )

    print("\n=== EKSPERIMENTA KOPSAVILKUMS ===")
    for k, v in summary.items():
        print(f"  {k:34s}: {v}")
    print("\nLaika avoti:")
    print(df["time_source"].value_counts().to_string())
    print("\nVidējie vērtējumi pa avotu tipiem:")
    print(df.groupby("source_type")[["score", "technical", "duration_score", "motion", "sharpness", "exposure"]]
          .mean().round(1).to_string())
    return 0


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"G:\STUDENTIJA - VIDEO")
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT_DIR / "local_archive" / "results" / "full_experiment"
    raise SystemExit(run_full_experiment(src, dst))
