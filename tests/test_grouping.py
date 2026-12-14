from video_sorter.grouping import effective_gap_minutes, group_items, haversine_km


def test_time_gap_splits_events(cfg, make_item):
    cfg["grouping"]["gap_minutes"] = 30
    items = [
        make_item("a.mp4", "2024-05-01 10:00:00", 60),
        make_item("b.mp4", "2024-05-01 10:10:00", 60),   # 9 min sprīdis -> tas pats notikums
        make_item("c.mp4", "2024-05-01 12:00:00", 60),   # >30 min -> jauns
    ]
    events = group_items(items, cfg)
    assert len(events) == 2
    assert [len(e.items) for e in events] == [2, 1]
    assert items[2].event_id == 2


def test_overlapping_videos_same_event(cfg, make_item):
    items = [make_item("a.mp4", "2024-05-01 10:00:00", 3600),
             make_item("b.mp4", "2024-05-01 10:05:00", 10),
             make_item("c.mp4", "2024-05-01 10:50:00", 10)]  # pēc garā video beigām 0 sprīdis
    assert len(group_items(items, cfg)) == 1


def test_sensitivity_changes_gap_and_count(cfg, make_item):
    def build():
        return [make_item("a.mp4", "2024-05-01 10:00:00", 0.0 + 60),
                make_item("b.mp4", "2024-05-01 10:46:00", 60)]  # 45 min sprīdis
    cfg["grouping"]["gap_minutes"] = 30
    cfg["grouping"]["sensitivity"] = "low"      # 60 min
    assert len(group_items(build(), cfg)) == 1
    cfg["grouping"]["sensitivity"] = "medium"   # 30 min
    assert len(group_items(build(), cfg)) == 2
    assert effective_gap_minutes({**cfg["grouping"], "sensitivity": "high"}) == 15


def test_device_split(cfg, make_item):
    cfg["grouping"]["use_device"] = True
    items = [make_item("a.mp4", "2024-05-01 10:00:00", make="Sony", model="A7"),
             make_item("b.mp4", "2024-05-01 10:01:00", make="Apple", model="iPhone")]
    assert len(group_items(items, cfg)) == 2
    cfg["grouping"]["use_device"] = False
    assert len(group_items(items, cfg)) == 1


def test_gps_split(cfg, make_item):
    cfg["grouping"]["use_gps"] = True
    cfg["grouping"]["gps_radius_km"] = 5
    items = [make_item("a.mp4", "2024-05-01 10:00:00", gps=(56.95, 24.10)),
             make_item("b.mp4", "2024-05-01 10:05:00", gps=(56.96, 24.11)),   # ~1 km
             make_item("c.mp4", "2024-05-01 10:10:00", gps=(57.54, 25.42))]   # ~100 km
    events = group_items(items, cfg)
    assert [len(e.items) for e in events] == [2, 1]
    assert haversine_km((56.95, 24.10), (57.54, 25.42)) > 90


def test_dbscan_matches_gap(cfg, make_item):
    cfg["grouping"]["method"] = "dbscan"
    items = [make_item("a.mp4", "2024-05-01 10:00:00"), make_item("b.mp4", "2024-05-01 10:20:00"),
             make_item("c.mp4", "2024-05-02 09:00:00")]
    events = group_items(items, cfg)
    assert [len(e.items) for e in events] == [2, 1]
    assert events[1].name == "Notikums_02_2024-05-02"


def test_empty_input(cfg):
    assert group_items([], cfg) == []
