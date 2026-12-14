import json

from video_sorter.exporter import export_csv, export_json
from video_sorter.filtering import filter_items, sort_items
from video_sorter.grouping import group_items
from video_sorter.organizer import execute_plan, plan_organization


def build(cfg, make_item):
    items = [make_item("a.mp4", "2024-05-01 10:00:00", make="Sony", model="A7"),
             make_item("b.mp4", "2024-05-01 10:05:00", make="Apple", model="iPhone"),
             make_item("c.mp4", "2025-01-10 09:00:00", make="Sony", model="A7")]
    items[0].score, items[1].score, items[2].score = 80, 40, 60
    return items, group_items(items, cfg)


def test_plan_structure(cfg, make_item, tmp_path):
    items, events = build(cfg, make_item)
    plan = plan_organization(events, tmp_path)
    assert plan[0].dst == tmp_path / "2024" / "Notikums_01_2024-05-01" / "a.mp4"
    assert plan[2].dst.parts[-3] == "2025"


def test_dry_run_changes_nothing(cfg, make_item, tmp_path):
    items, events = build(cfg, make_item)
    plan = plan_organization(events, tmp_path / "out")
    done, errors = execute_plan(plan, "dry-run", log=lambda m: None)
    assert done == 3 and not errors
    assert not (tmp_path / "out").exists()


def test_copy_mode_copies_files(cfg, make_item, tmp_path):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    items, events = build(cfg, make_item)
    items[0].path = src
    plan = plan_organization(events, tmp_path / "out", allowed=[items[0]])
    assert len(plan) == 1
    done, errors = execute_plan(plan, "copy")
    assert done == 1 and plan[0].dst.exists() and src.exists()


def test_filter_and_sort(cfg, make_item):
    items, _ = build(cfg, make_item)
    assert [i.path.name for i in filter_items(items, min_score=50)] == ["a.mp4", "c.mp4"]
    assert [i.path.name for i in filter_items(items, device="apple")] == ["b.mp4"]
    assert [i.path.name for i in filter_items(items, event_id=2)] == ["c.mp4"]
    assert [i.path.name for i in sort_items(items, "score", True)] == ["a.mp4", "c.mp4", "b.mp4"]


def test_export_csv_json(cfg, make_item, tmp_path):
    items, events = build(cfg, make_item)
    csv_path = export_csv(tmp_path / "o.csv", items, events)
    json_path = export_json(tmp_path / "o.json", items, events)
    assert "score_sharpness" in csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(data["events"]) == 2 and len(data["events"][0]["videos"]) == 2


def test_organizer_windows_edge_cases(cfg, make_item, tmp_path):
    items = [make_item("a.mp4", "2024-05-01 10:00:00"),
             make_item("A.MP4", "2024-05-01 10:02:00")]
    events = group_items(items, cfg)
    events[0].name = "Pasakums 1..."  # punkts nosaukuma beigās (Windows aizliegts)
    plan = plan_organization(events, tmp_path)
    assert not plan[0].dst.parent.name.endswith(".")
    # Case-insensitive kolīzijas pārbaude (a.mp4 un A.MP4 nevar būt identiski ceļi)
    assert str(plan[0].dst).lower() != str(plan[1].dst).lower()

