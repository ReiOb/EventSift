"""EventSift novērtēšanas skripts bakalaura pētnieciskajai daļai.

Lietošana:
  python research/evaluate.py MAPE ground_truth.csv --out results --sweep-gaps 5,10,20,30,60,120
  python research/evaluate.py --time-log research/templates/time_log.csv --out results

ground_truth.csv kolonnas: file, true_event, manual_score
  file = ceļš attiecībā pret MAPE (vai tikai faila nosaukums), true_event = jebkura etiķete,
  manual_score = 1..5
"""
from __future__ import annotations

import argparse
import copy
import itertools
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
import pandas as pd  # noqa: E402
from sklearn.metrics import adjusted_rand_score  # noqa: E402

from event_sift.comparison import (  # noqa: E402
    compare_selection,
    load_manual_selection,
    sweep_selection_thresholds,
)
from event_sift.config import ConfigError, load_config  # noqa: E402
from event_sift.grouping import group_items  # noqa: E402
from event_sift.metadata import FfprobeNotFoundError  # noqa: E402
from event_sift.pipeline import analyze_folder  # noqa: E402


def pair_metrics(true_labels: list, pred_labels: list) -> dict:
    """Precision/recall/F1 video pāriem: 'pāris pieder vienam notikumam'."""
    tp = fp = fn = 0
    for i, j in itertools.combinations(range(len(true_labels)), 2):
        same_true = true_labels[i] == true_labels[j]
        same_pred = pred_labels[i] == pred_labels[j]
        if same_true and same_pred:
            tp += 1
        elif same_pred:
            fp += 1
        elif same_true:
            fn += 1
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"pair_precision": prec, "pair_recall": rec, "pair_f1": f1}


def match_ground_truth(items: list, gt: pd.DataFrame, root: Path) -> pd.DataFrame:
    """Sasaista video ar ground truth rindām (pēc relatīvā ceļa vai faila nosaukuma)."""
    norm = lambda s: str(s).replace("\\", "/").lower().strip()
    by_rel, by_name = {}, {}
    for it in items:
        try:
            rel = it.path.relative_to(root).as_posix().lower()
        except ValueError:
            rel = it.path.name.lower()
        by_rel[rel] = it
        by_name.setdefault(it.path.name.lower(), []).append(it)
    rows = []
    for _, r in gt.iterrows():
        key = norm(r["file"])
        item = by_rel.get(key)
        if item is None:
            cands = by_name.get(key.split("/")[-1], [])
            item = cands[0] if len(cands) == 1 else None
        if item is None:
            print(f"BRĪDINĀJUMS: ground truth fails nav atrasts: {r['file']}", file=sys.stderr)
            continue
        rows.append({"file": item.path.name, "item": item, "true_event": r["true_event"],
                     "manual_score": r["manual_score"]})
    return pd.DataFrame(rows)


def evaluate_grouping(items: list, true_events: list, cfg: dict) -> dict:
    group_items(items, cfg)
    pred = [it.event_id for it in items]
    res = {"ari": adjusted_rand_score(true_events, pred),
           "n_true_events": len(set(true_events)), "n_pred_events": len(set(pred))}
    res.update(pair_metrics(true_events, pred))
    return res


def summarize_time_log(path: Path, out: Path) -> None:
    """Salīdzina manuālās atlases un rīka lietošanas laiku.

    Kolonnas: scenario, run, method (manual|tool), minutes, video_count, selected_count, notes
    """
    df = pd.read_csv(path)
    g = df.groupby(["scenario", "method"])["minutes"].mean().unstack()
    if {"manual", "tool"} <= set(g.columns):
        g["time_saved_pct"] = 100 * (g["manual"] - g["tool"]) / g["manual"]
        g["speedup_x"] = g["manual"] / g["tool"]
    g.round(2).to_csv(out / "time_comparison.csv", encoding="utf-8-sig")
    ax = g[[c for c in ("manual", "tool") if c in g.columns]].plot(kind="bar", figsize=(7, 4))
    ax.set_ylabel("Laiks (min)")
    ax.set_title("Manuālā atlase pret rīka lietošanu")
    plt.tight_layout()
    plt.savefig(out / "time_comparison.png", dpi=200)
    plt.close()
    print(f"Laika salīdzinājums saglabāts: {out / 'time_comparison.csv'}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="EventSift novērtēšana")
    ap.add_argument("folder", nargs="?", help="Mape ar video")
    ap.add_argument("ground_truth", nargs="?", help="Ground truth CSV")
    ap.add_argument("--config", help="config.yaml ceļš")
    ap.add_argument("--out", default="results", help="Rezultātu mape")
    ap.add_argument("--sweep-gaps", help="Laika sprīžu saraksts minūtēs, piem. 5,10,30,60")
    ap.add_argument("--use-cache", action="store_true",
                    help="Izmantot kešu (laika mērījumiem NEIETEICAMS)")
    ap.add_argument("--min-score", type=float, default=60.0,
                    help="Rīka vērtējuma slieksnis atlases precision/recall aprēķinam (noklusējums: 60)")
    ap.add_argument("--manual-min", type=float, default=4.0,
                    help="Manuālā vērtējuma (1–5) slieksnis labajiem kadriem (noklusējums: 4)")
    ap.add_argument("--time-log", help="Laika žurnāla CSV (manuāli vs rīks)")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.time_log:
        summarize_time_log(Path(args.time_log), out)
        if not args.folder:
            return 0
    if not (args.folder and args.ground_truth):
        ap.error("Jānorāda MAPE un ground_truth.csv")

    try:
        cfg = load_config(args.config)
        root = Path(args.folder)
        gt = pd.read_csv(args.ground_truth)
        missing = {"file", "true_event", "manual_score"} - set(gt.columns)
        if missing:
            raise ConfigError(f"Ground truth CSV trūkst kolonnu: {', '.join(sorted(missing))}")

        t0 = time.perf_counter()
        items, problems = analyze_folder(root, cfg, use_cache=args.use_cache)
        total_time = time.perf_counter() - t0
    except (FfprobeNotFoundError, ConfigError, FileNotFoundError) as exc:
        print(f"KĻŪDA: {exc}", file=sys.stderr)
        return 2

    matched = match_ground_truth(items, gt, root)
    if len(matched) < 3:
        print("KĻŪDA: pārāk maz sakritību ar ground truth.", file=sys.stderr)
        return 2
    m_items = list(matched["item"])
    true_events = list(matched["true_event"])

    # --- grupēšana ---
    metrics = {"video_count": len(items), "matched_count": len(matched), "failed_files": len(problems)}
    metrics.update(evaluate_grouping(m_items, true_events, cfg))

    # --- vērtējuma korelācija ---
    from scipy.stats import spearmanr
    tool_scores = [it.score for it in m_items]
    manual = list(matched["manual_score"].astype(float))
    rho, pval = spearmanr(tool_scores, manual)
    metrics.update({"spearman_rho": rho, "spearman_p": pval})

    # --- atlases precision/recall pret manuālo atlasi ---
    sel_paths, _ = load_manual_selection(args.ground_truth, m_items, root=root, manual_min=args.manual_min)
    sel_res = compare_selection(m_items, sel_paths, args.min_score)
    sel_curve, sel_best = sweep_selection_thresholds(m_items, sel_paths, step=1.0)
    metrics.update({
        "selection_threshold": args.min_score,
        "selection_precision": sel_res["precision"],
        "selection_recall": sel_res["recall"],
        "selection_f1": sel_res["f1"],
        "selection_best_threshold": sel_best["threshold"],
        "selection_best_f1": sel_best["f1"],
    })
    sel_df = pd.DataFrame(sel_curve)
    sel_df.to_csv(out / "selection_threshold_sweep.csv", index=False, encoding="utf-8-sig")
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(sel_df["threshold"], sel_df["precision"], label="Precision")
    ax.plot(sel_df["threshold"], sel_df["recall"], label="Recall")
    ax.plot(sel_df["threshold"], sel_df["f1"], linewidth=2, label="F1")
    ax.axvline(sel_best["threshold"], linestyle="--", alpha=0.6,
               label=f"Opt. slieksnis ({sel_best['threshold']:.0f})")
    ax.set_xlabel("Minimālā vērtējuma slieksnis (0–100)")
    ax.set_ylabel("Vērtība")
    ax.set_title("Atlases Precision / Recall / F1 atkarībā no sliekšņa")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out / "selection_pr_curve.png", dpi=200)
    plt.close(fig)

    # --- laiks ---
    times = [it.processing_time for it in items]
    metrics.update({
        "total_time_s": total_time,
        "mean_time_per_video_s": statistics.mean(times) if times else 0,
        "median_time_per_video_s": statistics.median(times) if times else 0,
        "cache_used": args.use_cache,
    })

    pd.DataFrame([{"metric": k, "value": v} for k, v in metrics.items()]).to_csv(
        out / "metrics.csv", index=False, encoding="utf-8-sig")
    per_video = pd.DataFrame({
        "file": matched["file"], "true_event": true_events,
        "pred_event": [it.event_id for it in m_items],
        "tool_score": tool_scores, "manual_score": manual,
        "processing_time_s": [it.processing_time for it in m_items]})
    per_video.to_csv(out / "per_video.csv", index=False, encoding="utf-8-sig")

    # --- grafiki ---
    fig, ax = plt.subplots(figsize=(5, 4))
    ax.scatter(manual, tool_scores, alpha=0.7)
    ax.set_xlabel("Manuālais vērtējums (1–5)")
    ax.set_ylabel("Rīka vērtējums (0–100)")
    ax.set_title(f"Spearman ρ = {rho:.2f}")
    fig.tight_layout()
    fig.savefig(out / "score_vs_manual.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(5, 4))
    ax.hist(times, bins=15)
    ax.set_xlabel("Apstrādes laiks uz video (s)")
    ax.set_ylabel("Video skaits")
    fig.tight_layout()
    fig.savefig(out / "processing_time.png", dpi=200)
    plt.close(fig)

    # --- jutīguma/sprīža sweep ---
    if args.sweep_gaps:
        rows = []
        for gap in [float(x) for x in args.sweep_gaps.split(",")]:
            c = copy.deepcopy(cfg)
            c["grouping"]["gap_minutes"] = gap
            c["grouping"]["sensitivity"] = "medium"
            r = evaluate_grouping(m_items, true_events, c)
            r["gap_minutes"] = gap
            rows.append(r)
        sweep = pd.DataFrame(rows)
        sweep.to_csv(out / "gap_sweep.csv", index=False, encoding="utf-8-sig")
        fig, ax = plt.subplots(figsize=(6, 4))
        ax.plot(sweep["gap_minutes"], sweep["ari"], marker="o", label="ARI")
        ax.plot(sweep["gap_minutes"], sweep["pair_precision"], marker="s", label="Precision")
        ax.plot(sweep["gap_minutes"], sweep["pair_recall"], marker="^", label="Recall")
        ax.set_xlabel("Laika sprīdis (min)")
        ax.set_ylabel("Vērtība")
        ax.legend()
        fig.tight_layout()
        fig.savefig(out / "gap_sweep.png", dpi=200)
        plt.close(fig)

    print("\n=== Rezultāti ===")
    for k, v in metrics.items():
        print(f"{k:28s} {v:.4f}" if isinstance(v, float) else f"{k:28s} {v}")
    print(f"\nFaili saglabāti mapē: {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
