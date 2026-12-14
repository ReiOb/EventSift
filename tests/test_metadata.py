from datetime import datetime

import pytest

from video_sorter.metadata import (
    MetadataError,
    parse_avchd_mdpm_datetime,
    parse_creation_time,
    parse_ffprobe,
    parse_filename_datetime,
)

MTIME = datetime(2024, 6, 1, 12, 0, 0)


def fake_probe(tags=None, stream_tags=None, duration="30.0"):
    return {
        "streams": [
            {"codec_type": "audio", "codec_name": "aac"},
            {"codec_type": "video", "codec_name": "h264", "width": 3840, "height": 2160,
             "avg_frame_rate": "30000/1001", "tags": stream_tags or {}},
        ],
        "format": {"duration": duration, "bit_rate": "20000000", "tags": tags or {}},
    }


def test_parse_basic_fields():
    meta = parse_ffprobe(fake_probe(tags={"creation_time": "2024-05-01T10:00:00.000000Z"}), MTIME)
    assert (meta.width, meta.height) == (3840, 2160)
    assert meta.codec == "h264"
    assert meta.fps == pytest.approx(29.97, abs=0.01)
    assert meta.duration == 30.0
    assert meta.bitrate == 20_000_000
    assert meta.time_source == "creation_time"


def test_fallback_to_mtime_when_no_creation_time():
    meta = parse_ffprobe(fake_probe(duration="60"), MTIME)
    assert meta.time_source == "mtime"
    assert meta.creation_time == datetime(2024, 6, 1, 11, 59, 0)  # mtime - garums


def test_gps_and_device_from_apple_tags():
    tags = {"com.apple.quicktime.location.ISO6709": "+56.9496+024.1052+010.000/",
            "com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 14"}
    meta = parse_ffprobe(fake_probe(tags=tags), MTIME)
    assert meta.gps == (56.9496, 24.1052)
    assert meta.device == "Apple iPhone 14"


def test_no_video_stream_raises():
    with pytest.raises(MetadataError):
        parse_ffprobe({"streams": [{"codec_type": "audio"}], "format": {}}, MTIME)


def test_creation_time_with_semicolon_duplicate():
    dt = parse_creation_time("2024-07-12T09:00:00.000000Z;2024-07-12T09:00:00Z")
    assert dt is not None and dt.year == 2024


def test_invalid_creation_time_ignored():
    assert parse_creation_time("1970-01-01T00:00:00.000000Z") is None
    assert parse_creation_time("nonsense") is None


def test_parse_avchd_mdpm_split_across_m2ts_packets():
    uuid = bytes.fromhex("17ee8c60f84d11d98cd60800200c9a66")
    # MDPM ar 2 blokiem: 0x18 (2026-08) un 0x19 (23 14:19:40), sadalīts starp divām 192B paketēm
    sei = uuid + b"MDPM\x02\x18\x04\x20\x26\x08\x19\x23\x14\x19\x40"
    part1, part2 = sei[:18], sei[18:]  # sadala tieši starp 'MD' un 'PM'
    hdr = b"\x00\x00\x00\x00\x47\x10\x11\x10"  # 4B M2TS + 4B TS header (PID 0x1011)
    pkt1 = hdr + b"\x00" * (184 - len(part1)) + part1
    pkt2 = hdr + part2 + b"\x00" * (184 - len(part2))
    assert parse_avchd_mdpm_datetime(pkt1 + pkt2) == datetime(2026, 8, 23, 14, 19, 40)


def test_parse_filename_datetime_and_priority():
    assert parse_filename_datetime("WhatsApp Video 2026-08-24 at 11.37.23.mp4") == datetime(
        2026, 8, 24, 11, 37, 23
    )
    assert parse_filename_datetime("VID_20240501_142300.mp4") == datetime(2024, 5, 1, 14, 23, 0)
    meta = parse_ffprobe(
        fake_probe(),
        MTIME,
        avchd_time=None,
        filename_time=datetime(2026, 8, 24, 11, 37, 23),
    )
    assert meta.time_source == "filename"
    assert meta.creation_time == datetime(2026, 8, 24, 11, 37, 23)
