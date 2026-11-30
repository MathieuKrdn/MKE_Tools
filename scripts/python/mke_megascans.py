"""Megascans (Quixel Bridge / Fab downloads) -> Solaris Component Builder for Karma.

scan(asset_dir)   reads a downloaded 3d / 3dplant folder (no Houdini needed).
build(asset_dir)  puts down a Component Builder network in a LOP subnet:
                  one Component Geometry per plant variation -> geo variants,
                  highest LOD as render, lowest LOD as proxy, one MaterialX Karma material per texture resolution -> mtl variants,
                  Component Output writing <asset>/usd/<name>.usd (write=True presses Save to Disk).
reference(asset_dir) loads an already written USD with a Reference LOP.
show_browser()    opens the library browser (MegascansBrowser, also a pane tab: MKE Megascans).
"""
import json
import os
import re

import hou

GEO_EXT = (".fbx", ".abc", ".obj", ".bgeo.sc", ".usd", ".usdc")  # preference order when a LOD exists twice
IMAGE_EXT = (".exr", ".jpg", ".jpeg", ".png", ".tif", ".tiff")
LOD_RE = re.compile(r"lod_?(\d+)", re.I)
VAR_RE = re.compile(r"var_?(\d+)", re.I)
RES_RE = re.compile(r"^(\d{1,2})k$", re.I)
# Megascans map name -> mke_material channel. AO, cavity, gloss, specular, bump and fuzz are left out on purpose.
MAPS = {"albedo": "base_color", "basecolor": "base_color", "roughness": "specular_roughness",
        "metalness": "metalness", "normal": "normal", "displacement": "displacement", "opacity": "opacity",
        "translucency": "subsurface_color"}
UNITS = 0.01          # Megascans meshes are in centimetres
DISP_SCALE = 0.02     # metres, fallback when the asset JSON gives no size
DISP_FACTOR = 0.01    # default displacement scale = object size (semanticTags.maxSize, metres) x this
DEFAULT_ROOTS = ("S:/Megascans", os.path.expanduser("~/Documents/Megascans Library/Downloaded"))


def _safe(name):
    name = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "asset"
    return "_" + name if name[0].isdigit() else name


def _tokens(path):
    stem = os.path.basename(path)
    for ext in GEO_EXT + IMAGE_EXT:
        if stem.lower().endswith(ext):
            stem = stem[:-len(ext)]
            break
    return [t for t in re.split(r"[^A-Za-z0-9]+", stem.lower()) if t]


def _files(asset_dir):
    for root, dirs, files in os.walk(asset_dir):
        dirs[:] = [d for d in dirs if d.lower() not in ("usd", "billboard", "thumbs")]
        for f in files:
            yield os.path.join(root, f).replace("\\", "/")


def scan(asset_dir):
    """{dir, id, name, type, geos {var: {lod: path}}, materials {res: {channel: path}}, preview, usd}."""
    asset_dir = os.path.normpath(asset_dir).replace("\\", "/")
    meta = {}
    for f in os.listdir(asset_dir):
        if f.lower().endswith(".json"):
            try:
                with open(os.path.join(asset_dir, f), encoding="utf-8") as fh:
                    meta = json.load(fh)
                break
            except (OSError, ValueError):
                pass
    geos, maps, preview = {}, {}, None
    for path in _files(asset_dir):
        lower = path.lower()
        tokens = _tokens(path)
        if lower.endswith(GEO_EXT):
            if "billboard" in tokens or "high" in tokens:
                continue
            lod = LOD_RE.search(os.path.basename(path))
            var = VAR_RE.search(os.path.relpath(path, asset_dir))
            var = f"Var{int(var.group(1))}" if var else "Var1"
            lod = int(lod.group(1)) if lod else 0
            slot = geos.setdefault(var, {})
            old = slot.get(lod)
            rank = lambda p: next(i for i, e in enumerate(GEO_EXT) if p.lower().endswith(e))
            if old is None or rank(path) < rank(old):
                slot[lod] = path
        elif lower.endswith(IMAGE_EXT):
            if "preview" in tokens or "thumb" in tokens:
                preview = preview or path
                continue
            channel = next((MAPS[t] for t in tokens if t in MAPS), None)
            if not channel:
                continue
            res = next((t.upper() for t in tokens if RES_RE.match(t)), "src")
            lods = [int(m.group(1)) for t in tokens for m in [LOD_RE.fullmatch(t)] if m]
            score = (lods[0] if lods else -1,                       # plain map, then LOD0, LOD1...
                     0 if channel != "displacement" or lower.endswith(".exr") else 1)  # EXR displacement first
            best = maps.setdefault(res, {}).get(channel)
            if best is None or score < best[0]:
                maps[res][channel] = (score, path)
    materials = {res: {c: p for c, (_, p) in chans.items()} for res, chans in maps.items()}
    kind = meta.get("type") or ("3dplant" if len(geos) > 1 or "3dplant" in asset_dir.lower() else "3d")
    asset_id = meta.get("id") or os.path.basename(asset_dir).rsplit("_", 1)[-1]
    name = _safe(meta.get("name") or os.path.basename(asset_dir))
    usd = f"{asset_dir}/usd/{name}.usd"
    if preview is None:
        preview = next((m.get("base_color") for m in materials.values() if m.get("base_color")), None)
    return {"dir": asset_dir, "id": asset_id, "name": name, "type": kind, "geos": geos,
            "materials": materials, "preview": preview, "usd": usd if os.path.isfile(usd) else None,
            "size": _float((meta.get("semanticTags") or {}).get("maxSize"))}


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def disp_factor():
    import mke_project
    return float(mke_project.get_pref("megascans_disp_factor") or DISP_FACTOR)


def disp_scale(info, factor=None):
    """Displacement scale in metres: object size x factor (pref megascans_disp_factor, default 1 %)."""
    factor = disp_factor() if factor is None else factor
    size = info["size"]
    if not size and info["geos"]:  # plants: no size in the JSON, measure the first hires mesh
        lods = sorted(info["geos"].items())[0][1]
        geo = hou.Geometry()
        geo.loadFromFile(lods[min(lods)])
        size = max(geo.boundingBox().sizevec()) * UNITS
    return round(size * factor, 6) if size else DISP_SCALE


def _res_key(res):
    return int(res[:-1]) if res[:-1].isdigit() else 0


def _load_branch(sop, path, label, y):
    """file -> units -> clean, in a componentgeometry's geo subnet. Returns the last node."""
    file_sop = sop.createNode("file", f"file_{label}")
    file_sop.parm("file").set(path)
    xform = file_sop.createOutputNode("xform", f"units_{label}")
    xform.parm("scale").set(UNITS)
    clean = xform.createOutputNode("attribdelete", f"clean_{label}")
    clean.parm("ptdel").set("fbx_*")
    clean.parm("vtxdel").set("fbx_*")
    clean.parm("primdel").set("fbx_* shop_materialpath")
    clean.parm("dtldel").set("fbx_*")
    for i, node in enumerate((file_sop, xform, clean)):
        node.setPosition(hou.Vector2(-3 if label == "proxy" else 0, y - i * 1.2))
    return clean


def _geometry(parent, name, render_path, proxy_path, pos):
    geo = parent.createNode("componentgeometry", name)
    geo.setPosition(pos)
    sop = geo.node("sopnet/geo")
    default = _load_branch(sop, render_path, "render", 3)
    proxy = _load_branch(sop, proxy_path, "proxy", 3)
    sop.node("default").setInput(0, default)
    sop.node("proxy").setInput(0, proxy)
    sop.node("simproxy").setInput(0, proxy)
    for out, x in (("default", 0), ("proxy", -3), ("simproxy", -6)):
        sop.node(out).setPosition(hou.Vector2(x, -1.5))
    return geo


def _material(lib, name, channels, scale=DISP_SCALE):
    import mke_material
    builder, _, _ = mke_material.build(None, name=name, library=lib, found=channels)
    disp = builder.node("mtlxdisplacement")
    image = builder.node("displacement")
    if image is not None and disp is not None:  # Megascans height is centred on 0.5
        centre = builder.createNode("mtlxsubtract", "disp_centre")
        centre.setInput(0, image)
        centre.parm("in2").set(0.5)
        centre.setPosition(image.position() + hou.Vector2(2.2, 0))
        disp.setNamedInput("displacement", centre, 0)
        # exposed as a Material input: editable per asset in a shot (Edit Material Properties), 0 = off
        knob = builder.createNode("parameter", "displacement_scale")
        knob.parm("parmname").set("displacement_scale")
        knob.parm("parmlabel").set("Displacement Scale")
        knob.parm("parmtype").set("float")
        knob.parm("floatdef").set(scale)
        knob.setPosition(disp.position() + hou.Vector2(-2.2, 1.5))
        disp.setNamedInput("scale", knob, 0)
    return builder


def build(asset_dir, parent=None, write=False, factor=None, catalog=True):
    """Component Builder network for one asset. Returns the subnet LOP.

    factor: displacement scale = object size x factor (None = pref, default 1 %)."""
    info = scan(asset_dir)
    scale = disp_scale(info, factor)
    if not info["geos"]:
        raise ValueError(f"No mesh found in {asset_dir}")
    if not info["materials"]:
        raise ValueError(f"No texture found in {asset_dir}")
    parent = parent or hou.node("/stage")
    net = parent.createNode("subnet", f"MS_{info['name']}")
    net.setUserData("mke_megascans", info["dir"])
    for child in net.children():  # LOP subnets come with a default input/output pair
        if child.type().name() != "output":
            child.destroy()
    output = net.node("output0") or net.createNode("output", "output0")

    # Geometry: one Component Geometry per variation, highest LOD = render, lowest LOD = proxy
    geos = []
    for v, (var, lods) in enumerate(sorted(info["geos"].items(), key=lambda kv: int(kv[0][3:]))):
        geos.append(_geometry(net, var.lower(), lods[min(lods)], lods[max(lods)], hou.Vector2(v * 3, 0)))
    width = max(len(geos) * 3, 6)
    if len(geos) > 1:
        top = net.createNode("componentgeometryvariants", "geo_variants")
        for i, geo in enumerate(geos):
            top.setInput(i, geo)
        top.setPosition(hou.Vector2(width / 2 - 1.5, -2))
    else:
        top = geos[0]

    # Materials: one MaterialX Karma material per resolution (highest first = default)
    lib = net.createNode("materiallibrary", "materials")
    lib.parm("matpathprefix").set("/ASSET/mtl/")
    lib.setPosition(hou.Vector2(width, -2))
    resolutions = sorted(info["materials"], key=_res_key, reverse=True)
    last = top
    for i, res in enumerate(resolutions):
        mat_name = f"{info['name']}_{res}"
        _material(lib, mat_name, info["materials"][res], scale)
        cmat = net.createNode("componentmaterial", f"mtl_{res}")
        cmat.setInput(0, last)
        cmat.setInput(1, lib)
        cmat.parm("variantname").set(res)
        cmat.parm("matspecpath1").set(f"/ASSET/mtl/{mat_name}")
        cmat.setPosition(hou.Vector2(width / 2 - 1.5, -4 - i * 1.5))
        last = cmat

    out = net.createNode("componentoutput", "component_output")
    out.setInput(0, last)
    out.parm("rootprim").set(f"/{info['name']}")
    out.parm("lopoutput").set(f"{info['dir']}/usd/{info['name']}.usd")
    out.parm("localize").set(0)  # textures stay in the library
    out.parm("setdefaultvariants").set(1)
    out.parm("variantdefaultgeo").set(geos[0].name())
    out.parm("variantdefaultmtl").set(resolutions[0])
    out.setPosition(hou.Vector2(width / 2 - 1.5, -6 - len(resolutions) * 1.5))
    output.setInput(0, out)
    output.setPosition(out.position() + hou.Vector2(0, -1.5))
    _place(net)
    if write:
        out.parm("execute").pressButton()
        if catalog:
            add_to_catalog(asset_dir)
    return net


def catalog_db():
    """Houdini only lists assetCatalog.db files found on HOUDINI_PATH (read at startup): use the user pref dir one."""
    return hou.text.expandString("$HOUDINI_USER_PREF_DIR/assetCatalog.db")


def add_to_catalog(asset_dir):
    """Add the written USD to the Layout Asset Catalog (once)."""
    from husd import assetutils
    info = scan(asset_dir)
    if not info["usd"]:
        raise ValueError(f"No USD written yet for {info['name']}")
    db = catalog_db()
    if os.path.isfile(db):
        source = hou.AssetGalleryDataSource(db)
        if any(source.filePath(i) == info["usd"] for i in source.itemIds()):
            return db
    assetutils.AssetGallery(db).addAsset(info["usd"], info["preview"] or "", info["name"])
    if hou.isUIAvailable():
        hou.ui.reloadSharedLayoutDataSource()
    return db


def reference(asset_dir, parent=None):
    """Reference LOP on the written USD (fast, no rebuild)."""
    info = scan(asset_dir)
    if not info["usd"]:
        raise ValueError(f"No USD written yet for {info['name']}")
    parent = parent or hou.node("/stage")
    ref = parent.createNode("reference", f"MS_{info['name']}")
    ref.parm("filepath1").set(info["usd"])
    ref.parm("primpath1").set(f"/{info['name']}")
    _place(ref)
    return ref


def _place(node):
    """Next to the display node of the network and merged/wired after it, so the scene keeps what it had."""
    shown = next((n for n in node.parent().children() if n != node and n.isDisplayFlagSet()), None)
    node.setSelected(True, clear_all_selected=True)
    if shown is None:
        node.setDisplayFlag(True)
        return
    if node.type().name() != "subnet":  # Reference LOP: inline after the display node
        node.setInput(0, shown)
        node.setPosition(shown.position() + hou.Vector2(0, -1.5))
        node.setDisplayFlag(True)
        return
    merge = node.parent().createNode("merge", f"{node.name()}_merge")
    merge.setInput(0, shown)
    merge.setInput(1, node)
    node.setPosition(shown.position() + hou.Vector2(2.5, 0))
    merge.setPosition(shown.position() + hou.Vector2(0, -1.5))
    merge.setDisplayFlag(True)


def build_from_folder(kwargs=None):
    """Tab menu > MKE > MKE Megascans from Folder: one asset folder -> component in the current LOP network."""
    from hutil.Qt import QtWidgets
    folder = QtWidgets.QFileDialog.getExistingDirectory(hou.qt.mainWindow(), "Megascans asset folder", default_root())
    if not folder:
        return None
    parent = _lop_parent((kwargs or {}).get("pane"))
    try:
        with hou.undos.group("MKE Megascans"):
            return build(folder, parent=parent)
    except ValueError as error:
        hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE Megascans")
        return None


def _lop_parent(editor=None):
    """The LOP network shown in the given (or first) network editor, else /stage."""
    editors = [editor] if editor is not None else [p for p in hou.ui.paneTabs()
                                                   if p.type() == hou.paneTabType.NetworkEditor] if hou.isUIAvailable() else []
    for pane in editors:
        if pane.pwd().childTypeCategory() == hou.lopNodeTypeCategory():
            return pane.pwd()
    return hou.node("/stage")


# ---------------------------------------------------------------- library browser


def default_root():
    import mke_project
    root = mke_project.get_pref("megascans_root")
    return root or next((r for r in DEFAULT_ROOTS if os.path.isdir(r)), DEFAULT_ROOTS[0])


def list_assets(root, kinds=("3d", "3dplant")):
    """[(type, asset_dir)] under <root>/<type>/<asset>, or <root>/<asset> when root has no type folders."""
    if not os.path.isdir(root):
        return []
    typed = [k for k in kinds if os.path.isdir(os.path.join(root, k))]
    found = []
    for kind in typed or [None]:
        base = os.path.join(root, kind) if kind else root
        for d in sorted(os.listdir(base)):
            path = os.path.join(base, d).replace("\\", "/")
            if os.path.isdir(path):
                found.append((kind or ("3dplant" if "plant" in d.lower() else "3d"), path))
    return found


_browser = None


def show_browser():
    global _browser
    from hutil.Qt import QtCore
    if _browser is None:
        _browser = MegascansBrowser(hou.qt.mainWindow())
        _browser.setWindowFlags(_browser.windowFlags() | QtCore.Qt.Window)
    _browser.show()
    _browser.raise_()
    return _browser


def _browser_class():
    from hutil.Qt import QtCore, QtGui, QtWidgets

    class _Browser(QtWidgets.QWidget):
        ICON = 128

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("MKE Megascans")
            self.resize(900, 640)
            self.root = QtWidgets.QLineEdit(default_root())
            browse = QtWidgets.QToolButton()
            browse.setText("...")
            browse.clicked.connect(self._browse)
            self.kind = QtWidgets.QComboBox()
            self.kind.addItems(["All", "3d", "3dplant"])
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("Search...")
            self.list = QtWidgets.QListWidget()
            self.list.setViewMode(QtWidgets.QListView.IconMode)
            self.list.setIconSize(QtCore.QSize(self.ICON, self.ICON))
            self.list.setGridSize(QtCore.QSize(self.ICON + 24, self.ICON + 40))
            self.list.setResizeMode(QtWidgets.QListView.Adjust)
            self.list.setMovement(QtWidgets.QListView.Static)
            self.list.setWordWrap(True)
            self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
            self.write = QtWidgets.QCheckBox("Write USD to library")
            self.write.setChecked(True)
            self.write.setToolTip("Save each component to <asset>/usd/<name>.usd after building it")
            self.import_btn = QtWidgets.QPushButton("Build Component")
            self.import_btn.setToolTip("Component Builder network: one geo variant per variation (LOD0 render, lowest LOD proxy), MaterialX Karma")
            self.ref_btn = QtWidgets.QPushButton("Reference USD")
            self.ref_btn.setToolTip("Reference the USD already written for this asset")
            self.status = QtWidgets.QLabel()
            self.status.setStyleSheet("color: #8a8a8a;")

            top = QtWidgets.QHBoxLayout()
            top.addWidget(QtWidgets.QLabel("Library"))
            top.addWidget(self.root, 1)
            top.addWidget(browse)
            top.addWidget(self.kind)
            top.addWidget(self.search)
            bottom = QtWidgets.QHBoxLayout()
            bottom.addWidget(self.status, 1)
            bottom.addWidget(self.write)
            bottom.addWidget(self.ref_btn)
            bottom.addWidget(self.import_btn)
            layout = QtWidgets.QVBoxLayout(self)
            layout.addLayout(top)
            layout.addWidget(self.list, 1)
            layout.addLayout(bottom)

            self.root.editingFinished.connect(self.refresh)
            self.kind.currentIndexChanged.connect(self._filter)
            self.search.textChanged.connect(self._filter)
            self.list.itemSelectionChanged.connect(self._selection)
            self.list.itemDoubleClicked.connect(lambda *_: self._build())
            self.import_btn.clicked.connect(self._build)
            self.ref_btn.clicked.connect(self._reference)
            self.refresh()

        def _browse(self):
            path = QtWidgets.QFileDialog.getExistingDirectory(self, "Megascans library", self.root.text())
            if path:
                self.root.setText(path)
                self.refresh()

        def refresh(self):
            import mke_project
            root = self.root.text().strip()
            mke_project.set_pref("megascans_root", root)
            self.list.clear()
            placeholder = QtGui.QPixmap(self.ICON, self.ICON)
            placeholder.fill(QtGui.QColor("#333"))
            for kind, path in list_assets(root):
                item = QtWidgets.QListWidgetItem(os.path.basename(path))
                item.setData(QtCore.Qt.UserRole, path)
                item.setData(QtCore.Qt.UserRole + 1, kind)
                item.setIcon(QtGui.QIcon(self._thumb(path) or placeholder))
                item.setToolTip(f"{kind}  {path}")
                self.list.addItem(item)
            self._filter()

        def _thumb(self, path):
            try:
                preview = scan(path)["preview"]
            except OSError:
                return None
            if not preview:
                return None
            image = QtGui.QImageReader(preview)
            size = image.size()
            if size.isValid():
                image.setScaledSize(size.scaled(self.ICON, self.ICON, QtCore.Qt.KeepAspectRatio))
            pixmap = QtGui.QPixmap.fromImage(image.read())
            return pixmap if not pixmap.isNull() else None

        def _filter(self):
            kind, text = self.kind.currentText(), self.search.text().lower()
            shown = 0
            for i in range(self.list.count()):
                item = self.list.item(i)
                hide = (kind != "All" and item.data(QtCore.Qt.UserRole + 1) != kind) or text not in item.text().lower()
                item.setHidden(hide)
                shown += not hide
            self.status.setText(f"{shown} assets")
            self._selection()

        def _paths(self):
            return [i.data(QtCore.Qt.UserRole) for i in self.list.selectedItems() if not i.isHidden()]

        def _selection(self):
            paths = self._paths()
            self.import_btn.setEnabled(bool(paths))
            self.ref_btn.setEnabled(any(scan(p)["usd"] for p in paths))

        def _run(self, action):
            done, errors = [], []
            with hou.undos.group("MKE Megascans"):
                for path in self._paths():
                    try:
                        done.append(action(path).name())
                    except (ValueError, OSError, hou.Error) as error:
                        errors.append(f"{os.path.basename(path)}: {error}")
            self.status.setText(f"Created: {', '.join(done)}" if done else "Nothing created")
            if errors:
                hou.ui.displayMessage("\n".join(errors), severity=hou.severityType.Warning, title="MKE Megascans")
            self._selection()

        def _build(self):
            self._run(lambda p: build(p, parent=_lop_parent(), write=self.write.isChecked()))

        def _reference(self):
            self._run(lambda p: reference(p, parent=_lop_parent()))

    return _Browser


def MegascansBrowser(parent=None):
    return _browser_class()(parent)


if __name__ == "__main__":  # self-check of the pure parts: python mke_megascans.py
    assert _safe("3d rock-pack") == "_3d_rock_pack"
    print("ok")
