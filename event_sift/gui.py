"""EventSift grafiskā lietotāja saskarne (PySide6):
tabula, filtri, priekšskatījums, notikumu nosaukumu ieteikumi,
reāllaika vērtējuma svaru pielāgošana, salīdzināšana ar manuālo atlasi (precision/recall),
statistika, eksports un organizēšana.

Palaišana:  python -m event_sift.gui
"""
from __future__ import annotations

import copy
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")

from PySide6.QtCore import QSortFilterProxyModel, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, __version__
from .comparison import (
    compare_selection,
    load_manual_selection,
    save_manual_selection,
    sweep_selection_thresholds,
)
from .config import DEFAULT_CONFIG, ConfigError, load_config, save_scoring_weights
from .exporter import export_csv, export_json
from .filtering import filter_items
from .grouping import group_items
from .metadata import FfprobeNotFoundError, find_ffprobe
from .organizer import execute_plan, plan_organization
from .photo import _to_rgb_no_warn, detect_photo_bursts, ensure_heif_registered, is_photo_path
from .pipeline import analyze_folder
from .scoring import WEIGHT_KEYS, ffmpeg_from_ffprobe, recompute_scores

COLUMNS = [
    "Not.", "Sākums", "Fails", "Ierīce", "Tips/Gar.", "Izšķ.", "Vērtējums",
    "Teh.", "Gar.", "Kust.", "Asums", "Eksp.", "Manuāli",
]
COL_SCORE = 6
COL_MANUAL = 12
ROLE_ITEM = Qt.UserRole + 1

WEIGHT_LABELS = {
    "technical": "Tehniskais",
    "duration": "Garums",
    "motion": "Kustība",
    "sharpness": "Asums",
    "exposure": "Ekspozīcija",
}

STYLE = """
QMainWindow, QWidget { background: #1e2127; color: #dfe3ea; font-size: 13px; }
QGroupBox { border: 1px solid #343a46; border-radius: 6px; margin-top: 9px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #8fb4ff; font-weight: bold; }
QLineEdit, QComboBox, QDoubleSpinBox, QPlainTextEdit {
    background: #2a2f39; border: 1px solid #3b4252; border-radius: 4px; padding: 3px 6px;
}
QPushButton { background: #2f6fed; color: white; border: none; border-radius: 5px; padding: 5px 12px; }
QPushButton:hover { background: #4a84f5; }
QPushButton:disabled { background: #3a3f4b; color: #777; }
QPushButton#secondary { background: #3a4150; }
QPushButton#secondary:hover { background: #495264; }
QPushButton#accent { background: #2a7b56; }
QPushButton#accent:hover { background: #359469; }
QSlider::groove:horizontal { height: 6px; background: #2f3542; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #2f6fed; border-radius: 3px; }
QSlider::handle:horizontal {
    width: 14px; margin: -4px 0; border-radius: 7px; background: #dfe8ff; border: 1px solid #2f6fed;
}
QTableView {
    background: #232830; alternate-background-color: #262b34; gridline-color: #2f3541;
    selection-background-color: #34508f; border: 1px solid #343a46;
}
QHeaderView::section {
    background: #2a2f39; padding: 5px; border: none; border-right: 1px solid #343a46; color: #aab3c5;
}
QProgressBar { border: 1px solid #3b4252; border-radius: 4px; text-align: center; background: #2a2f39; }
QProgressBar::chunk { background: #2f6fed; }
"""


def score_color(score: float) -> QColor:
    if score >= 70:
        return QColor("#2e7d4f")
    if score >= 45:
        return QColor("#8a7a22")
    return QColor("#8c3b3b")


def middle_frame_pixmap(path, width: int = 340, max_height: int = 230, duration: float = 0.0, ffprobe_path=None):
    """Sīktēls no fotoattēla (iesk. HEIC) vai video vidējā kadra (.mts/.avi -> ffmpeg -ss).

    Ierobežo gan platumu, gan augstumu, lai arī vertikāli (9:16) foto/video nesaspiestu
    labā paneļa svaru slīdņus.
    """
    p = Path(path)
    if is_photo_path(p):
        try:
            from PIL import Image

            ensure_heif_registered()
            with Image.open(p) as raw_img:
                img = _to_rgb_no_warn(raw_img)
                img.thumbnail((width, max_height), Image.Resampling.LANCZOS)
                w, h = img.size
                data = img.tobytes("raw", "RGB")
                qimg = QImage(data, w, h, 3 * w, QImage.Format_RGB888).copy()
                return QPixmap.fromImage(qimg)
        except Exception:
            return None

    prefer_ffmpeg = p.suffix.lower() in (".mts", ".m2ts", ".ts", ".avi")

    def via_ffmpeg():
        try:
            ffmpeg_cmd = ffmpeg_from_ffprobe(find_ffprobe(ffprobe_path))
            ss = max(0.0, duration / 2.0) if duration > 0 else 0.5
            cmd = [ffmpeg_cmd, "-v", "error", "-ss", f"{ss:.2f}", "-i", str(p),
                   "-vf", f"yadif=0:-1:1,scale={width}:{max_height}:force_original_aspect_ratio=decrease",
                   "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]
            proc = subprocess.run(cmd, capture_output=True, timeout=15)
            if proc.returncode == 0 and proc.stdout:
                pm = QPixmap()
                if pm.loadFromData(proc.stdout, "PNG"):
                    return pm
        except Exception:
            pass
        return None

    def via_opencv():
        try:
            import cv2
            try:
                cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
            except AttributeError:
                pass
            cap = cv2.VideoCapture(str(p))
            try:
                total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                if total > 0:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, total // 2)
                ok, frame = cap.read()
            finally:
                cap.release()
            if not ok or frame is None:
                return None
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
            return QPixmap.fromImage(img).scaled(width, max_height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            return None

    for fn in ((via_ffmpeg, via_opencv) if prefer_ffmpeg else (via_opencv, via_ffmpeg)):
        pm = fn()
        if pm is not None and not pm.isNull():
            return pm
    return None


class AnalysisWorker(QThread):
    progress = Signal(int, int)
    done = Signal(object, object)
    failed = Signal(str)

    def __init__(self, folder, cfg, use_cache):
        super().__init__()
        self.folder, self.cfg, self.use_cache = folder, cfg, use_cache

    def run(self):
        try:
            items, problems = analyze_folder(
                self.folder, self.cfg, self.use_cache, show_progress=False,
                progress_cb=lambda i, n: self.progress.emit(i, n))
            self.done.emit(items, [(str(p), m) for p, m in problems])
        except (FfprobeNotFoundError, FileNotFoundError, ConfigError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Negaidīta kļūda: {exc}")


def make_cell(text, sort=None, right=False) -> QStandardItem:
    c = QStandardItem(text)
    c.setEditable(False)
    c.setData(text if sort is None else sort, Qt.UserRole)
    if right:
        c.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return c


class ComparisonDialog(QDialog):
    """Dialogs rīka vērtējuma salīdzināšanai ar manuālu atlasi (Precision / Recall / F1)."""

    def __init__(self, parent: "MainWindow"):
        super().__init__(parent)
        self.win = parent
        self.best_threshold = 60.0
        self.setWindowTitle("Salīdzināšana ar manuālo atlasi (Precision / Recall)")
        self.resize(760, 520)

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        btn_load = QPushButton("Ielādēt CSV (ground_truth)…")
        btn_load.clicked.connect(self._load_csv)
        btn_save = QPushButton("Saglabāt atzīmētos CSV…")
        btn_save.setObjectName("secondary")
        btn_save.clicked.connect(self._save_csv)

        self.thresh_spin = QDoubleSpinBox()
        self.thresh_spin.setRange(0, 100)
        self.thresh_spin.setDecimals(1)
        self.thresh_spin.setValue(max(60.0, self.win.min_score.value()))
        self.thresh_spin.valueChanged.connect(self.refresh_metrics)

        self.manual_min_spin = QDoubleSpinBox()
        self.manual_min_spin.setRange(1, 5)
        self.manual_min_spin.setDecimals(1)
        self.manual_min_spin.setValue(4.0)
        self.manual_min_spin.setToolTip("Ja CSV failā ir manual_score (1–5), par atlasītiem uzskata >= šo slieksni")

        self.btn_apply_opt = QPushButton("Pielietot optimālo slieksni")
        self.btn_apply_opt.setObjectName("accent")
        self.btn_apply_opt.clicked.connect(self._apply_optimal)

        top.addWidget(btn_load)
        top.addWidget(btn_save)
        top.addSpacing(10)
        top.addWidget(QLabel("CSV min (1–5):"))
        top.addWidget(self.manual_min_spin)
        top.addWidget(QLabel("Rīka slieksnis:"))
        top.addWidget(self.thresh_spin)
        top.addWidget(self.btn_apply_opt)
        lay.addLayout(top)

        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.RichText)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)

        self.report_box = QPlainTextEdit()
        self.report_box.setReadOnly(True)
        lay.addWidget(self.report_box, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh_metrics()

    def _root_path(self):
        txt = self.win.folder_edit.text().strip()
        return Path(txt) if txt and Path(txt).exists() else None

    def _load_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Izvēlies ground_truth vai manuālās atlases CSV", "", "CSV (*.csv);;Visi faili (*.*)")
        if not path:
            return
        try:
            selected, unmatched = load_manual_selection(
                path, self.win.items, root=self._root_path(), manual_min=self.manual_min_spin.value())
        except Exception as exc:
            QMessageBox.critical(self, "Kļūda", f"Neizdevās nolasīt CSV: {exc}")
            return
        self.win.manual_selected = selected
        self.win._populate()
        if unmatched:
            QMessageBox.information(
                self, "Daži faili netika atrasti",
                f"Sasaistīti atlasītie: {len(selected)}. Neatrada ({len(unmatched)}):\n"
                + "\n".join(unmatched[:10]))
        self.refresh_metrics()

    def _save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Saglabāt manuālo atlasi", "manual_selection.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            save_manual_selection(path, self.win.items, self.win.manual_selected, root=self._root_path())
        except OSError as exc:
            QMessageBox.critical(self, "Kļūda", f"Neizdevās saglabāt: {exc}")
            return
        QMessageBox.information(self, "Saglabāts", f"Manuālā atlase saglabāta:\n{path}")

    def _apply_optimal(self):
        self.thresh_spin.setValue(self.best_threshold)
        self.win.min_score.setValue(self.best_threshold)

    def refresh_metrics(self, *_):
        items = self.win.items
        sel = self.win.manual_selected
        if not items or not sel:
            self.btn_apply_opt.setEnabled(False)
            self.summary.setText(
                "<span style='color:#e0b050'>Nav atzīmēts neviens manuāli atlasīts video. "
                "Atķeksē kolonnu <b>„Manuāli”</b> galvenajā tabulā vai spied <b>„Ielādēt CSV”</b>.</span>"
            )
            self.report_box.setPlainText("")
            return

        self.btn_apply_opt.setEnabled(True)
        res = compare_selection(items, sel, self.thresh_spin.value())
        _, best = sweep_selection_thresholds(items, sel, step=1.0)
        self.best_threshold = float(best["threshold"])

        self.summary.setText(
            f"<b>Kopā video:</b> {res['total_count']} &nbsp;·&nbsp; "
            f"<b>Manuāli atlasīti:</b> {res['manual_count']} &nbsp;·&nbsp; "
            f"<b>Rīka atlasīti (≥ {res['threshold']:.1f}):</b> {res['tool_count']}<br>"
            f"<b>Precision:</b> <span style='color:#7ad99b'>{res['precision']*100:.1f}%</span> &nbsp;·&nbsp; "
            f"<b>Recall:</b> <span style='color:#7ad99b'>{res['recall']*100:.1f}%</span> &nbsp;·&nbsp; "
            f"<b>F1:</b> <span style='color:#8fb4ff'>{res['f1']*100:.1f}%</span> &nbsp;·&nbsp; "
            f"<b>Accuracy:</b> {res['accuracy']*100:.1f}%<br>"
            f"<b>Optimālais slieksnis (max F1):</b> ≥ <b>{best['threshold']:.0f}</b> "
            f"(F1 = {best['f1']*100:.1f}%, Precision = {best['precision']*100:.1f}%, Recall = {best['recall']*100:.1f}%)"
        )

        lines = [
            f"Nesajaukšanas matrica pie sliekšņa ≥ {res['threshold']:.1f}:",
            f"  TP (pareizi atlasīti):  {res['tp']}",
            f"  FP (lieki atlasīti):    {res['fp']}",
            f"  FN (palaisti garām):    {res['fn']}",
            f"  TN (pareizi atsijāti):  {res['tn']}",
            "",
            f"Palaisti garām – FN ({len(res['fn_files'])}):",
        ]
        lines.extend([f"  - {name}" for name in res["fn_files"]] or ["  (nav)"])
        lines.append("")
        lines.append(f"Lieki atlasīti – FP ({len(res['fp_files'])}):")
        lines.extend([f"  - {name}" for name in res["fp_files"]] or ["  (nav)"])
        self.report_box.setPlainText("\n".join(lines))


class StatisticsDialog(QDialog):
    """Iebūvēts arhīva statistikas un grafiku panelis pašā programmā."""

    def __init__(self, parent: "MainWindow"):
        super().__init__(parent)
        self.win = parent
        self.setWindowTitle("Arhīva statistika un kvalitātes kopsavilkums")
        self.resize(1160, 760)

        lay = QVBoxLayout(self)

        # KPI kopsavilkuma josla
        self.kpi_bar = QHBoxLayout()
        lay.addLayout(self.kpi_bar)

        self.notice_lbl = QLabel("")
        self.notice_lbl.setTextFormat(Qt.RichText)
        self.notice_lbl.setWordWrap(True)
        lay.addWidget(self.notice_lbl)

        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        self.fig = Figure(figsize=(11, 6.2), dpi=100, facecolor="#1e2127")
        self.canvas = FigureCanvasQTAgg(self.fig)
        lay.addWidget(self.canvas, 1)

        btns = QHBoxLayout()
        btn_png = QPushButton("Saglabāt grafikus PNG…")
        btn_png.setObjectName("secondary")
        btn_png.clicked.connect(self._save_png)
        btns.addWidget(btn_png)
        btns.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        btns.addWidget(bb)
        lay.addLayout(btns)

        self._render()

    def _make_card(self, title: str, value: str, sub: str) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: #262b34; border: 1px solid #343a46; border-radius: 6px; padding: 4px 8px; }"
            "QLabel { border: none; background: transparent; }"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 6, 10, 6)
        cl.setSpacing(2)
        t_lbl = QLabel(f"<span style='color:#9aa5b8; font-size:11px'>{title}</span>")
        v_lbl = QLabel(f"<span style='color:#ffffff; font-size:18px; font-weight:bold'>{value}</span>")
        s_lbl = QLabel(f"<span style='color:#8fb4ff; font-size:11px'>{sub}</span>")
        cl.addWidget(t_lbl)
        cl.addWidget(v_lbl)
        cl.addWidget(s_lbl)
        return card

    def _render(self):
        import statistics as stats_mod
        import numpy as np

        items = self.win.items
        events = self.win.events
        if not items:
            return

        scores = [i.score for i in items]
        total_dur_h = sum(i.duration for i in items) / 3600.0
        total_gb = 0.0
        for i in items:
            try:
                total_gb += i.path.stat().st_size / (1024 ** 3)
            except OSError:
                pass
        med_score = stats_mod.median(scores)
        mean_score = stats_mod.mean(scores)
        high_cnt = sum(s >= 80 for s in scores)
        low_cnt = sum(s < 65 for s in scores)
        reset_cnt = sum(i.start_time.year < 2016 for i in items)

        n_vid = sum(not i.is_photo for i in items)
        n_ph = sum(i.is_photo for i in items)
        n_dup = sum(i.is_photo and i.burst_id is not None and not i.burst_best for i in items)
        if n_ph and n_vid:
            sub1 = f"{n_vid} video ({total_dur_h:.1f} h) · {n_ph} foto ({n_dup} dubl.)"
        elif n_ph:
            sub1 = f"{n_ph} foto · sēriju dubl.: {n_dup} · {total_gb:.2f} GB"
        else:
            sub1 = f"{total_dur_h:.2f} h · {total_gb:.1f} GB"

        cards = [
            ("ANALIZĒTIE FAILI", f"{len(items)}", sub1),
            ("NOTIKUMI", f"{len(events)}", f"Sprīdis: {self.win.gap_spin.value():.0f} min"),
            ("VĒRTĒJUMS (VID. / MED.)", f"{mean_score:.1f} / {med_score:.1f}",
             f"Min {min(scores):.1f} · Maks {max(scores):.1f}"),
            ("AUGSTA KVALITĀTE (≥80)", f"{high_cnt} ({100*high_cnt/len(items):.0f}%)",
             f"Zem 65 p.: {low_cnt} vienības"),
        ]
        for title, val, sub in cards:
            self.kpi_bar.addWidget(self._make_card(title, val, sub), 1)

        src_counts: dict[str, int] = {}
        for i in items:
            src_counts[i.metadata.time_source] = src_counts.get(i.metadata.time_source, 0) + 1
        src_txt = " · ".join(f"{k}: <b>{v}</b>" for k, v in sorted(src_counts.items(), key=lambda x: -x[1]))
        warn_txt = (
            f" &nbsp;|&nbsp; <span style='color:#e0b050'>⚠ {reset_cnt} failiem gads &lt; 2016 "
            f"(iespējama atiestatīta kameras baterija)</span>"
            if reset_cnt else ""
        )
        self.notice_lbl.setText(f"Laika zīmogu avoti: {src_txt}{warn_txt}")

        # Tumšās tēmas 2x2 grafiki
        self.fig.clear()
        axes = self.fig.subplots(2, 2)
        bg_ax = "#232830"
        fg = "#dfe3ea"
        grid_c = "#343a46"

        for row in axes:
            for ax in row:
                ax.set_facecolor(bg_ax)
                ax.tick_params(colors=fg, labelsize=8.5)
                for sp in ax.spines.values():
                    sp.set_color("#3b4252")
                ax.xaxis.label.set_color(fg)
                ax.yaxis.label.set_color(fg)
                ax.title.set_color("#ffffff")

        # 1) Vērtējumu histogramma
        ax1 = axes[0][0]
        ax1.hist(scores, bins=20, color="#2f6fed", edgecolor="#1e2127", alpha=0.9)
        ax1.axvline(med_score, color="#ff7b72", linestyle="--", linewidth=1.6, label=f"Mediāna ({med_score:.1f})")
        thr = self.win.min_score.value()
        if thr > 0:
            ax1.axvline(thr, color="#7ad99b", linestyle="-", linewidth=1.6, label=f"Filtrs (≥{thr:.0f})")
        else:
            ax1.axvline(80, color="#7ad99b", linestyle=":", linewidth=1.6, label="Slieksnis ≥80")
        ax1.set_title("Kopējā lietderības vērtējuma sadalījums", fontsize=10)
        ax1.set_xlabel("Vērtējums (0–100)", fontsize=8.5)
        ax1.set_ylabel("Video skaits", fontsize=8.5)
        ax1.grid(True, color=grid_c, alpha=0.5)
        ax1.legend(facecolor="#2a2f39", edgecolor="#3b4252", labelcolor=fg, fontsize=8)

        # 2) Apakšvērtējumu vidējie rādītāji
        ax2 = axes[0][1]
        sub_keys = [
            ("Tehniskais", [i.subscores.technical for i in items if i.subscores.technical is not None]),
            ("Garums", [i.subscores.duration for i in items if i.subscores.duration is not None]),
            ("Kustība", [i.subscores.motion for i in items if i.subscores.motion is not None]),
            ("Asums", [i.subscores.sharpness for i in items if i.subscores.sharpness is not None]),
            ("Ekspozīcija", [i.subscores.exposure for i in items if i.subscores.exposure is not None]),
        ]
        names = [k for k, vals in sub_keys if vals]
        means = [float(np.mean(vals)) for _, vals in sub_keys if vals]
        cols = ["#4a84f5", "#5cb85c", "#f0ad4e", "#b07cc6", "#39c5bb"][: len(names)]
        bars = ax2.bar(names, means, color=cols, alpha=0.88)
        ax2.set_ylim(0, 112)
        ax2.set_title("Vidējie apakšvērtējumi arhīvā", fontsize=10)
        ax2.set_ylabel("Punkti (0–100)", fontsize=8.5)
        ax2.grid(True, axis="y", color=grid_c, alpha=0.5)
        for b, m in zip(bars, means):
            ax2.text(b.get_x() + b.get_width() / 2, m + 2, f"{m:.1f}",
                     ha="center", va="bottom", color=fg, fontsize=8)

        # 3) Lielākie notikumi (Top 8)
        ax3 = axes[1][0]
        top_ev = sorted(events, key=lambda e: len(e.items), reverse=True)[:8][::-1]
        ev_labels = [e.name[:26] for e in top_ev]
        ev_counts = [len(e.items) for e in top_ev]
        ev_avgs = [float(np.mean([i.score for i in e.items])) for e in top_ev]
        ev_colors = ["#2e7d4f" if a >= 80 else ("#8a7a22" if a >= 60 else "#8c3b3b") for a in ev_avgs]
        hbars = ax3.barh(ev_labels, ev_counts, color=ev_colors, alpha=0.9)
        ax3.set_title("Lielākie notikumi (krāsa = vid. kvalitāte)", fontsize=10)
        ax3.set_xlabel("Video skaits notikumā", fontsize=8.5)
        ax3.grid(True, axis="x", color=grid_c, alpha=0.5)
        max_c = max(ev_counts) if ev_counts else 1
        ax3.set_xlim(0, max_c * 1.22)
        for b, cnt, avg in zip(hbars, ev_counts, ev_avgs):
            ax3.text(cnt + max_c * 0.02, b.get_y() + b.get_height() / 2,
                     f"{cnt} ({avg:.0f}p)", va="center", color=fg, fontsize=8)

        # 4) Vērtējums pa konteineru formātiem
        ax4 = axes[1][1]
        by_ext: dict[str, list[float]] = {}
        for i in items:
            by_ext.setdefault(i.path.suffix.upper() or "CITS", []).append(i.score)
        ordered_exts = sorted(by_ext.items(), key=lambda kv: -len(kv[1]))
        ext_labels = [f"{ext}\n(n={len(vals)})" for ext, vals in ordered_exts]
        ext_data = [vals for _, vals in ordered_exts]
        bp = ax4.boxplot(ext_data, tick_labels=ext_labels, patch_artist=True)
        palette = ["#4a84f5", "#5cb85c", "#f0ad4e", "#d9534f", "#b07cc6"]
        for idx, patch in enumerate(bp["boxes"]):
            patch.set_facecolor(palette[idx % len(palette)])
            patch.set_alpha(0.75)
            patch.set_edgecolor(fg)
        for part in ("whiskers", "caps", "medians"):
            for line in bp[part]:
                line.set_color("#ffffff" if part == "medians" else fg)
        ax4.set_title("Kvalitātes sadalījums pa formātiem", fontsize=10)
        ax4.set_ylabel("Vērtējums (0–100)", fontsize=8.5)
        ax4.grid(True, axis="y", color=grid_c, alpha=0.5)

        self.fig.tight_layout()
        self.canvas.draw()

    def _save_png(self):
        path, _ = QFileDialog.getSaveFileName(self, "Saglabāt statistikas grafikus", "eventsift_statistika.png", "PNG (*.png)")
        if path:
            self.fig.savefig(path, dpi=220, facecolor=self.fig.get_facecolor())


class MainWindow(QMainWindow):
    def __init__(self, cfg: dict, config_path: Path | None = None):
        super().__init__()
        self.cfg = cfg
        self.config_path = config_path or (Path(__file__).resolve().parent.parent / "config.yaml")
        self.items: list = []
        self.events: list = []
        self.visible: list = []
        self.manual_selected: set[Path] = set()
        self.custom_event_names: dict[int, str] = {}
        self.weight_sliders: dict[str, QSlider] = {}
        self.weight_pct_labels: dict[str, QLabel] = {}
        self._updating_table = False
        self.worker = None
        self.setWindowTitle(f"{APP_NAME} – Notikumu organizēšana un kvalitātes filtrēšana")
        self.resize(1400, 880)
        self._build_ui()

    # ---------- UI ----------
    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setSpacing(6)

        # 0) Programmas nosaukuma virsraksta josla
        header = QFrame()
        header.setStyleSheet(
            "QFrame { background: #242933; border: 1px solid #343a46; "
            "border-left: 4px solid #2f6fed; border-radius: 6px; }"
            "QLabel { border: none; background: transparent; }"
        )
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 6, 12, 6)
        self.brand_label = QLabel(
            "<span style='font-size:18px; font-weight:700; color:#ffffff'>Event</span>"
            "<span style='font-size:18px; font-weight:700; color:#6ca4ff'>Sift</span>"
        )
        sub_label = QLabel(
            "<span style='color:#9aa5b8; font-size:12px'>"
            "Notikumos balstīta video un foto organizēšana un kvalitātes filtrēšana</span>"
        )
        ver_label = QLabel(
            f"<span style='background:#2f3644; color:#b8c4d9; font-size:11px; "
            f"padding:2px 8px; border-radius:4px'>v{__version__}</span>"
        )
        hl.addWidget(self.brand_label)
        hl.addSpacing(10)
        hl.addWidget(sub_label)
        hl.addStretch(1)
        hl.addWidget(ver_label)
        layout.addWidget(header)

        # 1) Avots un grupēšana
        src_box = QGroupBox("1. Avots un grupēšana")
        src = QHBoxLayout(src_box)
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Mape ar video vai foto failiem…")
        btn_browse = QPushButton("Izvēlēties…")
        btn_browse.setObjectName("secondary")
        btn_browse.clicked.connect(self._choose_folder)
        self.media_combo = QComboBox()
        for label, key in (("Tikai video", "video"), ("Video + Foto", "both"), ("Tikai foto", "photo")):
            self.media_combo.addItem(label, key)
        m_idx = self.media_combo.findData(self.cfg.get("media_mode", "video"))
        if m_idx >= 0:
            self.media_combo.setCurrentIndex(m_idx)

        self.gap_spin = QDoubleSpinBox()
        self.gap_spin.setRange(1, 1440)
        self.gap_spin.setSuffix(" min")
        self.gap_spin.setValue(float(self.cfg["grouping"]["gap_minutes"]))
        self.sens_combo = QComboBox()
        for label, key in (("Zems jutīgums", "low"), ("Vidējs jutīgums", "medium"), ("Augsts jutīgums", "high")):
            self.sens_combo.addItem(label, key)
        self.sens_combo.setCurrentIndex(self.sens_combo.findData(self.cfg["grouping"]["sensitivity"]))
        self.dev_check = QCheckBox("Pēc ierīces")
        self.dev_check.setChecked(self.cfg["grouping"]["use_device"])
        self.gps_check = QCheckBox("Pēc GPS")
        self.gps_check.setChecked(self.cfg["grouping"]["use_gps"])
        self.suggest_check = QCheckBox("Ieteikt nosaukumus")
        self.suggest_check.setToolTip("Ģenerēt notikuma nosaukumu no datuma, diennakts laika un GPS vietas")
        self.suggest_check.setChecked(bool(self.cfg["grouping"].get("suggest_names", False)))
        self.cache_check = QCheckBox("Kešs")
        self.cache_check.setChecked(True)
        self.btn_analyze = QPushButton("Analizēt")
        self.btn_analyze.clicked.connect(self._start_analysis)

        src.addWidget(self.folder_edit, 1)
        src.addWidget(btn_browse)
        src.addWidget(self.media_combo)
        src.addWidget(QLabel("Sprīdis:"))
        src.addWidget(self.gap_spin)
        src.addWidget(self.sens_combo)
        src.addWidget(self.dev_check)
        src.addWidget(self.gps_check)
        src.addWidget(self.suggest_check)
        src.addWidget(self.cache_check)
        src.addWidget(self.btn_analyze)
        layout.addWidget(src_box)

        self.gap_spin.valueChanged.connect(self._regroup)
        self.sens_combo.currentIndexChanged.connect(self._regroup)
        self.dev_check.toggled.connect(self._regroup)
        self.gps_check.toggled.connect(self._regroup)
        self.suggest_check.toggled.connect(self._regroup)

        # 2) Filtri un notikuma nosaukuma rediģēšana
        fil_box = QGroupBox("2. Filtri un notikuma nosaukums")
        fil = QHBoxLayout(fil_box)
        self.min_score = QDoubleSpinBox()
        self.min_score.setRange(0, 100)
        self.min_score.setDecimals(0)
        self.event_combo = QComboBox()
        self.event_combo.setMinimumWidth(220)
        self.device_combo = QComboBox()
        self.type_filter_combo = QComboBox()
        for label, key in (("Visi tipi", None), ("Tikai video", "video"), ("Tikai foto", "photo")):
            self.type_filter_combo.addItem(label, key)
        self.hide_burst_check = QCheckBox("Bez sēriju dubl.")
        self.hide_burst_check.setToolTip("Paslēpt līdzīgos sērijveida foto dublikātus (dHash), atstājot asāko kadru")
        self.event_name_edit = QLineEdit()
        self.event_name_edit.setPlaceholderText("Izvēlies vienību vai notikumu pārsaukšanai…")
        self.btn_use_suggested = QPushButton("Ieteikt")
        self.btn_use_suggested.setObjectName("secondary")
        self.btn_use_suggested.setToolTip("Ievietot automātisko nosaukuma ieteikumu no datuma/GPS")
        self.btn_use_suggested.clicked.connect(self._fill_suggested_event_name)
        self.btn_rename_event = QPushButton("Pārsaukt")
        self.btn_rename_event.setObjectName("secondary")
        self.btn_rename_event.clicked.connect(self._rename_active_event)
        self.count_label = QLabel("")

        fil.addWidget(QLabel("Min. vērt.:"))
        fil.addWidget(self.min_score)
        fil.addWidget(QLabel("Notikums:"))
        fil.addWidget(self.event_combo)
        fil.addWidget(QLabel("Ierīce:"))
        fil.addWidget(self.device_combo)
        fil.addWidget(self.type_filter_combo)
        fil.addWidget(self.hide_burst_check)
        fil.addSpacing(8)
        fil.addWidget(QLabel("Nosaukums:"))
        fil.addWidget(self.event_name_edit, 1)
        fil.addWidget(self.btn_use_suggested)
        fil.addWidget(self.btn_rename_event)
        fil.addSpacing(8)
        fil.addWidget(self.count_label)
        layout.addWidget(fil_box)

        self.min_score.valueChanged.connect(self._populate)
        self.event_combo.currentIndexChanged.connect(self._on_event_filter_changed)
        self.device_combo.currentIndexChanged.connect(self._populate)
        self.type_filter_combo.currentIndexChanged.connect(self._populate)
        self.hide_burst_check.toggled.connect(self._populate)

        # 3) Tabula + Labais panelis (Priekšskatījums + Svaru slīdņi)
        self.model = QStandardItemModel(0, len(COLUMNS))
        self.model.setHorizontalHeaderLabels(COLUMNS)
        self.model.itemChanged.connect(self._on_item_changed)
        self.proxy = QSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.UserRole)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.selectionModel().currentRowChanged.connect(self._on_select)

        right_panel = QWidget()
        rl = QVBoxLayout(right_panel)
        rl.setContentsMargins(0, 0, 0, 0)

        side = QGroupBox("Priekšskatījums")
        sl = QVBoxLayout(side)
        self.thumb = QLabel("Izvēlies video tabulā")
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setMinimumSize(340, 185)
        self.thumb.setFrameShape(QFrame.StyledPanel)
        self.details = QLabel("")
        self.details.setTextFormat(Qt.RichText)
        self.details.setWordWrap(True)
        self.details.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        sl.addWidget(self.thumb)
        sl.addWidget(self.details, 1)
        rl.addWidget(side, 1)

        weights_box = QGroupBox("Vērtējuma svari (reāllaikā)")
        wl = QVBoxLayout(weights_box)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        init_w = self.cfg["scoring"]["weights"]
        for row_idx, key in enumerate(WEIGHT_KEYS):
            lbl = QLabel(WEIGHT_LABELS[key])
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(int(round(float(init_w.get(key, 0.0)) * 100)))
            slider.valueChanged.connect(self._on_weights_changed)
            pct = QLabel("0%")
            pct.setMinimumWidth(38)
            pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.weight_sliders[key] = slider
            self.weight_pct_labels[key] = pct
            grid.addWidget(lbl, row_idx, 0)
            grid.addWidget(slider, row_idx, 1)
            grid.addWidget(pct, row_idx, 2)
        wl.addLayout(grid)

        w_btns = QHBoxLayout()
        self.exp_check = QCheckBox("Ekspozīcija")
        self.exp_check.setChecked(bool(self.cfg["scoring"].get("use_exposure", True)))
        self.exp_check.toggled.connect(self._on_weights_changed)
        btn_reset_w = QPushButton("Noklusējums")
        btn_reset_w.setObjectName("secondary")
        btn_reset_w.clicked.connect(self._reset_weights)
        btn_save_w = QPushButton("Saglabāt YAML")
        btn_save_w.setObjectName("secondary")
        btn_save_w.clicked.connect(self._save_weights_yaml)
        w_btns.addWidget(self.exp_check)
        w_btns.addStretch(1)
        w_btns.addWidget(btn_reset_w)
        w_btns.addWidget(btn_save_w)
        wl.addLayout(w_btns)
        rl.addWidget(weights_box)
        self._update_weight_labels()

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.table)
        split.addWidget(right_panel)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)

        # 4) Eksports, salīdzināšana un organizēšana
        act_box = QGroupBox("3. Eksports, novērtēšana un organizēšana")
        act = QHBoxLayout(act_box)
        self.btn_csv = QPushButton("Eksportēt CSV")
        self.btn_json = QPushButton("Eksportēt JSON")
        self.btn_stats = QPushButton("Statistika…")
        self.btn_stats.setObjectName("secondary")
        self.btn_stats.setToolTip("Atvērt arhīva kopsavilkuma un grafiku paneli")
        self.btn_compare = QPushButton("Precision / Recall…")
        self.btn_compare.setObjectName("accent")
        self.btn_compare.setToolTip("Salīdzināt rīka atlasi ar manuālo atlasi (tabulas ķekšiem vai CSV)")
        self.btn_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_json.clicked.connect(lambda: self._export("json"))
        self.btn_stats.clicked.connect(self._open_statistics)
        self.btn_compare.clicked.connect(self._open_comparison)

        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("Mērķa mape…")
        btn_dest = QPushButton("…")
        btn_dest.setObjectName("secondary")
        btn_dest.clicked.connect(self._choose_dest)
        self.mode_combo = QComboBox()
        for label, key in (("Dry-run (tikai parādīt)", "dry-run"), ("Kopēt", "copy"), ("Pārvietot", "move")):
            self.mode_combo.addItem(label, key)
        self.rename_check = QCheckBox("Pārsaukt (datums_laiks_)")
        self.btn_org = QPushButton("Organizēt atlasītos")
        self.btn_org.clicked.connect(self._organize)

        act.addWidget(self.btn_csv)
        act.addWidget(self.btn_json)
        act.addWidget(self.btn_stats)
        act.addWidget(self.btn_compare)
        act.addSpacing(14)
        act.addWidget(self.dest_edit, 1)
        act.addWidget(btn_dest)
        act.addWidget(self.mode_combo)
        act.addWidget(self.rename_check)
        act.addWidget(self.btn_org)
        layout.addWidget(act_box)

        # Statusa josla
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().showMessage("Gatavs. Izvēlies mapi un spied „Analizēt”.")
        self._set_actions_enabled(False)

    def _set_actions_enabled(self, on: bool):
        for b in (self.btn_csv, self.btn_json, self.btn_stats, self.btn_compare, self.btn_org,
                  self.btn_use_suggested, self.btn_rename_event):
            b.setEnabled(on)

    # ---------- vērtējuma svari ----------
    def _update_weight_labels(self):
        use_exp = self.exp_check.isChecked()
        self.weight_sliders["exposure"].setEnabled(use_exp)
        raw = {
            k: (0 if (k == "exposure" and not use_exp) else self.weight_sliders[k].value())
            for k in WEIGHT_KEYS
        }
        total = sum(raw.values())
        for k in WEIGHT_KEYS:
            pct = (100.0 * raw[k] / total) if total > 0 else 0.0
            self.weight_pct_labels[k].setText(f"{pct:.0f}%")

    def _sync_weights_to_cfg(self) -> bool:
        use_exp = self.exp_check.isChecked()
        raw = {
            k: (0 if (k == "exposure" and not use_exp) else self.weight_sliders[k].value())
            for k in WEIGHT_KEYS
        }
        total = sum(raw.values())
        if total <= 0:
            return False
        self.cfg["scoring"]["use_exposure"] = use_exp
        self.cfg["scoring"]["weights"] = {k: raw[k] / total for k in WEIGHT_KEYS}
        return True

    def _on_weights_changed(self, *_):
        self._update_weight_labels()
        if not self._sync_weights_to_cfg():
            self.statusBar().showMessage("Vismaz vienam svaram jābūt > 0.")
            return
        if not self.items:
            return
        selected_path = self._selected_item_path()
        recompute_scores(self.items, self.cfg)
        detect_photo_bursts(self.items, self.cfg["scoring"].get("burst", {}))
        self._populate(preserve_path=selected_path)

    def _reset_weights(self):
        defaults = DEFAULT_CONFIG["scoring"]["weights"]
        for k, sl in self.weight_sliders.items():
            sl.blockSignals(True)
            sl.setValue(int(round(defaults[k] * 100)))
            sl.blockSignals(False)
        self.exp_check.blockSignals(True)
        self.exp_check.setChecked(DEFAULT_CONFIG["scoring"]["use_exposure"])
        self.exp_check.blockSignals(False)
        self._on_weights_changed()

    def _save_weights_yaml(self):
        if not self._sync_weights_to_cfg():
            QMessageBox.warning(self, "Nederīgi svari", "Vismaz vienam svaram jābūt lielākam par 0.")
            return
        try:
            saved = save_scoring_weights(
                self.config_path,
                self.cfg["scoring"]["weights"],
                self.cfg["scoring"]["use_exposure"],
            )
        except OSError as exc:
            QMessageBox.critical(self, "Kļūda", f"Neizdevās saglabāt konfigurāciju: {exc}")
            return
        self.statusBar().showMessage(f"Svari saglabāti: {saved}")

    # ---------- notikumu nosaukumi ----------
    def _active_event(self):
        eid = self.event_combo.currentData()
        if eid is None:
            it = self._selected_item()
            eid = it.event_id if it is not None else None
        if eid is None:
            return None
        return next((e for e in self.events if e.id == eid), None)

    def _on_event_filter_changed(self, *_):
        ev = self._active_event()
        if ev is not None:
            self.event_name_edit.setText(ev.name)
            self.event_name_edit.setToolTip(f"Ieteikums: {ev.suggested_name}")
        self._populate()

    def _fill_suggested_event_name(self):
        ev = self._active_event()
        if ev is None:
            QMessageBox.information(self, "Izvēlies notikumu", "Izvēlies notikumu filtrā vai video tabulā.")
            return
        self.event_name_edit.setText(ev.suggested_name)
        self._rename_active_event()

    def _rename_active_event(self):
        ev = self._active_event()
        new_name = self.event_name_edit.text().strip()
        if ev is None or not new_name:
            return
        ev.name = new_name
        self.custom_event_names[ev.id] = new_name
        cur_eid = self.event_combo.currentData()
        self._refresh_filter_options()
        if cur_eid is not None:
            idx = self.event_combo.findData(cur_eid)
            if idx >= 0:
                self.event_combo.blockSignals(True)
                self.event_combo.setCurrentIndex(idx)
                self.event_combo.blockSignals(False)
        self._refresh_selected_details()
        self.statusBar().showMessage(f"Notikums {ev.id} pārsaukts: {new_name}")

    # ---------- darbības ----------
    def _choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Izvēlies mapi ar video")
        if d:
            self.folder_edit.setText(d)

    def _choose_dest(self):
        d = QFileDialog.getExistingDirectory(self, "Izvēlies mērķa mapi")
        if d:
            self.dest_edit.setText(d)

    def _apply_settings(self):
        self.cfg["media_mode"] = self.media_combo.currentData()
        g = self.cfg["grouping"]
        g["gap_minutes"] = self.gap_spin.value()
        g["sensitivity"] = self.sens_combo.currentData()
        g["use_device"] = self.dev_check.isChecked()
        g["use_gps"] = self.gps_check.isChecked()
        g["suggest_names"] = self.suggest_check.isChecked()
        self._sync_weights_to_cfg()

    def _start_analysis(self):
        folder = self.folder_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, "Nav mapes", "Vispirms izvēlies mapi ar video.")
            return
        self._apply_settings()
        self.btn_analyze.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.statusBar().showMessage("Analizēju video…")
        self.worker = AnalysisWorker(folder, copy.deepcopy(self.cfg), self.cache_check.isChecked())
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_progress(self, i, n):
        self.progress.setRange(0, max(n, 1))
        self.progress.setValue(i)
        self.statusBar().showMessage(f"Analizēju video {i}/{n}…")

    def _on_failed(self, msg):
        self.btn_analyze.setEnabled(True)
        self.progress.setVisible(False)
        self.statusBar().showMessage("Kļūda.")
        QMessageBox.critical(self, "Kļūda", msg)

    def _on_done(self, items, problems):
        self.btn_analyze.setEnabled(True)
        self.progress.setVisible(False)
        self.custom_event_names.clear()
        self.manual_selected.clear()
        self.set_data(items)
        n_vid = sum(not i.is_photo for i in items)
        n_ph = sum(i.is_photo for i in items)
        if n_ph and n_vid:
            parts_txt = f"{n_vid} video, {n_ph} foto"
        elif n_ph:
            parts_txt = f"{n_ph} foto"
        else:
            parts_txt = f"{n_vid} video"
        if not items:
            msg = "Nav atrasts neviens atbilstošs fails."
        else:
            msg = f"Gatavs: {parts_txt}, {len(self.events)} notikumi."
        if problems:
            msg += f" Izlaisti faili: {len(problems)}."
            QMessageBox.warning(self, "Daži faili izlaisti",
                                "\n".join(f"{Path(p).name}: {m}" for p, m in problems[:15]))
        self.statusBar().showMessage(msg)

    def set_data(self, items: list):
        """Ielādē jau analizētus failus (izmanto arī ekrānšāviņu skripts un testi)."""
        self.items = items
        if not self.items:
            self.events, self.visible = [], []
            self._updating_table = True
            try:
                self.model.removeRows(0, self.model.rowCount())
            finally:
                self._updating_table = False
            self._refresh_filter_options()
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("Izvēlies failu tabulā")
            self.details.setText("")
            self.event_name_edit.setText("")
            self._update_count_label()
            self._set_actions_enabled(False)
            return
        recompute_scores(self.items, self.cfg)
        self._regroup()

    def _regroup(self, *_):
        if not self.items:
            return
        self._apply_settings()
        self.events = group_items(self.items, self.cfg)
        for ev in self.events:
            if ev.id in self.custom_event_names:
                ev.name = self.custom_event_names[ev.id]
        self._refresh_filter_options()
        self._populate()
        self._set_actions_enabled(True)

    def _refresh_filter_options(self):
        for combo, first in ((self.event_combo, "Visi"), (self.device_combo, "Visas")):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, None)
        for ev in self.events:
            self.event_combo.addItem(f"{ev.id}. {ev.name} ({len(ev.items)})", ev.id)
        for dev in sorted({i.device for i in self.items if i.device}):
            self.device_combo.addItem(dev, dev)
        self.event_combo.blockSignals(False)
        self.device_combo.blockSignals(False)

    def _selected_item(self):
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        src = self.proxy.mapToSource(idx)
        cell = self.model.item(src.row(), 0)
        return cell.data(ROLE_ITEM) if cell is not None else None

    def _selected_item_path(self):
        it = self._selected_item()
        return it.path if it is not None else None

    def _on_item_changed(self, item: QStandardItem):
        if self._updating_table or item.column() != COL_MANUAL:
            return
        row_cell = self.model.item(item.row(), 0)
        if row_cell is None:
            return
        vid = row_cell.data(ROLE_ITEM)
        if vid is None:
            return
        checked = item.checkState() == Qt.Checked
        item.setData(1 if checked else 0, Qt.UserRole)
        if checked:
            self.manual_selected.add(vid.path)
        else:
            self.manual_selected.discard(vid.path)
        self._update_count_label()

    def _update_count_label(self):
        extra = f" · Manuāli: {len(self.manual_selected)}" if self.manual_selected else ""
        self.count_label.setText(f"Rādīti {len(self.visible)}/{len(self.items)}{extra}")

    def _populate(self, *_, preserve_path=None):
        self._updating_table = True
        try:
            self.visible = filter_items(
                self.items,
                min_score=self.min_score.value() if self.min_score.value() > 0 else None,
                event_id=self.event_combo.currentData(),
                device=self.device_combo.currentData(),
                media_type=self.type_filter_combo.currentData(),
                hide_burst_duplicates=self.hide_burst_check.isChecked(),
            )
            self.model.removeRows(0, self.model.rowCount())
            for it in self.visible:
                s = it.subscores
                sub = lambda v: make_cell("-" if v is None else f"{v:.0f}", -1 if v is None else v, True)
                score_cell = make_cell(f"{it.score:.1f}", it.score, True)
                score_cell.setBackground(QBrush(score_color(it.score)))

                if it.is_photo:
                    if it.burst_id is not None:
                        dur_txt = "Foto ★" if it.burst_best else "Foto (d)"
                    else:
                        dur_txt = "Foto"
                    dur_sort = -1.0 if (it.burst_id and not it.burst_best) else 0.0
                else:
                    dur_txt = f"{it.duration:.0f} s"
                    dur_sort = it.duration

                is_sel = it.path in self.manual_selected
                chk = QStandardItem("")
                chk.setEditable(False)
                chk.setCheckable(True)
                chk.setCheckState(Qt.Checked if is_sel else Qt.Unchecked)
                chk.setData(1 if is_sel else 0, Qt.UserRole)

                row = [
                    make_cell(str(it.event_id), it.event_id or 0, True),
                    make_cell(f"{it.start_time:%Y-%m-%d %H:%M:%S}", it.start_time.timestamp()),
                    make_cell(it.path.name),
                    make_cell(it.device or "-"),
                    make_cell(dur_txt, dur_sort, True),
                    make_cell(f"{it.metadata.width}x{it.metadata.height}",
                              it.metadata.width * it.metadata.height),
                    score_cell, sub(s.technical), sub(s.duration), sub(s.motion),
                    sub(s.sharpness), sub(s.exposure), chk,
                ]
                row[0].setData(it, ROLE_ITEM)
                self.model.appendRow(row)

            self.table.sortByColumn(COL_SCORE, Qt.DescendingOrder)
            widths = (42, 132, 138, 112, 58, 82, 78, 46, 46, 48, 52, 46, 62)
            for col, w in enumerate(widths):
                self.table.setColumnWidth(col, w)
            self._update_count_label()
        finally:
            self._updating_table = False

        if preserve_path is not None:
            for r in range(self.proxy.rowCount()):
                src = self.proxy.mapToSource(self.proxy.index(r, 0))
                cell = self.model.item(src.row(), 0)
                if cell and cell.data(ROLE_ITEM).path == preserve_path:
                    self.table.selectRow(r)
                    self._refresh_selected_details()
                    break

    def _on_select(self, current, _previous):
        if not current.isValid():
            return
        src = self.proxy.mapToSource(current)
        it = self.model.item(src.row(), 0).data(ROLE_ITEM)
        pm = middle_frame_pixmap(it.path, duration=it.duration,
                                 ffprobe_path=self.cfg.get("ffprobe_path"))
        if pm:
            self.thumb.setPixmap(pm)
        else:
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("Sīktēls nav pieejams")

        ev = next((e for e in self.events if e.id == it.event_id), None)
        if ev is not None and self.event_combo.currentData() is None:
            self.event_name_edit.setText(ev.name)
            self.event_name_edit.setToolTip(f"Ieteikums: {ev.suggested_name}")
        self._render_details(it, ev)

    def _refresh_selected_details(self):
        it = self._selected_item()
        if it is not None:
            ev = next((e for e in self.events if e.id == it.event_id), None)
            self._render_details(it, ev)

    def _render_details(self, it, ev):
        s, m = it.subscores, it.metadata
        fmt = lambda v: "–" if v is None else f"{v:.0f}"
        ev_title = f"{ev.name}" if ev else f"Notikums {it.event_id}"
        rel_display = it.path.name
        root_txt = self.folder_edit.text().strip()
        if root_txt:
            try:
                rel_display = it.path.resolve().relative_to(Path(root_txt).resolve()).as_posix()
            except ValueError:
                pass
        sug_line = ""
        if ev and ev.suggested_name and ev.suggested_name != ev.name:
            sug_line = f"<br><span style='color:#8fb4ff'>Ieteikums: {ev.suggested_name}</span>"
        warn = "".join(f"<br><span style='color:#e0b050'>⚠ {w}</span>" for w in it.warnings)
        if it.is_photo:
            mp = (m.width * m.height) / 1_000_000.0
            burst_txt = ""
            if it.burst_id is not None:
                burst_txt = f" · Sērija #{it.burst_id} ({'★ labākais' if it.burst_best else 'dublikāts'})"
            tech_line = f"Foto · {m.width}x{m.height} ({mp:.1f} MP) · {m.codec}{burst_txt}<br>"
        else:
            tech_line = f"{m.width}x{m.height} · {m.fps:g} fps · {m.codec} · {m.bitrate/1e6:.1f} Mb/s<br>"

        self.details.setText(
            f"<b>{rel_display}</b><br>"
            f"{ev_title} · {it.start_time:%Y-%m-%d %H:%M:%S}"
            f"{sug_line}<br>"
            f"{tech_line}"
            f"Ierīce: {it.device or '–'} · Avots: {m.time_source}<br>"
            f"<b>Vērtējums: {it.score:.1f}</b> "
            f"(Teh {fmt(s.technical)} · Gar {fmt(s.duration)} · "
            f"Kust {fmt(s.motion)} · Asum {fmt(s.sharpness)} · Eksp {fmt(s.exposure)})"
            f"{warn}"
        )

    def _open_statistics(self):
        if not self.items:
            return
        dlg = StatisticsDialog(self)
        dlg.exec()

    def _open_comparison(self):
        if not self.items:
            return
        dlg = ComparisonDialog(self)
        dlg.exec()

    def _export(self, kind: str):
        if not self.visible:
            QMessageBox.information(self, "Nav datu", "Nav ko eksportēt (pārbaudi filtrus).")
            return
        flt = "CSV (*.csv)" if kind == "csv" else "JSON (*.json)"
        path, _ = QFileDialog.getSaveFileName(self, "Saglabāt", f"eventsift_saraksts.{kind}", flt)
        if not path:
            return
        try:
            (export_csv if kind == "csv" else export_json)(path, self.visible, self.events)
        except OSError as exc:
            QMessageBox.critical(self, "Kļūda", f"Neizdevās saglabāt: {exc}")
            return
        self.statusBar().showMessage(f"Saglabāts: {path} ({len(self.visible)} video)")

    def _organize(self):
        dest = self.dest_edit.text().strip()
        if not dest:
            QMessageBox.warning(self, "Nav mērķa mapes", "Norādi mērķa mapi.")
            return
        mode = self.mode_combo.currentData()
        plan = plan_organization(self.events, dest, rename=self.rename_check.isChecked(),
                                 allowed=self.visible)
        if mode != "dry-run":
            ans = QMessageBox.question(
                self, "Apstiprinājums",
                f"{'Pārvietot' if mode == 'move' else 'Kopēt'} {len(plan)} failus uz:\n{dest}?")
            if ans != QMessageBox.Yes:
                return
        lines: list = []
        done, errors = execute_plan(plan, mode, log=lines.append)
        if mode == "dry-run":
            self._show_text("Dry-run: nekas netika mainīts", "\n".join(lines) or "Nav darbību.")
        else:
            msg = f"Pabeigts: {done} faili, kļūdas: {len(errors)}."
            if errors:
                msg += "\n\n" + "\n".join(f"{s}: {e}" for s, e in errors[:10])
            QMessageBox.information(self, "Rezultāts", msg)
            if mode == "move":
                self.items, self.events, self.visible = [], [], []
                self.manual_selected.clear()
                self.model.removeRows(0, self.model.rowCount())
                self._set_actions_enabled(False)
                self.statusBar().showMessage("Faili pārvietoti – analizē mapi no jauna.")

    def _show_text(self, title, text):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(900, 450)
        lay = QVBoxLayout(dlg)
        box = QPlainTextEdit(text)
        box.setReadOnly(True)
        lay.addWidget(box)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.exec()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            ans = QMessageBox.question(
                self, "Analīze vēl darbojas",
                "Failu analīze vēl nav pabeigta. Vai tiešām aizvērt programmu?",
            )
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            self.worker.wait(5000)
        super().closeEvent(event)


def load_default_config() -> dict:
    p = Path(__file__).resolve().parent.parent / "config.yaml"
    return load_config(str(p) if p.is_file() else None)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    cfg_path = Path(__file__).resolve().parent.parent / "config.yaml"
    try:
        cfg = load_config(str(cfg_path) if cfg_path.is_file() else None)
    except ConfigError as exc:
        QMessageBox.critical(None, "Konfigurācijas kļūda", str(exc))
        return 2
    win = MainWindow(cfg, config_path=cfg_path)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
