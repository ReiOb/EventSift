import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from video_sorter.comparison import (
    compare_selection,
    load_manual_selection,
    save_manual_selection,
    sweep_selection_thresholds,
)
from video_sorter.config import load_config, save_scoring_weights
from video_sorter.grouping import group_items, place_from_gps, suggest_event_name
from video_sorter.models import SubScores
from video_sorter.organizer import plan_organization
from video_sorter.scoring import recompute_scores


def test_event_name_suggestion_gps_and_holiday(cfg, make_item):
    # Cēsis + Jāņi (23. jūnijs)
    items = [
        make_item("a.mp4", "2024-06-23 20:10:00", gps=(57.3120, 25.2750)),
        make_item("b.mp4", "2024-06-23 20:25:00", gps=(57.3150, 25.2700)),
    ]
    sug = suggest_event_name(1, items)
    assert sug == "Notikums_01_2024-06-23_Cēsis_Līgo_Jāņi"

    # Noklusējumā ev.name paliek standarta, bet ev.suggested_name vienmēr aizpildīts
    evs = group_items(items, cfg)
    assert evs[0].name == "Notikums_01_2024-06-23"
    assert evs[0].suggested_name == sug

    # Ieslēdzot suggest_names, ev.name izmanto ieteikumu
    cfg["grouping"]["suggest_names"] = True
    evs2 = group_items(items, cfg)
    assert evs2[0].name == sug


def test_place_from_gps_latvia_and_foreign():
    assert place_from_gps([(56.9496, 24.1052)]) == "Rīga"
    assert place_from_gps([(52.5200, 13.4050)]) == "52.52N_13.40E"
    assert place_from_gps([]) is None


def test_recompute_scores_and_save_weights(cfg, make_item, tmp_path):
    it = make_item("a.mp4")
    it.subscores = SubScores(technical=20, duration=40, motion=60, sharpness=100, exposure=10)
    cfg["scoring"]["weights"] = {
        "technical": 0.0, "duration": 0.0, "motion": 0.0, "sharpness": 1.0, "exposure": 0.0
    }
    recompute_scores([it], cfg)
    assert it.score == 100.0

    # Ja exposure izslēgts, compute_total to ignorē pat tad, ja tam ir svars
    cfg["scoring"]["weights"] = {
        "technical": 0.5, "duration": 0.0, "motion": 0.0, "sharpness": 0.0, "exposure": 0.5
    }
    cfg["scoring"]["use_exposure"] = False
    recompute_scores([it], cfg)
    assert it.score == 20.0

    yaml_path = tmp_path / "custom_config.yaml"
    save_scoring_weights(yaml_path, cfg["scoring"]["weights"], False)
    reloaded = load_config(str(yaml_path))
    assert reloaded["scoring"]["use_exposure"] is False
    assert reloaded["scoring"]["weights"]["technical"] == pytest.approx(0.5)


def test_manual_selection_comparison_and_csv_roundtrip(make_item, tmp_path):
    items = [make_item(f"v{i}.mp4") for i in range(1, 6)]
    scores = [92.0, 81.0, 68.0, 55.0, 30.0]
    for it, sc in zip(items, scores):
        it.score = sc
    # Manuāli labie: v1 (92), v2 (81), v4 (55)
    manual = {items[0].path, items[1].path, items[3].path}

    res70 = compare_selection(items, manual, min_score=70.0)
    # Pie >=70 rīks atlasa v1, v2 -> TP=2, FP=0, FN=1 (v4), TN=2 (v3, v5)
    assert (res70["tp"], res70["fp"], res70["fn"], res70["tn"]) == (2, 0, 1, 2)
    assert res70["precision"] == pytest.approx(1.0)
    assert res70["recall"] == pytest.approx(2 / 3)

    _, best = sweep_selection_thresholds(items, manual, step=5.0)
    assert best["f1"] >= res70["f1"]

    # Saglabāšanas un nolasīšanas pārbaude ('selected' kolonna)
    csv_sel = tmp_path / "sel.csv"
    save_manual_selection(csv_sel, items, manual)
    loaded, unmatched = load_manual_selection(csv_sel, items)
    assert loaded == manual and not unmatched

    # Nolasīšana no ground_truth formāta ('manual_score' >= 4)
    gt_csv = tmp_path / "gt.csv"
    gt_csv.write_text(
        "file,true_event,manual_score\nv1.mp4,e1,5\nv2.mp4,e1,4\nv3.mp4,e1,3\nv4.mp4,e1,4\nv5.mp4,e1,1\n",
        encoding="utf-8",
    )
    loaded_gt, _ = load_manual_selection(gt_csv, items, manual_min=4.0)
    assert loaded_gt == manual


def test_gui_weights_event_rename_and_comparison(cfg, make_item):
    from PySide6.QtWidgets import QApplication
    from video_sorter.gui import ComparisonDialog, MainWindow, StatisticsDialog

    app = QApplication.instance() or QApplication([])
    items = [
        make_item("a.mp4", "2024-07-12 14:00:00", gps=(57.1537, 24.8595)),  # Sigulda
        make_item("b.mp4", "2024-07-12 14:10:00", gps=(57.1540, 24.8600)),
    ]
    items[0].subscores = SubScores(technical=100, duration=50, motion=50, sharpness=20, exposure=50)
    items[1].subscores = SubScores(technical=20, duration=50, motion=50, sharpness=100, exposure=50)

    win = MainWindow(cfg)
    win.set_data(items)
    assert len(win.events) == 1
    assert "Sigulda" in win.events[0].suggested_name

    # Reāllaika svaru maiņa: tikai asums = 100%
    for k, sl in win.weight_sliders.items():
        sl.setValue(100 if k == "sharpness" else 0)
    app.processEvents()
    assert items[0].score == 20.0 and items[1].score == 100.0

    # Notikuma pārsaukšana ar ieteikumu un organizēšanas ceļa pārbaude
    win.table.selectRow(0)
    win._fill_suggested_event_name()
    assert win.events[0].name == win.events[0].suggested_name
    plan = plan_organization(win.events, Path("out"))
    assert "Sigulda" in str(plan[0].dst)

    # Manuālā atlase + ComparisonDialog
    win.manual_selected = {items[1].path}
    dlg = ComparisonDialog(win)
    dlg._apply_optimal()
    assert win.min_score.value() > 20.0
    dlg.close()

    stats_dlg = StatisticsDialog(win)
    assert stats_dlg.kpi_bar.count() == 4
    stats_dlg.close()

    # Tukšas mapes ielāde pilnībā iztīra iepriekšējās tabulas rindas
    win.set_data([])
    assert win.proxy.rowCount() == 0 and win.events == []
    win.close()


def test_cache_signature_ignores_workers(cfg):
    from video_sorter.cache import analysis_signature

    sig1 = analysis_signature(cfg)
    cfg["analysis"]["workers"] = 1
    assert analysis_signature(cfg) == sig1
    cfg["analysis"]["resize_width"] = 320
    assert analysis_signature(cfg) != sig1
