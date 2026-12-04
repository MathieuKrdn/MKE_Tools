"""HDRI library browser -> Dome Light LOP (Karma).

scan(roots)          lists the local HDRIs under one or more folders (no Houdini needed).
polyhaven_sync(dir)  fetches the Poly Haven HDRI catalog + thumbnails into <dir> (CC0, files downloaded on demand).
dome(path)           sets the HDRI on the selected Dome Light, or creates one in the current LOP network.
show_browser()       opens the browser window (MK Utils > HDRI Browser...).

Local thumbnails: <same name>.jpg/.png next to the HDRI, or in a Thumbnails folder anywhere in the library,
matched by name or by name suffix (AX_Studio_HDRI_001.exr <- Thumbnails/HDRI_001.jpg).
Poly Haven lives in <first library folder>/PolyHaven: polyhaven.json, Thumbnails/<id>.png, <id>_<res>.exr.
"""
import hashlib
import json
import os
import re
import urllib.request

HDRI_EXT = (".exr", ".hdr", ".rat", ".tx")
THUMB_EXT = (".jpg", ".jpeg", ".png")
THUMB_DIRS = ("thumbnails", "thumbnail", "thumbs", "previews", "preview")
DEFAULT_ROOTS = "S:/HDRI"
PH_DIR = "PolyHaven"
PH_API = "https://api.polyhaven.com"
PH_THUMB = "https://cdn.polyhaven.com/asset_img/thumbs/{}.png?width=256&height=128&format=png"  # without format the CDN may answer WebP
PH_RES = ("1k", "2k", "4k")  # 4k max on purpose
USER_AGENT = "MKE_Tools-HDRI-Browser"
PARM_TEXTURE = "xn__inputstexturefile_r3ah"


def _stem(name):
    return os.path.splitext(name)[0].lower()


def scan(roots, prefer=".exr"):
    """[{name, path, folder, thumb, formats, tags}] sorted by folder/name. One entry per HDRI, `prefer` format first.
    PolyHaven folders are skipped: polyhaven_entries() lists them."""
    order = (prefer,) + tuple(e for e in HDRI_EXT if e != prefer)
    found, thumbs = {}, {}
    for root in roots:
        root = os.path.normpath(root)
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d != PH_DIR]
            in_thumbs = os.path.basename(base).lower() in THUMB_DIRS
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                path = os.path.join(base, f).replace("\\", "/")
                if ext in THUMB_EXT:
                    thumbs.setdefault((root if in_thumbs else base, _stem(f)), path)
                elif ext in HDRI_EXT and not in_thumbs:
                    folder = os.path.relpath(base, root).replace("\\", "/")
                    entry = found.setdefault((base, _stem(f)), {
                        "name": os.path.splitext(f)[0], "folder": "" if folder == "." else folder,
                        "root": root, "files": {}})
                    entry["files"][ext] = path
    result = []
    for (base, stem), e in found.items():
        thumb = thumbs.get((base, stem)) or thumbs.get((e["root"], stem))  # beside it, then Thumbnails folder
        if thumb is None:  # suffix match, longest thumbnail name wins
            cands = [(len(s), p) for (r, s), p in thumbs.items() if r == e["root"] and stem.endswith(s)]
            thumb = max(cands)[1] if cands else None
        ext = next(x for x in order if x in e["files"])
        result.append({"name": e["name"], "path": e["files"][ext], "folder": e["folder"], "thumb": thumb,
                       "formats": sorted(e["files"]), "tags": ""})
    return sorted(result, key=lambda e: (e["folder"].lower(), e["name"].lower()))


# ---------------------------------------------------------------- Poly Haven


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=60)


def fetch_all(jobs, progress=None):
    """Downloads {local path: url} with 8 threads, skipping files already there. progress(done, total) -> False stops."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    missing = {p: u for p, u in jobs.items() if not os.path.isfile(p)}

    def fetch(path, url):
        with _get(url) as r:
            data = r.read()
        with open(path, "wb") as f:
            f.write(data)

    with ThreadPoolExecutor(8) as pool:
        futures = [pool.submit(fetch, p, u) for p, u in missing.items()]
        for done, _ in enumerate(as_completed(futures), 1):
            if progress and progress(done, len(missing)) is False:
                for fut in futures:
                    fut.cancel()
                break


def polyhaven_sync(ph_dir, progress=None, kind="hdris", thumb=PH_THUMB):
    """Catalog -> <ph_dir>/polyhaven.json, missing thumbnails -> <ph_dir>/Thumbnails. progress(done, total) -> False stops.
    kind: Poly Haven asset type (hdris, textures)."""
    with _get(f"{PH_API}/assets?t={kind}") as r:
        catalog = json.load(r)
    os.makedirs(f"{ph_dir}/Thumbnails", exist_ok=True)
    with open(f"{ph_dir}/polyhaven.json", "w", encoding="utf-8") as f:
        json.dump(catalog, f)
    fetch_all({f"{ph_dir}/Thumbnails/{i}.png": thumb.format(i) for i in catalog}, progress)
    return len(catalog)


def polyhaven_entries(ph_dir):
    """Browser entries from the cached catalog. path = 'polyhaven:<id>' until downloaded."""
    try:
        with open(f"{ph_dir}/polyhaven.json", encoding="utf-8") as f:
            catalog = json.load(f)
    except (OSError, ValueError):
        return []
    entries = []
    for asset_id, a in catalog.items():
        local = sorted((f for f in os.listdir(ph_dir) if f.startswith(asset_id + "_") and f.endswith(".exr")),
                       key=lambda f: PH_RES.index(f[len(asset_id) + 1:-4]) if f[len(asset_id) + 1:-4] in PH_RES else -1)
        thumb = f"{ph_dir}/Thumbnails/{asset_id}.png"
        entries.append({"name": a.get("name") or asset_id, "path": f"{ph_dir}/{local[-1]}" if local else f"polyhaven:{asset_id}",
                        "folder": f"{PH_DIR}/{(a.get('category') or 'Other').split('/')[0]}",
                        "thumb": thumb if os.path.isfile(thumb) else None, "formats": [".exr"],
                        "tags": " ".join(a.get("tags", []) + a.get("categories", []))})
    return sorted(entries, key=lambda e: (e["folder"].lower(), e["name"].lower()))


def polyhaven_download(asset_id, ph_dir, res="4k", progress=None):
    """<ph_dir>/<id>_<res>.exr (md5 checked; falls back to the highest resolution below `res`). Returns the path."""
    with _get(f"{PH_API}/files/{asset_id}") as r:
        files = json.load(r)["hdri"]
    res = next(x for x in reversed(PH_RES[:PH_RES.index(res) + 1]) if x in files)
    info = files[res]["exr"]
    path = f"{ph_dir}/{asset_id}_{res}.exr"
    if os.path.isfile(path):
        return path
    md5, done = hashlib.md5(), 0
    with _get(info["url"]) as r, open(path + ".part", "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            md5.update(chunk)
            done += len(chunk)
            if progress and progress(done, info["size"]) is False:
                break
    if md5.hexdigest() != info["md5"]:
        os.remove(path + ".part")
        raise OSError(f"Download of {asset_id} {res} cancelled or corrupt")
    os.replace(path + ".part", path)
    return path


# ---------------------------------------------------------------- Dome Light


def _safe(name):
    name = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "hdri"
    return "_" + name if name[0].isdigit() else name


def to_job_in(path, sub=""):
    """Copies the file to $JOB/IN[/sub] (once) and returns '$JOB/IN[/sub]/<file>'. No $JOB set: the library path, unchanged."""
    import shutil
    import hou
    job = hou.getenv("JOB")
    if not job or not os.path.isdir(job):
        return path
    rel = f"IN/{sub}" if sub else "IN"
    dest_dir = os.path.join(job, rel)
    dest = os.path.join(dest_dir, os.path.basename(path))
    if not os.path.isfile(dest) or os.path.getsize(dest) != os.path.getsize(path):
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copy2(path, dest + ".part")
        os.replace(dest + ".part", dest)
    return f"$JOB/{rel}/{os.path.basename(path)}"


def dome(path, replace=True):
    """Selected Dome Light gets the texture (replace=True), else a new one after the display node. Returns the node."""
    import hou
    import mke_megascans
    node = None
    if replace:
        node = next((n for n in hou.selectedNodes() if n.type().nameComponents()[2] == "domelight"), None)
    with hou.undos.group("MKE HDRI"):
        if node is None:
            parent = mke_megascans._lop_parent()
            node = parent.createNode("domelight", "dome_" + _safe(os.path.splitext(os.path.basename(path))[0]))
            mke_megascans._place(node)
        node.parm(PARM_TEXTURE).set(path)
    return node


# ---------------------------------------------------------------- drag and drop
# Thumbnails drag as JSON {"type": "mke_hdri", "path": ...} + the path as plain text (drops in any file field).
# The module itself is the network editor handler (nodegraphdrop registry, H22): drop in a LOP net = Dome Light there.

mime_type = "application/json"


def _payload(source):
    data = source.data(mime_type)
    if not isinstance(data, (str, bytes)):
        data = next(iter(data), "")
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    try:
        payload = json.loads(data)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) and payload.get("type") == "mke_hdri" else None


def accepts(source):
    return _payload(source) is not None


def choices(pane, source):
    return ["dome"], ["Create Dome Light"], ["Dome Light with this HDRI"]


def accept(pane, source, position, token):
    import hou
    payload = _payload(source)
    parent = pane.pwd()
    if payload is None or parent.childTypeCategory() != hou.lopNodeTypeCategory():
        return False
    path = payload["path"]
    with hou.undos.group("MKE HDRI"):
        node = parent.createNode("domelight", "dome_" + _safe(os.path.splitext(os.path.basename(path))[0]))
        node.parm(PARM_TEXTURE).set(path)
        node.setPosition(pane.cursorPosition() - node.size() * 0.5)  # mouse release point, centred
        node.setSelected(True, clear_all_selected=True)
    return True


def register_drop():
    import sys
    import nodegraphdrop
    nodegraphdrop.registerHandler(sys.modules[__name__])


# ---------------------------------------------------------------- browser


def _roots_pref():
    import mke_project
    return mke_project.get_pref("hdri_roots") or DEFAULT_ROOTS


def _with_progress(title, fn):
    """Runs fn(progress) under a cancellable Houdini progress bar."""
    import hou
    with hou.InterruptableOperation(title, open_interrupt_dialog=True) as op:
        def progress(done, total):
            try:
                op.updateProgress(done / max(total, 1))
            except hou.OperationInterrupted:
                return False
            return True
        return fn(progress)


def show_browser():
    """Focuses an existing MKE HDRI pane tab, else opens one as a floating Houdini panel."""
    import hou
    for tab in hou.ui.paneTabs():
        if tab.type() == hou.paneTabType.PythonPanel and tab.activeInterface() \
                and tab.activeInterface().name() == "mke_hdri":
            tab.setIsCurrentTab()
            return tab
    tab = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.PythonPanel, size=(1000, 680))
    tab.setActiveInterface(hou.pypanel.interfaceByName("mke_hdri"))
    tab.showToolbar(False)
    return tab


def HdriBrowser(parent=None):
    register_drop()
    return _browser_class()(parent)


def _browser_class():
    import hou
    from hutil.Qt import QtCore, QtGui, QtWidgets

    class _Browser(QtWidgets.QWidget):
        ICON = 192

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("MKE HDRI Browser")
            self.resize(1000, 680)
            self.roots = QtWidgets.QLineEdit(_roots_pref())
            self.roots.setToolTip("HDRI folders, separated by ;  (Poly Haven goes to <first folder>/PolyHaven)")
            add = QtWidgets.QToolButton()
            add.setText("+")
            add.setToolTip("Add a folder")
            add.clicked.connect(self._add_root)
            self.folder = QtWidgets.QComboBox()
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("Search name, folder or tag...")
            self.list = self.List()
            self.list.setViewMode(QtWidgets.QListView.IconMode)
            self.list.setIconSize(QtCore.QSize(self.ICON, self.ICON // 2))
            self.list.setGridSize(QtCore.QSize(self.ICON + 16, self.ICON // 2 + 40))
            self.list.setResizeMode(QtWidgets.QListView.Adjust)
            self.list.setMovement(QtWidgets.QListView.Static)  # disables drag: re-enabled below
            self.list.setDragEnabled(True)
            self.list.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
            self.list.setWordWrap(True)
            self.list.setUniformItemSizes(True)

            self.sync_btn = QtWidgets.QPushButton("Sync Poly Haven")
            self.sync_btn.setToolTip("Fetch the Poly Haven HDRI list and thumbnails (HDRIs download in 4k when used)")
            self.replace = QtWidgets.QCheckBox("Replace selected Dome Light")
            self.replace.setChecked(True)
            self.create_btn = QtWidgets.QPushButton("Create Dome Light")
            self.create_btn.setToolTip("Double-click a thumbnail does the same")
            self.status = QtWidgets.QLabel()
            self.status.setStyleSheet("color: #8a8a8a;")

            top = QtWidgets.QHBoxLayout()
            top.addWidget(QtWidgets.QLabel("Library"))
            top.addWidget(self.roots, 1)
            top.addWidget(add)
            top.addWidget(self.folder)
            top.addWidget(self.search)
            bottom = QtWidgets.QHBoxLayout()
            bottom.addWidget(self.status, 1)
            bottom.addWidget(self.sync_btn)
            bottom.addWidget(self.replace)
            bottom.addWidget(self.create_btn)
            layout = QtWidgets.QVBoxLayout(self)
            layout.addLayout(top)
            layout.addWidget(self.list, 1)
            layout.addLayout(bottom)

            self.roots.editingFinished.connect(self.refresh)
            self.folder.currentIndexChanged.connect(self._filter)
            self.search.textChanged.connect(self._filter)
            self.list.itemSelectionChanged.connect(self._selection)
            self.list.itemDoubleClicked.connect(lambda *_: self._create())
            self.create_btn.clicked.connect(self._create)
            self.sync_btn.clicked.connect(self._sync)
            self.refresh()

        def _add_root(self):
            path = QtWidgets.QFileDialog.getExistingDirectory(self, "HDRI folder", self._roots()[0] if self._roots() else "")
            if path:
                self.roots.setText(";".join(self._roots() + [path]))
                self.refresh()

        def _roots(self):
            return [r.strip() for r in self.roots.text().split(";") if r.strip()]

        def _ph_dir(self):
            return f"{self._roots()[0]}/{PH_DIR}" if self._roots() else None

        def refresh(self):
            import mke_project
            mke_project.set_pref("hdri_roots", self.roots.text().strip())
            self.list.clear()
            placeholder = QtGui.QPixmap(self.ICON, self.ICON // 2)
            placeholder.fill(QtGui.QColor("#333"))
            entries = scan([r for r in self._roots() if os.path.isdir(r)])
            if self._ph_dir() and os.path.isdir(self._ph_dir()):
                entries += polyhaven_entries(self._ph_dir())
            for e in entries:
                online = e["path"].startswith("polyhaven:")
                item = QtWidgets.QListWidgetItem(e["name"] + ("  \u2601" if online else ""))
                item.setData(QtCore.Qt.UserRole, e["path"])
                item.setData(QtCore.Qt.UserRole + 1, e["folder"])
                item.setData(QtCore.Qt.UserRole + 2, f"{e['folder']}/{e['name']} {e['tags']}".lower())
                item.setIcon(QtGui.QIcon(self._thumb(e["thumb"]) or placeholder))
                item.setToolTip("Poly Haven, downloads when used" if online else e["path"])
                self.list.addItem(item)
            current = self.folder.currentText()
            self.folder.blockSignals(True)
            self.folder.clear()
            folders = sorted({e["folder"] for e in entries if e["folder"]})
            self.folder.addItems(["All folders"] + ([PH_DIR] if any(f.startswith(PH_DIR + "/") for f in folders) else []) + folders)
            self.folder.setCurrentText(current)
            self.folder.blockSignals(False)
            self._filter()

        def _thumb(self, path):
            if not path:
                return None
            reader = QtGui.QImageReader(path)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(self.ICON, self.ICON // 2, QtCore.Qt.KeepAspectRatio))
            pixmap = QtGui.QPixmap.fromImage(reader.read())
            return pixmap if not pixmap.isNull() else None

        def _filter(self):
            folder, text = self.folder.currentText(), self.search.text().lower()
            shown = 0
            for i in range(self.list.count()):
                item = self.list.item(i)
                sub = item.data(QtCore.Qt.UserRole + 1)
                hide = (folder != "All folders" and sub != folder and not sub.startswith(folder + "/")) \
                    or not all(w in item.data(QtCore.Qt.UserRole + 2) for w in text.split())
                item.setHidden(hide)
                shown += not hide
            self.status.setText(f"{shown} HDRIs")
            self._selection()

        def _selection(self):
            item = self.list.currentItem()
            self.create_btn.setEnabled(bool(item and item.isSelected() and not item.isHidden()))

        def _sync(self):
            if not self._ph_dir():
                return
            try:
                count = _with_progress("Poly Haven: thumbnails", lambda p: polyhaven_sync(self._ph_dir(), p))
            except OSError as error:
                hou.ui.displayMessage(f"Poly Haven sync failed: {error}", severity=hou.severityType.Warning, title="MKE HDRI")
                return
            self.refresh()
            self.status.setText(f"Poly Haven: {count} HDRIs")

        def resolve(self, item):
            """'$JOB/IN/<file>' for the item: downloads the Poly Haven 4k first if needed, then copies it to $JOB/IN.
            None on error/cancel."""
            path = item.data(QtCore.Qt.UserRole)
            try:
                if path.startswith("polyhaven:"):
                    asset_id = path.split(":", 1)[1]
                    path = _with_progress(f"Poly Haven: {asset_id} 4k",
                                          lambda p: polyhaven_download(asset_id, self._ph_dir(), "4k", p))
                    item.setData(QtCore.Qt.UserRole, path)
                    item.setText(item.text().replace("  \u2601", ""))
                    item.setToolTip(path)
                local = to_job_in(path)
            except (OSError, hou.Error) as error:
                hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE HDRI")
                return None
            if local == path:
                self.status.setText("No $JOB set: HDRI used from the library, not copied to $JOB/IN")
            return local

        def _create(self):
            item = self.list.currentItem()
            path = item and self.resolve(item)
            if not path:
                return
            node = dome(path, self.replace.isChecked())
            self.status.setText(f"{node.path()}  <-  {os.path.basename(path)}")

    class _List(QtWidgets.QListWidget):
        """Drag a thumbnail: JSON for the network editor handler, plain path for file fields."""

        def mimeData(self, items):
            browser = self.parent()
            while browser is not None and not isinstance(browser, _Browser):
                browser = browser.parent()
            path = browser.resolve(items[0]) if items and browser else None
            if not path:
                return None
            mime = QtCore.QMimeData()
            mime.setData(mime_type, json.dumps({"type": "mke_hdri", "path": path}).encode("utf-8"))
            mime.setText(path)
            return mime

    _Browser.List = _List
    return _Browser


if __name__ == "__main__":  # self-check of scan() and polyhaven_entries(): python mke_hdri.py
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for rel in ("studio/AX_HDRI_001.exr", "studio/AX_HDRI_001.hdr", "Thumbnails/HDRI_001.jpg",
                    "outdoor/sky.hdr", "outdoor/sky.jpg", "outdoor/none.exr",
                    "PolyHaven/dawn_2k.exr", "PolyHaven/dawn_4k.exr", "PolyHaven/Thumbnails/dawn.png"):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            open(os.path.join(tmp, rel), "w").close()
        got = {e["name"]: e for e in scan([tmp])}
        assert set(got) == {"AX_HDRI_001", "sky", "none"}, got
        assert got["AX_HDRI_001"]["path"].endswith(".exr") and got["AX_HDRI_001"]["thumb"].endswith("HDRI_001.jpg")
        assert scan([tmp], ".hdr")[-1]["path"].endswith(".hdr")
        assert got["sky"]["thumb"].endswith("sky.jpg") and got["none"]["thumb"] is None
        assert got["sky"]["folder"] == "outdoor"
        ph = f"{tmp}/PolyHaven"
        with open(f"{ph}/polyhaven.json", "w") as f:
            json.dump({"dawn": {"name": "Dawn", "category": "Skies/Clear", "tags": ["sun"]}, "night": {}}, f)
        ph_got = {e["name"]: e for e in polyhaven_entries(ph)}
        assert ph_got["Dawn"]["path"].endswith("dawn_4k.exr") and ph_got["Dawn"]["folder"] == "PolyHaven/Skies"
        assert ph_got["Dawn"]["thumb"] and "sun" in ph_got["Dawn"]["tags"]
        assert ph_got["night"]["path"] == "polyhaven:night" and ph_got["night"]["thumb"] is None
    print("ok")
