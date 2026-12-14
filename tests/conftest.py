from datetime import datetime
from pathlib import Path

import pytest

from video_sorter.config import load_config
from video_sorter.models import VideoItem, VideoMetadata


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def make_item():
    def _make(name="a.mp4", start="2024-05-01 10:00:00", duration=60.0,
              make=None, model=None, gps=None, width=1920, height=1080, bitrate=8_000_000):
        meta = VideoMetadata(
            creation_time=datetime.fromisoformat(start), duration=duration,
            width=width, height=height, fps=25.0, bitrate=bitrate, codec="h264",
            make=make, model=model, gps=gps)
        return VideoItem(path=Path(name), metadata=meta)
    return _make
