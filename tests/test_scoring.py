import pytest

from video_sorter import scoring
from video_sorter.models import SubScores
from video_sorter.scoring import (analyze_video, compute_subscores, compute_total, score_duration,
                                  score_exposure, score_motion, score_sharpness,
                                  score_technical, target_size, trapezoid)


def test_duration_scoring(cfg):
    d = cfg["scoring"]["duration"]
    assert score_duration(1, d) < 20           # pārāk īss
    assert score_duration(30, d) == 100        # ideāls
    assert score_duration(600, d) < 40         # pārāk garš
    assert score_duration(2, d) < score_duration(30, d)


def test_technical_scoring(cfg):
    t = cfg["scoring"]["technical"]
    assert score_technical(1920, 1080, 8_000_000, t) == pytest.approx(100)
    assert score_technical(640, 360, 1_000_000, t) < 30
    assert score_technical(3840, 2160, 50_000_000, t) == 100  # ierobežots līdz 100


def test_sharpness_monotonic(cfg):
    s = cfg["scoring"]["sharpness"]
    assert score_sharpness([], s) is None
    assert score_sharpness([5], s) < score_sharpness([100], s) < score_sharpness([800], s)
    assert score_sharpness([10_000], s) == 100


def test_motion_static_vs_moderate(cfg):
    m = cfg["scoring"]["motion"]
    assert score_motion([0.0, 0.0], m) == 0
    assert score_motion([10.0, 12.0], m) == 100
    assert score_motion([100.0], m) == 0


def test_exposure_dark_and_ok(cfg):
    e = cfg["scoring"]["exposure"]
    assert score_exposure([5, 8], e) == 0
    assert score_exposure([120, 130], e) == 100
    assert score_exposure([255], e) == 0


def test_total_renormalizes_missing(cfg):
    sub = SubScores(technical=100, duration=100, motion=None, sharpness=None, exposure=None)
    assert compute_total(sub, cfg) == 100.0
    sub2 = SubScores(technical=100, duration=0)
    w = cfg["scoring"]["weights"]
    expected = round(100 * w["technical"] / (w["technical"] + w["duration"]), 1)
    assert compute_total(sub2, cfg) == expected


def test_exposure_can_be_disabled(cfg, make_item):
    stats = {"sharpness": [300], "brightness": [120], "motion": [10]}
    item = make_item()
    assert compute_subscores(item.metadata, stats, cfg).exposure == 100
    cfg["scoring"]["use_exposure"] = False
    assert compute_subscores(item.metadata, stats, cfg).exposure is None


def test_weights_configurable(cfg):
    sub = SubScores(technical=100, duration=0, motion=0, sharpness=0, exposure=0)
    cfg["scoring"]["weights"] = {"technical": 1, "duration": 0, "motion": 0, "sharpness": 0, "exposure": 0}
    assert compute_total(sub, cfg) == 100.0


def test_trapezoid_edges():
    assert trapezoid(5, 0, 10, 20, 30) == 0.5
    assert trapezoid(25, 0, 10, 20, 30) == 0.5


def test_target_size_even():
    w, h = target_size(1920, 1080, 480)
    assert (w, h) == (480, 270)
    w2, h2 = target_size(464, 832, 480)
    assert w2 % 2 == 0 and h2 % 2 == 0


def test_analyze_video_auto_uses_ffmpeg_for_mts_and_fallback(cfg, make_item, monkeypatch):
    calls = []
    fake_stats = {"sharpness": [200.0], "brightness": [120.0], "motion": [8.0]}

    def fake_ff(*_args, **_kwargs):
        calls.append("ffmpeg")
        return fake_stats

    def fake_cv(*_args, **_kwargs):
        calls.append("opencv")
        raise RuntimeError("seek failed")

    monkeypatch.setattr(scoring, "analyze_frames_ffmpeg", fake_ff)
    monkeypatch.setattr(scoring, "analyze_frames", fake_cv)
    item = make_item("clip.MTS")
    assert analyze_video(item.path, item.metadata, cfg["analysis"], "ffmpeg") == fake_stats
    assert calls == ["ffmpeg"]

    calls.clear()
    mp4 = make_item("clip.mp4")
    assert analyze_video(mp4.path, mp4.metadata, cfg["analysis"], "ffmpeg") == fake_stats
    assert calls == ["opencv", "ffmpeg"]
