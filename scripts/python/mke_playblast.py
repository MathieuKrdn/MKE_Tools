"""MKE Playblast: viewport flipbook -> mp4 with a studio burn-in, saved in the project's dailies folder.

show() opens the dialog. Naming, framing, burn-in drawing and encoding are plain functions (no dialog),
shared with mke_screenshot. Settings are remembered in mke_projects_prefs.json (key "playblast").
"""
import datetime
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile

import hou
from hutil.Qt import QtCore, QtGui, QtWidgets

import mke_project
import projectSetup as ui

PREF_KEY = "playblast"
DEFAULTS = {
    "resolution": "Camera resolution", "custom_w": 1920, "custom_h": 1080, "scale": 100,
    "burn_scene": True, "burn_camera": True, "burn_frame": True, "burn_date": True,
    "burn_artist": True, "artist": "", "burn_custom": False, "custom_text": "",
    "font_size": 0, "font_family": "Arial", "keep_png": False, "crf": 18,
    "beauty": True, "hq_lighting": False, "supersample": 2, "open_after": True, "advanced_open": False,
    "max_width": 1920, "ratio": "Viewport", "custom_ratio": "16:9",
}
RESOLUTIONS = {"Camera resolution": None, "1920 x 1080": (1920, 1080), "1080 x 1080": (1080, 1080),
               "1080 x 1920": (1080, 1920), "3840 x 2160": (3840, 2160), "Custom": None}
CURRENT_VIEW = "Current view"
MAX_RENDER = 8192  # supersampling never renders bigger than this (width or height)


def load_settings():
    return {**DEFAULTS, **(mke_project.get_pref(PREF_KEY) or {})}


def save_settings(values):
    mke_project.set_pref(PREF_KEY, {**load_settings(), **values})


# ---------------------------------------------------------------- scene, camera, paths

def scene_viewer():
    viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
    if viewer is None:
        raise RuntimeError("No viewport (Scene View) open.")
    return viewer


def lop_stage(viewer):
    """The USD stage when the viewer shows a LOP network, else None."""
    if viewer.pwd().childTypeCategory() != hou.lopNodeTypeCategory():
        return None
    try:
        return viewer.stage()
    except hou.Error:
        return None


def list_cameras(viewer):
    """OBJ camera node paths, plus camera prim paths when the viewer is a LOP viewer."""
    cameras = sorted(n.path() for n in hou.nodeType(hou.objNodeTypeCategory(), "cam").instances())
    stage = lop_stage(viewer)
    if stage:
        cameras += [str(p.GetPath()) for p in stage.Traverse() if p.GetTypeName() == "Camera"]
    return cameras


def current_camera(viewport):
    """Path of the camera the viewport looks through (node or prim), None for a free view."""
    camera = viewport.camera()
    if camera is not None:
        return camera.path()
    try:
        return viewport.cameraPath() or None  # LOP viewer: prim path
    except (AttributeError, hou.Error):
        return None


def _camera_target(camera):
    node = hou.node(camera)
    return node if isinstance(node, hou.ObjNode) else camera


def camera_data(viewer, camera, frame=None):
    """(focal mm or None, (resx, resy) or None, aperture aspect or None) for a node or prim path."""
    if not camera:
        return None, None, None
    frame = hou.frame() if frame is None else frame
    node = hou.node(camera)
    if isinstance(node, hou.ObjNode):
        focal, resx, resy = node.parm("focal"), node.parm("resx"), node.parm("resy")
        res = (resx.evalAtFrame(frame), resy.evalAtFrame(frame)) if resx and resy else None
        return (focal.evalAtFrame(frame) if focal else None), res, (res[0] / res[1] if res else None)
    stage = lop_stage(viewer)
    prim = stage.GetPrimAtPath(camera) if stage else None
    if not prim:
        return None, None, None
    values = {n: prim.GetAttribute(n).Get(frame) for n in ("focalLength", "horizontalAperture", "verticalAperture")
              if prim.GetAttribute(n)}
    h, v, focal = values.get("horizontalAperture"), values.get("verticalAperture"), values.get("focalLength")
    if focal:  # USD lens values are in tenths of a scene unit
        from pxr import UsdGeom
        focal = round(focal * UsdGeom.GetStageMetersPerUnit(stage) * 100, 2)
    return focal, None, (h / v if h and v else None)


def viewport_aspect(viewport):
    size = viewport.size()
    return size[-2] / max(1, size[-1])


def scene_stem():
    return os.path.splitext(os.path.basename(hou.hipFile.path()))[0]


def output_dir(kind):
    """<dailies>/<kind> in a project (so the Projects dashboard's Media tab lists it), else $HIP/<kind>."""
    info = mke_project.find_project(hou.getenv("JOB") or hou.getenv("HIP") or os.getcwd())
    if info:
        shot = None if hou.hipFile.isNewFile() else mke_project.shot_for_path(info, hou.hipFile.path())
        return f"{mke_project.dailies_dir(info, shot)}/{kind}"
    return mke_project._slash(os.path.join(hou.getenv("HIP"), kind))


def next_version_path(folder, stem, ext):
    """folder/stem_v###ext, one above the highest version on disk: never overwrites, never reuses."""
    pattern = re.compile(re.escape(stem) + r"_v(\d{3,})(\.|_png$)")
    names = os.listdir(folder) if os.path.isdir(folder) else []
    used = [int(m.group(1)) for m in map(pattern.match, names) if m]
    return f"{folder}/{stem}_v{max(used, default=0) + 1:03d}{ext}"


def artist_name(settings):
    return settings.get("artist") or mke_project.get_pref("artist") or getpass.getuser()


# ---------------------------------------------------------------- framing

def even(value):
    return max(2, int(round(value)) // 2 * 2)


def render_size(width, height, aspect):
    """Smallest size with the source aspect that covers width x height (so a center crop keeps the framing)."""
    if aspect >= width / height:
        return even(height * aspect), even(height)
    return even(width), even(width / aspect)


def supersample_size(size, aspect, factor):
    """Flipbook size for a final size: factor times bigger (supersampling), at most MAX_RENDER wide/high."""
    w, h = render_size(size[0] * factor, size[1] * factor, aspect)
    k = min(1.0, MAX_RENDER / max(w, h))
    return even(w * k), even(h * k)


def load_frame(path):
    """Flipbook PNG -> 16-bit premultiplied image. The flipbook's edge antialiasing lives in the alpha:
    premultiplying composites it over black (the flipbook background); dropping the alpha gives jagged edges."""
    return QtGui.QImage(path).convertToFormat(QtGui.QImage.Format_RGBA64_Premultiplied)


def to_8bit(image):
    """16-bit image -> 8-bit RGB32 with a +-1 level triangular dither, so gradients don't band."""
    import numpy
    image = image.convertToFormat(QtGui.QImage.Format_RGBA64_Premultiplied)
    w, h = image.width(), image.height()
    rows = numpy.frombuffer(image.constBits(), numpy.uint16, count=image.sizeInBytes() // 2)
    rgb = rows.reshape(h, image.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)[..., :3] / 257.0
    rng = numpy.random.default_rng()
    rgb += rng.random(rgb.shape, numpy.float32) - rng.random(rgb.shape, numpy.float32)
    out = numpy.ascontiguousarray(numpy.clip(numpy.rint(rgb), 0, 255).astype(numpy.uint8))
    return QtGui.QImage(out.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).convertToFormat(QtGui.QImage.Format_RGB32)


def fit(image, width, height):
    """Center-crop image to width:height, then scale it to width x height."""
    iw, ih = image.width(), image.height()
    if iw * height > ih * width:
        cw = round(ih * width / height)
        image = image.copy((iw - cw) // 2, 0, cw, ih)
    else:
        ch = round(iw * height / width)
        image = image.copy(0, (ih - ch) // 2, iw, ch)
    if (image.width(), image.height()) != (width, height):
        image = image.scaled(width, height, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    return image


# ---------------------------------------------------------------- burn-in

def burnin_slots(settings, camera_label="", focal=None, frame_text=""):
    """Text per slot: top left/center/right, bottom left/center/right. Empty slots are not drawn."""
    camera = camera_label + (f"  ·  {focal:g} mm" if focal else "")
    return {
        "tl": scene_stem() if settings["burn_scene"] else "",
        "tc": settings["custom_text"] if settings["burn_custom"] else "",
        "tr": datetime.date.today().isoformat() if settings["burn_date"] else "",
        "bl": artist_name(settings) if settings["burn_artist"] else "",
        "bc": camera if settings["burn_camera"] and camera_label else "",
        "br": frame_text if settings["burn_frame"] else "",
    }


def draw_burnin(image, slots, font_family="Arial", font_size=0):
    """Semi-transparent black bands at the top and bottom, text in their corners and center. Edits image in place."""
    if not any(slots.values()):
        return image
    w, h = image.width(), image.height()
    size = font_size or max(10, round(h * 0.022))
    band, pad = round(size * 1.9), round(size * 0.7)
    painter = QtGui.QPainter(image)
    painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.TextAntialiasing)
    font = QtGui.QFont(font_family)
    font.setPixelSize(size)
    painter.setFont(font)
    aligns = (QtCore.Qt.AlignLeft, QtCore.Qt.AlignHCenter, QtCore.Qt.AlignRight)
    for y, keys in ((0, ("tl", "tc", "tr")), (h - band, ("bl", "bc", "br"))):
        if not any(slots.get(k) for k in keys):
            continue
        rect = QtCore.QRect(0, y, w, band)
        painter.fillRect(rect, QtGui.QColor(0, 0, 0, 150))
        painter.setPen(QtGui.QColor(235, 235, 235))
        for key, align in zip(keys, aligns):
            if slots.get(key):
                painter.drawText(rect.adjusted(pad, 0, -pad, 0), align | QtCore.Qt.AlignVCenter, slots[key])
    painter.end()
    return image


# ---------------------------------------------------------------- flipbook + encode

def flipbook(viewer, camera, start, end, size, out_pattern, beauty=True, hq_lighting=False):
    """Flipbook the current viewport through camera (None = as it is) to out_pattern ($F4), then put everything back."""
    viewport = viewer.curViewport()
    saved_camera, saved_default = current_camera(viewport), viewport.defaultCamera().stash()
    view_settings = viewport.settings()
    saved_lighting, saved_aa = view_settings.lighting(), view_settings.sceneAntialias()
    selected = hou.selectedNodes() if beauty else []  # the selection outline is drawn even in beauty pass
    settings = viewer.flipbookSettings().stash()
    settings.frameRange((start, end))
    settings.output(out_pattern)
    settings.outputToMPlay(False)
    settings.useResolution(True)
    settings.resolution(tuple(size))
    settings.beautyPassOnly(beauty)
    settings.antialias(hou.flipbookAntialias.HighQuality)
    try:
        view_settings.setSceneAntialias(16)
        for node in selected:
            node.setSelected(False)
        if camera and camera != saved_camera:
            viewport.setCamera(_camera_target(camera))
        if hq_lighting:
            view_settings.setLighting(hou.viewportLighting.HighQuality)
        viewer.flipbook(viewport, settings)
    finally:
        view_settings.setLighting(saved_lighting)
        view_settings.setSceneAntialias(saved_aa)
        for node in selected:
            node.setSelected(True)
        if camera and camera != saved_camera:
            if saved_camera:
                viewport.setCamera(_camera_target(saved_camera))
            else:
                viewport.useDefaultCamera()
                viewport.setDefaultCamera(saved_default)


def encode(pattern, start_frame, fps, out_path, crf=18):
    """pattern uses ffmpeg numbering (frame.%04d.png). Same encoder as the Daily flipbook, with a CRF of choice."""
    import mke_daily
    exe, codec = mke_daily.encoder()
    if "-crf" in codec:
        codec[codec.index("-crf") + 1] = str(crf)
        codec += ["-x264-params", "aq-mode=3"]  # keeps bits in flat dark areas: less banding
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cmd = exe + ["-y", "-hide_banner", "-loglevel", "error", "-framerate", f"{fps:g}", "-start_number", str(start_frame),
                 "-i", pattern, *codec, "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2:out_range=tv:flags=lanczos+accurate_rnd+full_chroma_int,"
                 "format=yuv420p",
                 "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-r", f"{fps:g}", out_path]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    result = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    if result.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError(f"Encoding failed: {result.stderr.strip()[-400:]}")
    return out_path


def playblast(settings, camera, start, end, fps, size, out_path):
    """Flipbook (supersampled) -> crop/downscale to size -> burn-in -> mp4. camera: node/prim path or None.
    The flipbook renders at full resolution x supersample, so the Scale option downsamples instead of rendering small."""
    viewer = scene_viewer()
    _, _, cam_aspect = camera_data(viewer, camera)
    aspect = cam_aspect or viewport_aspect(viewer.curViewport())
    tmp = tempfile.mkdtemp(prefix="mke_playblast_")
    try:
        factor = settings["supersample"] * 100 / settings["scale"]
        flipbook(viewer, camera, start, end, supersample_size(size, aspect, factor), f"{tmp}/frame.$F4.png",
                 settings["beauty"], settings["hq_lighting"])
        frames = sorted(n for n in os.listdir(tmp) if n.endswith(".png"))
        if not frames:
            raise RuntimeError("The flipbook made no image (cancelled?).")
        label = camera.rsplit("/", 1)[-1] if camera else ""
        with hou.InterruptableOperation("Burn-in", "Playblast burn-in", open_interrupt_dialog=True) as op:
            for i, name in enumerate(frames):
                frame = int(name.split(".")[-2])
                op.updateLongProgress(i / len(frames), f"Frame {frame}")
                image = to_8bit(fit(load_frame(f"{tmp}/{name}"), *size))
                focal = camera_data(viewer, camera, frame)[0]
                draw_burnin(image, burnin_slots(settings, label, focal, f"{frame} / {end}"),
                            settings["font_family"], settings["font_size"])
                image.save(f"{tmp}/{name}")
        encode(f"{tmp}/frame.%04d.png", int(frames[0].split(".")[-2]), fps, out_path, settings["crf"])
        if settings["keep_png"]:
            shutil.copytree(tmp, os.path.splitext(out_path)[0] + "_png")
        return out_path
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- shared widgets

class BurnInCard(QtWidgets.QFrame):
    """The burn-in checkboxes, shared by Playblast and Screenshot (same saved settings)."""

    ITEMS = [("burn_scene", "Scene name"), ("burn_camera", "Camera + focal length"), ("burn_frame", "Frame"),
             ("burn_date", "Date"), ("burn_artist", "Artist"), ("burn_custom", "Custom text")]

    def __init__(self, settings):
        super().__init__()
        self.boxes = {}
        for key, text in self.ITEMS:
            self.boxes[key] = QtWidgets.QCheckBox(text)
            self.boxes[key].setChecked(settings[key])
        self.artist = QtWidgets.QLineEdit(artist_name(settings))
        self.custom = QtWidgets.QLineEdit(settings["custom_text"])
        self.custom.setPlaceholderText("e.g. WIP for review")
        grid = QtWidgets.QGridLayout()
        plain = [b for k, b in self.boxes.items() if k not in ("burn_artist", "burn_custom")]
        for i, box in enumerate(plain):
            grid.addWidget(box, i // 2, i % 2)
        row = (len(plain) + 1) // 2
        for i, (key, field) in enumerate((("burn_artist", self.artist), ("burn_custom", self.custom))):
            box = self.boxes[key]
            field.setEnabled(box.isChecked())
            box.toggled.connect(field.setEnabled)
            grid.addWidget(box, row + i, 0)
            grid.addWidget(field, row + i, 1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(ui._card("Burn-in", [("", grid)]))

    def values(self):
        values = {key: box.isChecked() for key, box in self.boxes.items()}
        values.update(artist=self.artist.text().strip(), custom_text=self.custom.text())
        return values


def advanced_section(card, settings):
    """A '▸ Advanced' toggle above card, collapsed unless it was left open last time. Returns (toggle, card)."""
    toggle = QtWidgets.QToolButton()
    toggle.setText("Advanced")
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    toggle.setStyleSheet("QToolButton { border: none; color: #b0b0b0; }")

    def show(opened):
        toggle.setArrowType(QtCore.Qt.DownArrow if opened else QtCore.Qt.RightArrow)
        card.setVisible(opened)
        if card.window():
            card.window().adjustSize()

    toggle.toggled.connect(show)
    toggle.setChecked(settings["advanced_open"])
    show(settings["advanced_open"])
    return toggle


def supersample_combo(settings):
    combo = QtWidgets.QComboBox()
    for factor in (1, 2, 4):
        combo.addItem(f"{factor}x", factor)
    combo.setCurrentIndex(max(0, combo.findData(settings["supersample"])))
    combo.setToolTip("Render bigger, then downscale: smoother edges. 2x takes about 4x longer to render, 4x about 16x.")
    return combo


def font_combo(settings):
    combo = QtWidgets.QComboBox()
    combo.addItems(QtGui.QFontDatabase.families())
    combo.setCurrentText(settings["font_family"])
    combo.setMaxVisibleItems(20)
    return combo


def font_size_spin(settings):
    spin = ui._compact_spin(0, 200, settings["font_size"])
    spin.setSpecialValueText("Auto")
    spin.setToolTip("Auto: proportional to the image height")
    return spin


def output_row(path_label):
    button = QtWidgets.QToolButton()
    button.setText("Open folder")

    def open_folder():
        folder = os.path.dirname(path_label.toolTip())
        os.makedirs(folder, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    button.clicked.connect(open_folder)
    return ui._row(path_label, None, button)


def set_path_label(label, path):
    folder = os.path.dirname(path)
    short = folder if len(folder) < 60 else ".../" + "/".join(folder.split("/")[-3:])
    label.setText(f"{os.path.basename(path)}\nin {short}")
    label.setToolTip(path)


def _keep_open(dialog):
    global _dialogs
    _dialogs = [d for d in _dialogs if d.isVisible()] + [dialog]


_dialogs = []


# ---------------------------------------------------------------- dialog

def show():
    try:
        viewer = scene_viewer()
    except RuntimeError as error:
        hou.ui.displayMessage(str(error), severity=hou.severityType.Warning)
        return None
    dialog = PlayblastDialog(viewer, hou.qt.mainWindow())
    dialog.show()
    _keep_open(dialog)
    return dialog


class PlayblastDialog(QtWidgets.QDialog):
    def __init__(self, viewer, parent=None):
        super().__init__(parent)
        self.viewer = viewer
        self.setWindowTitle("MKE Playblast")
        self.setStyleSheet(ui.STYLE)
        self.setMinimumWidth(460)
        s = load_settings()

        self.camera = QtWidgets.QComboBox()
        self.camera.addItem(CURRENT_VIEW, None)
        for path in list_cameras(viewer):
            self.camera.addItem(path, path)
        current = current_camera(viewer.curViewport())
        self.camera.setCurrentIndex(max(0, self.camera.findData(current)))
        self.resolution = QtWidgets.QComboBox()
        self.resolution.addItems(list(RESOLUTIONS))
        self.resolution.setCurrentText(s["resolution"])
        self.custom_w = ui._compact_spin(16, 16384, s["custom_w"], 70)
        self.custom_h = ui._compact_spin(16, 16384, s["custom_h"], 70)
        self.custom_x = QtWidgets.QLabel("x")
        self.scale = QtWidgets.QComboBox()
        for pct in (100, 50, 25):
            self.scale.addItem(f"{pct} %", pct)
        self.scale.setCurrentIndex(max(0, self.scale.findData(s["scale"])))
        self.size_hint = ui._label("", "hint")
        self.start = ui._compact_spin(-100000, 100000, 0, 70)
        self.end = ui._compact_spin(-100000, 100000, 0, 70)
        self.fps = ui._spin(1, 240, 24, double=True)
        self.fps.setDecimals(2)
        self.fps.setFixedWidth(76)
        reset = QtWidgets.QToolButton()
        reset.setText("Reset to scene")
        reset.clicked.connect(self._reset_range)
        self._reset_range()

        self.burnin = BurnInCard(s)

        self.font_size = font_size_spin(s)
        self.font_family = font_combo(s)
        self.supersample = supersample_combo(s)
        self.crf = ui._compact_spin(0, 51, s["crf"], 60)
        self.crf.setToolTip("H.264 quality: lower is better and bigger (18 = visually lossless)")
        self.keep_png = QtWidgets.QCheckBox("Keep the PNG sequence")
        self.keep_png.setChecked(s["keep_png"])
        self.beauty = QtWidgets.QCheckBox("Hide grid, handles, guides and names")
        self.beauty.setChecked(s["beauty"])
        self.hq = QtWidgets.QCheckBox("High quality lighting")
        self.hq.setChecked(s["hq_lighting"])
        self.hq.setToolTip("Viewport lighting set to High Quality for the playblast (shadows and AO follow the "
                           "viewport's own settings), then put back")
        advanced = ui._card("Advanced", [
            ("Font", ui._row(self.font_family, "Size", self.font_size)),
            ("Supersample", ui._row(self.supersample, "Quality (CRF)", self.crf, None)),
            ("", ui._row(self.keep_png, None)),
            ("Viewport", ui._row(self.beauty, None)), ("", ui._row(self.hq, None)),
        ])
        self.advanced_toggle = advanced_section(advanced, s)

        self.path_label = ui._label("", "hint")
        self.path_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.open_after = QtWidgets.QCheckBox("Open when done")
        self.open_after.setChecked(s["open_after"])
        run = QtWidgets.QPushButton("Playblast")
        run.setObjectName("primary")
        run.setStyleSheet("padding: 9px; font-size: 11pt;")
        run.setDefault(True)
        run.clicked.connect(self._run)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(ui._card("Shot", [
            ("Camera", self.camera),
            ("Resolution", ui._row(self.resolution, self.custom_w, self.custom_x, self.custom_h)),
            ("Scale", ui._row(self.scale, self.size_hint, None)),
            ("Frames", ui._row(self.start, "→", self.end, "FPS", self.fps, None, reset)),
        ]))
        layout.addWidget(self.burnin)
        layout.addWidget(self.advanced_toggle)
        layout.addWidget(advanced)
        layout.addLayout(output_row(self.path_label))
        layout.addLayout(ui._row(self.open_after, None))
        layout.addWidget(run)

        for signal in (self.camera.currentIndexChanged, self.resolution.currentIndexChanged,
                       self.scale.currentIndexChanged, self.custom_w.valueChanged, self.custom_h.valueChanged):
            signal.connect(self._refresh)
        self._refresh()

    def _reset_range(self):
        start, end = hou.playbar.playbackRange()
        self.start.setValue(int(start))
        self.end.setValue(int(end))
        self.fps.setValue(hou.fps())

    def target_size(self):
        """Final (w, h), even numbers, after the scale."""
        choice = self.resolution.currentText()
        if choice == "Custom":
            size = (self.custom_w.value(), self.custom_h.value())
        elif choice == "Camera resolution":
            res = camera_data(self.viewer, self.camera.currentData())[1]
            if res is None:
                aspect = viewport_aspect(self.viewer.curViewport())
                res = (1920, 1920 / aspect)
            size = res
        else:
            size = RESOLUTIONS[choice]
        pct = self.scale.currentData()
        return even(size[0] * pct / 100), even(size[1] * pct / 100)

    def out_path(self):
        camera = self.camera.currentData()
        stem = f"{scene_stem()}_{camera.rsplit('/', 1)[-1] if camera else 'view'}"
        return next_version_path(output_dir("playblast"), mke_project.sanitize_name(stem), ".mp4")

    def _refresh(self, *_):
        custom = self.resolution.currentText() == "Custom"
        for widget in (self.custom_w, self.custom_x, self.custom_h):
            widget.setVisible(custom)
        self.size_hint.setText("{} x {}".format(*self.target_size()))
        set_path_label(self.path_label, self.out_path())

    def settings(self):
        values = {
            "resolution": self.resolution.currentText(), "custom_w": self.custom_w.value(),
            "custom_h": self.custom_h.value(), "scale": self.scale.currentData(),
            "font_size": self.font_size.value(), "font_family": self.font_family.currentText(),
            "crf": self.crf.value(), "supersample": self.supersample.currentData(), "keep_png": self.keep_png.isChecked(), "beauty": self.beauty.isChecked(),
            "hq_lighting": self.hq.isChecked(), "open_after": self.open_after.isChecked(),
            "advanced_open": self.advanced_toggle.isChecked(), **self.burnin.values(),
        }
        save_settings(values)
        return load_settings()

    def _run(self):
        if self.end.value() < self.start.value():
            hou.ui.displayMessage("The last frame must be after the first one.", severity=hou.severityType.Warning)
            return
        settings, path = self.settings(), self.out_path()
        self.hide()
        try:
            playblast(settings, self.camera.currentData(), self.start.value(), self.end.value(),
                      self.fps.value(), self.target_size(), path)
        except hou.OperationInterrupted:
            self.show()
            return
        except Exception as error:
            self.show()
            hou.ui.displayMessage(f"Playblast failed: {error}", severity=hou.severityType.Error)
            return
        self.accept()
        hou.ui.setStatusMessage(f"Playblast: {path}")
        if settings["open_after"]:
            os.startfile(path)
