"""MKE Screenshot: one-frame flipbook of the viewport, cropped to a ratio, burned-in, saved as PNG and copied to the clipboard.

show() opens the dialog. Shares settings, burn-in and framing code with mke_playblast.
"""
import os
import shutil
import tempfile

import hou
from hutil.Qt import QtCore, QtGui, QtWidgets

import mke_project
import mke_playblast as pb
import projectSetup as ui

WIDTHS = (720, 1080, 1920, 3840)
RATIOS = ("Viewport", "16:9", "9:16", "1:1", "4:3", "2.39:1", "Custom")


def parse_ratio(text):
    """'16:9' / '2.39:1' / '1.85' -> float, None if it can't be read."""
    try:
        w, _, h = text.replace("/", ":").partition(":")
        value = float(w) / float(h or 1)
        return value if value > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def screenshot(settings, width, ratio, out_path):
    """ratio: float, or None to keep the viewport/camera aspect. Returns the QImage, also saved to out_path."""
    viewer = pb.scene_viewer()
    viewport = viewer.curViewport()
    camera = pb.current_camera(viewport)
    focal, _, cam_aspect = pb.camera_data(viewer, camera)
    aspect = cam_aspect or pb.viewport_aspect(viewport)
    size = (pb.even(width), pb.even(width / (ratio or aspect)))
    frame = int(hou.frame())
    tmp = tempfile.mkdtemp(prefix="mke_screenshot_")
    try:
        pb.flipbook(viewer, None, frame, frame, pb.supersample_size(size, aspect, settings["supersample"]),
                    f"{tmp}/frame.$F4.png",
                    settings["beauty"], False)
        frames = [n for n in os.listdir(tmp) if n.endswith(".png")]
        if not frames:
            raise RuntimeError("The flipbook made no image.")
        image = pb.to_8bit(pb.fit(pb.load_frame(f"{tmp}/{frames[0]}"), *size))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    label = camera.rsplit("/", 1)[-1] if camera else ""
    pb.draw_burnin(image, pb.burnin_slots(settings, label, focal, f"Frame {frame}"),
                   settings["font_family"], settings["font_size"])
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if not image.save(out_path):
        raise RuntimeError(f"Could not write {out_path}")
    return image


def out_path():
    stem = mke_project.sanitize_name(f"{pb.scene_stem()}_f{int(hou.frame()):04d}")
    return pb.next_version_path(pb.output_dir("screenshots"), stem, ".png")


def show():
    try:
        pb.scene_viewer()
    except RuntimeError as error:
        hou.ui.displayMessage(str(error), severity=hou.severityType.Warning)
        return None
    dialog = ScreenshotDialog(hou.qt.mainWindow())
    dialog.show()
    pb._keep_open(dialog)
    return dialog


class ScreenshotDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MKE Screenshot")
        self.setStyleSheet(ui.STYLE)
        self.setMinimumWidth(440)
        s = pb.load_settings()

        self.max_width = QtWidgets.QComboBox()
        for w in WIDTHS:
            self.max_width.addItem(str(w), w)
        self.max_width.setCurrentIndex(max(0, self.max_width.findData(s["max_width"])))
        self.ratio = QtWidgets.QComboBox()
        self.ratio.addItems(RATIOS)
        self.ratio.setCurrentText(s["ratio"])
        self.custom_ratio = QtWidgets.QLineEdit(s["custom_ratio"])
        self.custom_ratio.setPlaceholderText("16:9")
        self.custom_ratio.setFixedWidth(70)

        self.burnin = pb.BurnInCard(s)

        self.font_size = pb.font_size_spin(s)
        self.font_family = pb.font_combo(s)
        self.supersample = pb.supersample_combo(s)
        self.beauty = QtWidgets.QCheckBox("Hide grid, handles, guides and names")
        self.beauty.setChecked(s["beauty"])
        advanced = ui._card("Advanced", [
            ("Font", ui._row(self.font_family, "Size", self.font_size)),
            ("Supersample", ui._row(self.supersample, None)),
            ("Viewport", ui._row(self.beauty, None)),
        ])
        self.advanced_toggle = pb.advanced_section(advanced, s)

        self.path_label = ui._label("", "hint")
        self.path_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        run = QtWidgets.QPushButton("Take Screenshot")
        run.setObjectName("primary")
        run.setStyleSheet("padding: 9px; font-size: 11pt;")
        run.setDefault(True)
        run.clicked.connect(self._run)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(ui._card("Image", [
            ("Width", ui._row(self.max_width, None)),
            ("Aspect ratio", ui._row(self.ratio, self.custom_ratio, None)),
        ]))
        layout.addWidget(self.burnin)
        layout.addWidget(self.advanced_toggle)
        layout.addWidget(advanced)
        layout.addLayout(pb.output_row(self.path_label))
        layout.addWidget(run)
        self.ratio.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_):
        self.custom_ratio.setVisible(self.ratio.currentText() == "Custom")
        pb.set_path_label(self.path_label, out_path())

    def ratio_value(self):
        text = self.ratio.currentText()
        return None if text == "Viewport" else parse_ratio(self.custom_ratio.text() if text == "Custom" else text)

    def _run(self):
        if self.ratio.currentText() != "Viewport" and self.ratio_value() is None:
            hou.ui.displayMessage("Type a ratio like 16:9 or 2.39:1.", severity=hou.severityType.Warning)
            return
        pb.save_settings({
            "max_width": self.max_width.currentData(), "ratio": self.ratio.currentText(),
            "custom_ratio": self.custom_ratio.text().strip(), "font_size": self.font_size.value(),
            "font_family": self.font_family.currentText(), "beauty": self.beauty.isChecked(),
            "supersample": self.supersample.currentData(), "advanced_open": self.advanced_toggle.isChecked(), **self.burnin.values(),
        })
        path = out_path()
        try:
            image = screenshot(pb.load_settings(), self.max_width.currentData(), self.ratio_value(), path)
        except Exception as error:
            hou.ui.displayMessage(f"Screenshot failed: {error}", severity=hou.severityType.Error)
            return
        QtWidgets.QApplication.clipboard().setImage(image)
        hou.ui.setStatusMessage(f"Screenshot copied to the clipboard and saved: {path}")
        pb.set_path_label(self.path_label, out_path())


if __name__ == "__main__":
    assert parse_ratio("16:9") == 16 / 9 and parse_ratio("2.39:1") == 2.39 and parse_ratio("1.85") == 1.85
    assert parse_ratio("abc") is None and parse_ratio("1:0") is None
    print("ok")
