import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PIL import Image, ImageFilter

from video_sorter.filtering import filter_items
from video_sorter.grouping import group_items
from video_sorter.photo import (
    analyze_photo,
    detect_photo_bursts,
    ensure_heif_registered,
    hamming_distance,
    read_photo_metadata,
)
from video_sorter.pipeline import analyze_folder


def _make_checkerboard(w=1600, h=1200, cell=24) -> Image.Image:
    """Sintētiska aina ar makro kompozīciju (apgaismojuma vilni) un smalkām malām fokusā."""
    y, x = np.indices((h, w))
    macro = (60.0 * np.sin(2.0 * np.pi * x / w) + 40.0 * np.cos(np.pi * y / h))
    fine = (((x // cell) + (y // cell)) % 2) * 80.0 - 40.0
    luma = np.clip(128.0 + macro + fine, 15, 240).astype(np.uint8)
    rgb = np.stack([luma, np.clip(luma * 0.9 + 15, 0, 255).astype(np.uint8), 255 - luma // 3], axis=-1)
    return Image.fromarray(rgb, mode="RGB")


def _save_with_exif(img: Image.Image, path: Path, dt_str: str, make="Sony", model="ILCE-7M4", gps_riga=False):
    exif = img.getexif()
    exif[271] = make
    exif[272] = model
    exif[306] = dt_str
    exif[36867] = dt_str
    if gps_riga:
        exif[34853] = {
            1: "N",
            2: (56.0, 56.0, 58.56),
            3: "E",
            4: (24.0, 6.0, 18.72),
        }
    img.save(path, exif=exif.tobytes(), quality=93)


def test_photo_exif_gps_and_sharp_vs_blurry(cfg, tmp_path):
    sharp_img = _make_checkerboard()
    blurry_img = sharp_img.filter(ImageFilter.GaussianBlur(radius=9))

    p_sharp = tmp_path / "DSC001.jpg"
    p_blur = tmp_path / "DSC002.jpg"
    _save_with_exif(sharp_img, p_sharp, "2024:07:12 14:05:00", gps_riga=True)
    _save_with_exif(blurry_img, p_blur, "2024:07:12 14:05:03", gps_riga=True)

    meta = read_photo_metadata(p_sharp)
    assert meta.media_type == "photo"
    assert meta.time_source == "exif"
    assert meta.device == "Sony ILCE-7M4"
    assert meta.gps is not None and abs(meta.gps[0] - 56.9496) < 0.01

    # Foto režīmā ffprobe nav vajadzīgs pat tad, ja ceļš nav derīgs
    cfg["media_mode"] = "photo"
    cfg["ffprobe_path"] = str(tmp_path / "missing_ffprobe.exe")
    cfg["cache"]["enabled"] = False
    cfg["grouping"]["suggest_names"] = True

    items, problems = analyze_folder(tmp_path, cfg, use_cache=False, show_progress=False)
    assert not problems and len(items) == 2

    by_name = {i.path.name: i for i in items}
    assert by_name["DSC001.jpg"].subscores.sharpness > by_name["DSC002.jpg"].subscores.sharpness + 30
    assert by_name["DSC001.jpg"].score > by_name["DSC002.jpg"].score
    assert by_name["DSC001.jpg"].subscores.duration is None
    assert by_name["DSC001.jpg"].subscores.motion is None

    # Abu foto sērija (3 s starpība, tas pats kadrs -> dHash sakrīt)
    assert by_name["DSC001.jpg"].burst_id == 1
    assert by_name["DSC001.jpg"].burst_best is True
    assert by_name["DSC002.jpg"].burst_id == 1
    assert by_name["DSC002.jpg"].burst_best is False

    # Filtrs paslēpj tikai izplūdušo dublikātu
    kept = filter_items(items, hide_burst_duplicates=True)
    assert [i.path.name for i in kept] == ["DSC001.jpg"]

    # GPS no foto dod Latvijas vietas nosaukumu notikumam
    evs = group_items(items, cfg)
    assert len(evs) == 1 and "Rīga" in evs[0].name


def test_different_photo_not_grouped_into_burst(cfg, tmp_path):
    img_a1 = _make_checkerboard(800, 600, cell=40)
    img_a2 = img_a1.filter(ImageFilter.GaussianBlur(radius=3))
    # Pilnīgi atšķirīgs gradients
    grad = np.tile(np.linspace(10, 240, 800, dtype=np.uint8), (600, 1))
    img_b = Image.fromarray(np.stack([grad, grad.T[:600, :800] if False else np.flipud(grad), grad], axis=-1))

    _save_with_exif(img_a1, tmp_path / "b1.jpg", "2024:08:01 10:00:00")
    _save_with_exif(img_a2, tmp_path / "b2.jpg", "2024:08:01 10:00:02")
    _save_with_exif(img_b, tmp_path / "other.jpg", "2024:08:01 10:00:05")

    cfg["media_mode"] = "photo"
    cfg["cache"]["enabled"] = False
    items, _ = analyze_folder(tmp_path, cfg, use_cache=False, show_progress=False)
    by_name = {i.path.name: i for i in items}
    assert hamming_distance(by_name["b1.jpg"].dhash, by_name["other.jpg"].dhash) > 10
    assert by_name["b1.jpg"].burst_id == 1 and by_name["b2.jpg"].burst_id == 1
    assert by_name["other.jpg"].burst_id is None


def test_heic_photo_support_and_gui_thumbnail(cfg, tmp_path):
    if not ensure_heif_registered():
        pytest.skip("pillow-heif nav pieejams")
    img = _make_checkerboard(1000, 750)
    heic_path = tmp_path / "IMG_1001.heic"
    img.save(heic_path, format="HEIF", quality=85)

    meta = read_photo_metadata(heic_path)
    assert meta.media_type == "photo"
    assert (meta.width, meta.height) == (1000, 750)
    stats = analyze_photo(heic_path, cfg["analysis"])
    assert stats["sharpness"][0] > 50 and len(stats["dhash"]) == 16

    from PySide6.QtWidgets import QApplication
    from video_sorter.gui import MainWindow, middle_frame_pixmap

    app = QApplication.instance() or QApplication([])
    pm = middle_frame_pixmap(heic_path, width=240)
    assert pm is not None and not pm.isNull()

    cfg["media_mode"] = "photo"
    cfg["cache"]["enabled"] = False
    items, _ = analyze_folder(tmp_path, cfg, use_cache=False, show_progress=False)
    win = MainWindow(cfg)
    win.set_data(items)
    assert win.proxy.rowCount() == 1
    win.close()
    _ = app
