"""Material library browser -> Karma materials in a Material Library LOP.

Sources, all under the library root (pref matlib_root, default S:/MATERIALS):
  PolyHaven/  polyhaven.json + Thumbnails/<id>.png (Sync), maps in <id>/ downloaded on use (4k max)
  AMD/        amd.json + Thumbnails/<id>.png (Sync), MaterialX package unzipped in <id>/ on use (4k max)
  MKE/Textures/<name>/        your texture folders (maps recognised by mke_material.classify)
  MKE/Templates/<name>.cpio   your Karma Material Builder templates (+ <name>.png thumbnail, Karma render)
Megascans surfaces come from the Megascans root (mke_megascans.default_root(), <root>[/Downloaded]/surface).

A template is filled with a texture set by node name: a node called base_color, roughness, metalness, normal,
displacement, opacity, emission or translucency (optionally with a suffix: base_color_tri, roughness1) gets the
map in its file / filename / filex / filey / filez parameters. A template used alone is loaded as it was saved.
AMD materials are full MaterialX graphs (packed ORM, remaps): they are referenced as they are, not templated.

On use: maps copied (or converted to .rat) into $JOB/IN/<material>/ with a mke_matlib.json marker (This project view),
real-world size (Poly Haven, Megascans) sets the triplanar tiling and the displacement scale, optional Assign Material
on the prims selected in the Scene Viewer. Favourites / recent live in the MKE prefs (matlib_favorites, matlib_recent).

entries(root)               lists everything (no Houdini needed).
create(key, template, ...)  downloads if needed, copies the maps to $JOB/IN/<material>/ and builds the material.
save_template(builder)      saves a Karma Material Builder as a template and renders its thumbnail.
show_browser()              MK Utils > Material Library...
"""
import json
import os
import re
import zipfile

import mke_hdri

DEFAULT_ROOT = "S:/MATERIALS"
RES = ("1k", "2k", "4k")  # 4k max on purpose
PH_THUMB = "https://cdn.polyhaven.com/asset_img/thumbs/{}.png?width=256&height=256&format=png"  # without format the CDN may answer WebP
# Poly Haven map -> preferred formats. AO, arm, rough_ao, nor_dx, bump and spec are left out on purpose.
PH_MAPS = {"Diffuse": ("jpg", "png"), "Rough": ("jpg", "png"), "Metal": ("jpg", "png"),
           "nor_gl": ("png", "jpg"), "Displacement": ("png", "exr", "jpg"), "Opacity": ("png", "jpg")}
AMD_API = "https://api.matlib.gpuopen.com/api"
TEMPLATE_NAMES = {
    "base_color": ("base_color", "basecolor", "albedo", "diffuse"),
    "specular_roughness": ("specular_roughness", "roughness"),
    "metalness": ("metalness", "metallic"),
    "normal": ("normal",),
    "displacement": ("displacement", "height"),
    "opacity": ("opacity", "alpha"),
    "emission_color": ("emission_color", "emission"),
    "subsurface_color": ("subsurface_color", "translucency"),
}
FILE_PARMS = ("file", "filename", "filex", "filey", "filez")
SOURCES = ("Templates", "Poly Haven", "AMD", "Megascans", "My textures")
VIEWS = ("Favorites", "Recent", "This project")  # browser filters across sources


def _safe(name):
    name = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "material"
    return "_" + name if name[0].isdigit() else name


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _thumb(path):
    return path if os.path.isfile(path) else None


def channel_of_node(name):
    """Template node name -> channel, or None. base_color, base_color_tri, roughness1 ... match; other names don't."""
    lower = name.lower()
    for channel, names in TEMPLATE_NAMES.items():
        if any(lower == n or lower.startswith(n + "_") or re.fullmatch(re.escape(n) + r"\d+", lower) for n in names):
            return channel
    return None


# ---------------------------------------------------------------- listing


def entries(root, megascans_root=None):
    """[{key, name, source, category, tags, thumb}] for every source. key says how create() resolves it:
    tpl:<file>, ph:<id>, amd:<id>, dir:<texture folder>, ms:<megascans asset folder>."""
    result = []
    tpl_dir = f"{root}/MKE/Templates"
    if os.path.isdir(tpl_dir):
        for f in sorted(os.listdir(tpl_dir)):
            if f.endswith(".cpio"):
                stem = f[:-5]
                result.append({"key": f"tpl:{tpl_dir}/{f}", "name": stem, "source": "Templates", "category": "",
                               "tags": "", "thumb": _thumb(f"{tpl_dir}/{stem}.png")})
    ph_dir = f"{root}/PolyHaven"
    for asset_id, a in _json(f"{ph_dir}/polyhaven.json").items():
        cats = a.get("categories") or ["other"]
        result.append({"key": f"ph:{asset_id}", "name": a.get("name") or asset_id, "source": "Poly Haven",
                       "category": cats[0].title(), "tags": " ".join(a.get("tags", []) + cats),
                       "thumb": _thumb(f"{ph_dir}/Thumbnails/{asset_id}.png"),
                       "local": os.path.isdir(f"{ph_dir}/{asset_id}"),
                       "size": ((a.get("dimensions") or [0])[0] / 1000.0) or None})
    amd_dir = f"{root}/AMD"
    for mat_id, a in _json(f"{amd_dir}/amd.json").items():
        result.append({"key": f"amd:{mat_id}", "name": a["title"], "source": "AMD", "category": a.get("category", ""),
                       "tags": " ".join(a.get("tags", [])), "thumb": _thumb(f"{amd_dir}/Thumbnails/{mat_id}.png"),
                       "local": os.path.isdir(f"{amd_dir}/{mat_id}")})
    own = f"{root}/MKE/Textures"
    if os.path.isdir(own):
        import mke_material
        for d in sorted(os.listdir(own)):
            folder = f"{own}/{d}"
            if os.path.isdir(folder):
                found = mke_material.classify(folder)[0]
                preview = next((f"{folder}/{f}" for f in os.listdir(folder)
                                if re.search(r"preview|thumb", f, re.I) and f.lower().endswith((".jpg", ".png"))), None)
                result.append({"key": f"dir:{folder}", "name": d, "source": "My textures", "category": "",
                               "tags": " ".join(found), "thumb": preview or found.get("base_color")})
    for folder in _megascans_surfaces(megascans_root):
        result.append({"key": f"ms:{folder}", "name": os.path.basename(folder), "source": "Megascans",
                       "category": "Surface", "tags": "", "thumb": None})
    return result


def _megascans_surfaces(ms_root):
    if not ms_root:
        return []
    for base in (ms_root, f"{ms_root}/Downloaded"):
        surf = f"{base}/surface"
        if os.path.isdir(surf):
            return [f"{surf}/{d}" for d in sorted(os.listdir(surf)) if os.path.isdir(f"{surf}/{d}")]
    return []


def megascans_channels(asset_dir):
    """(name, {channel: path}, preview) of a Megascans surface, highest resolution up to 4K."""
    import mke_megascans as ms
    info = ms.scan(asset_dir)
    ok = [r for r in info["materials"] if ms._res_key(r) <= 4] or list(info["materials"])
    if not ok:
        return info["name"], {}, info["preview"]
    best = max(ok, key=ms._res_key)
    return info["name"], dict(info["materials"][best]), info["preview"]


# ---------------------------------------------------------------- online sources


def sync(root, progress=None):
    """Poly Haven + AMD catalogs and thumbnails. Returns {source: count}."""
    counts = {"Poly Haven": mke_hdri.polyhaven_sync(f"{root}/PolyHaven", progress, kind="textures", thumb=PH_THUMB)}
    counts["AMD"] = amd_sync(f"{root}/AMD", progress)
    return counts


def _pages(url):
    while url:
        with mke_hdri._get(url) as r:
            page = json.load(r)
        yield from page["results"]
        url = page.get("next")


def amd_sync(amd_dir, progress=None):
    """AMD MaterialX Library catalog -> <amd_dir>/amd.json (titles, category, tags, packages), thumbnails."""
    cats = {c["id"]: c["title"] for c in _pages(f"{AMD_API}/categories/?limit=100")}
    tags = {t["id"]: t["title"] for t in _pages(f"{AMD_API}/tags/?limit=500")}
    catalog = {}
    for m in _pages(f"{AMD_API}/materials/?limit=100"):
        if m.get("status") != "Published":
            continue
        renders = m.get("renders_order") or m.get("renders") or []
        catalog[m["id"]] = {"title": m["title"], "category": cats.get(m.get("category"), ""),
                            "tags": [tags[t] for t in m.get("tags", []) if t in tags], "packages": m.get("packages", []),
                            "render": renders[0] if renders else None, "mtlx": m.get("mtlx_filename")}
    os.makedirs(f"{amd_dir}/Thumbnails", exist_ok=True)
    with open(f"{amd_dir}/amd.json", "w", encoding="utf-8") as f:
        json.dump(catalog, f)
    mke_hdri.fetch_all({f"{amd_dir}/Thumbnails/{i}.png": f"{AMD_API}/renders/{m['render']}/download_thumbnail/"
                        for i, m in catalog.items() if m["render"]}, progress)
    return len(catalog)


def _download(url, path, progress=None, md5=None, size=None):
    """url -> path through a .part file. md5 checked when given. progress(done, total) -> False cancels."""
    import hashlib
    digest, done = hashlib.md5(), 0
    with mke_hdri._get(url) as r, open(path + ".part", "wb") as f:
        total = size or int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(1 << 20):
            f.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if progress and progress(done, total) is False:
                f.close()
                os.remove(path + ".part")
                raise OSError("Download cancelled")
    if md5 and digest.hexdigest() != md5:
        os.remove(path + ".part")
        raise OSError(f"Corrupt download: {os.path.basename(path)}")
    os.replace(path + ".part", path)
    return path


def polyhaven_download(asset_id, ph_dir, res="4k", progress=None):
    """Maps of a Poly Haven texture -> <ph_dir>/<id>/ (highest resolution up to `res`). Returns the folder."""
    with mke_hdri._get(f"{mke_hdri.PH_API}/files/{asset_id}") as r:
        files = json.load(r)
    folder = f"{ph_dir}/{asset_id}"
    os.makedirs(folder, exist_ok=True)
    todo = []
    for key, formats in PH_MAPS.items():
        sizes = files.get(key) or {}
        best = next((x for x in reversed(RES[:RES.index(res) + 1]) if x in sizes), None)
        fmt = best and next((f for f in formats if f in sizes[best]), None)
        if fmt:
            todo.append(sizes[best][fmt])
    total, base = sum(i["size"] for i in todo), 0
    for info in todo:
        path = f"{folder}/{os.path.basename(info['url'])}"
        if not os.path.isfile(path):
            step = (lambda d, t, b=base: progress(b + d, total)) if progress else None
            _download(info["url"], path, step, info["md5"], info["size"])
        base += info["size"]
    return folder


def _package_choice(labels, res):
    """Package id for the highest resolution up to `res`, 8-bit preferred (smaller). labels: {id: '2k 8b'}."""
    allowed = RES[:RES.index(res) + 1]

    def rank(item):
        parts = item[1].lower().split()
        return (allowed.index(parts[0]) if parts and parts[0] in allowed else -1, "8b" in parts)

    best = max(labels.items(), key=rank, default=None)
    return best[0] if best and rank(best)[0] >= 0 else None


def _safe_extract(zip_path, dest):
    """Unzip, refusing members that would land outside dest (downloaded archives are untrusted)."""
    dest_abs = os.path.abspath(dest)
    with zipfile.ZipFile(zip_path) as z:
        for member in z.namelist():
            target = os.path.abspath(os.path.join(dest, member))
            if os.path.commonpath([dest_abs, target]) != dest_abs:
                raise OSError(f"Unsafe path in archive: {member}")
        z.extractall(dest)


def amd_download(mat_id, amd_dir, res="4k", progress=None):
    """AMD package (.mtlx + textures) -> <amd_dir>/<id>/. Returns the .mtlx path."""
    folder = f"{amd_dir}/{mat_id}"
    mtlx = next((f"{folder}/{f}" for f in os.listdir(folder) if f.endswith(".mtlx")), None) if os.path.isdir(folder) else None
    if mtlx:
        return mtlx
    info = _json(f"{amd_dir}/amd.json").get(mat_id) or {}
    labels = {}
    for pid in info.get("packages", []):
        with mke_hdri._get(f"{AMD_API}/packages/{pid}/") as r:
            labels[pid] = json.load(r).get("label", "")
    pid = _package_choice(labels, res)
    if pid is None:
        raise OSError(f"No AMD package up to {res} for {info.get('title', mat_id)}")
    os.makedirs(amd_dir, exist_ok=True)
    zip_path = _download(f"{AMD_API}/packages/{pid}/download/", f"{amd_dir}/{mat_id}.zip", progress)
    try:
        _safe_extract(zip_path, folder + ".tmp")
        os.replace(folder + ".tmp", folder)
    finally:
        os.remove(zip_path)
    for base, _, files in os.walk(folder):
        for f in files:
            if f.endswith(".mtlx"):
                return f"{base}/{f}".replace("\\", "/")
    raise OSError(f"No .mtlx in the AMD package of {info.get('title', mat_id)}")


# ---------------------------------------------------------------- building


def _job_ok():
    import hou
    job = hou.getenv("JOB")
    return bool(job and os.path.isdir(job))


def _to_rat(src, dest):
    """iconvert src -> dest (.rat, mipmapped: faster loads and less memory in Karma). Skipped when dest is up to date."""
    import subprocess
    import hou
    if os.path.isfile(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    result = subprocess.run([hou.text.expandString("$HFS/bin/iconvert"), src, dest + ".part.rat"],
                            capture_output=True, text=True, creationflags=flags)
    if result.returncode != 0 or not os.path.isfile(dest + ".part.rat"):
        raise OSError(f"iconvert failed on {os.path.basename(src)}: {result.stderr.strip()[:200]}")
    os.replace(dest + ".part.rat", dest)


def _job_in(paths, name, rat=False, progress=None):
    """{channel: path} -> same with every file (UDIM tiles too) in $JOB/IN/<name>/, copied or converted to .rat."""
    import glob
    from concurrent.futures import ThreadPoolExecutor
    if not _job_ok():
        return dict(paths)
    import hou
    dest_dir = f"{hou.getenv('JOB')}/IN/{name}"
    result, jobs = {}, []
    for channel, path in paths.items():
        base = os.path.basename(path)
        if rat and not base.lower().endswith(".rat"):
            base = os.path.splitext(base)[0] + ".rat"
        result[channel] = f"$JOB/IN/{name}/{base}"
        for tile in glob.glob(path.replace("<UDIM>", "1[0-9][0-9][0-9]")) if "<UDIM>" in path else [path]:
            jobs.append(tile)
    convert = (lambda t: _to_rat(t, f"{dest_dir}/{os.path.splitext(os.path.basename(t))[0]}.rat")) if rat \
        else (lambda t: mke_hdri.to_job_in(t, name))
    with ThreadPoolExecutor(4) as pool:
        for done, _ in enumerate(pool.map(convert, jobs), 1):
            if progress:
                progress(done, len(jobs))
    return result


# ---------------------------------------------------------------- favourites, recent, this project


def _pref_list(name):
    import mke_project
    return list(mke_project.get_pref(name) or [])


def favorites():
    return _pref_list("matlib_favorites")


def toggle_favorite(key):
    import mke_project
    favs = favorites()
    favs.remove(key) if key in favs else favs.append(key)
    mke_project.set_pref("matlib_favorites", favs)
    return key in favs


def recent():
    return _pref_list("matlib_recent")


def add_recent(key, keep=40):
    import mke_project
    mke_project.set_pref("matlib_recent", ([key] + [k for k in recent() if k != key])[:keep])


def project_keys():
    """Library keys of the materials already in $JOB/IN (each prepare() leaves $JOB/IN/<name>/mke_matlib.json)."""
    if not _job_ok():
        return set()
    import hou
    base = f"{hou.getenv('JOB')}/IN"
    keys = set()
    for d in os.listdir(base) if os.path.isdir(base) else []:
        key = _json(f"{base}/{d}/mke_matlib.json").get("key")
        if key:
            keys.add(key)
    return keys


def apply_template(tpl_path, found, library, name):
    """Loads a template into the Material Library LOP, renamed `name`, its texture nodes filled from found.
    With a texture set, texture nodes of channels the set lacks are deleted when their file is empty, so the surface
    keeps its default (an empty opacity map would make it invisible). Returns (builder, [channels that found no node])."""
    before = set(library.children())
    library.loadItemsFromFile(tpl_path)
    builder = next(n for n in library.children() if n not in before)
    try:
        builder.setName(name, unique_name=True)
    except Exception:  # hou.OperationFailed on an invalid name: keep the template's
        pass
    used = set()
    for node in builder.allSubChildren():
        channel = channel_of_node(node.name())
        parms = [node.parm(p) for p in FILE_PARMS if node.parm(p) is not None]
        if not channel or not parms:
            continue
        if channel in found:
            for parm in parms:
                parm.set(found[channel])
            used.add(channel)
        elif found and not any(p.unexpandedString() for p in parms):
            node.destroy()
    return builder, sorted(set(found) - used)


def reference_mtlx(mtlx, name, parent=None, place=True):
    """Reference LOP bringing the MaterialX file's material to /materials/<name>.
    place=True wires it after the display node (mke_megascans._place)."""
    import xml.etree.ElementTree as ET
    import hou
    import mke_megascans
    root = ET.parse(hou.text.expandString(mtlx)).getroot()
    material = next((e.get("name") for e in root.iter("surfacematerial")), None)
    parent = parent or mke_megascans._lop_parent()
    ref = parent.createNode("reference", f"mtlx_{name}")
    ref.parm("filepath1").set(mtlx)
    ref.parm("primpath1").set(f"/materials/{name}")
    if material:
        ref.parm("filerefprim1").set("")  # "Reference Primitive": use the path below
        ref.parm("filerefprimpath1").set(f"/MaterialX/Materials/{material}")
    if place:
        mke_megascans._place(ref)
    return ref


def resolve(key, root, progress=None):
    """(name, kind, data, size): kind 'template' (data = .cpio), 'mtlx' (data = .mtlx) or 'maps' ({channel: path}).
    size: real width of the texture in metres when the source says it (Poly Haven, Megascans), else None."""
    import mke_material
    kind, value = key.split(":", 1)
    if kind == "tpl":
        return os.path.splitext(os.path.basename(value))[0], "template", value, None
    if kind == "amd":
        info = _json(f"{root}/AMD/amd.json").get(value, {})
        return _safe(info.get("title", value)), "mtlx", amd_download(value, f"{root}/AMD", "4k", progress), None
    if kind == "ph":
        folder = polyhaven_download(value, f"{root}/PolyHaven", "4k", progress)
        dims = _json(f"{root}/PolyHaven/polyhaven.json").get(value, {}).get("dimensions") or [0]
        return _safe(value), "maps", mke_material.classify(folder)[0], (dims[0] / 1000.0) or None
    if kind == "ms":
        import mke_megascans
        name, found, _ = megascans_channels(value)
        return _safe(name), "maps", found, mke_megascans.scan(value)["size"] or None
    return _safe(os.path.basename(value)), "maps", mke_material.classify(value)[0], None


def prepare(key, root, progress=None, rat=False):
    """Downloads if needed and puts the files in $JOB/IN/<name>/ (maps converted to .rat when rat=True), with a
    mke_matlib.json marker for the This project view. Returns {key, name, kind, data, size} with the local paths
    (JSON-safe: it is also the drag-and-drop payload)."""
    name, kind, data, size = resolve(key, root, progress)
    if kind == "mtlx":
        folder = os.path.dirname(data)
        for base, _, files in os.walk(folder):
            rel = os.path.relpath(base, folder).replace("\\", "/")
            for f in files:
                mke_hdri.to_job_in(f"{base}/{f}", name if rel == "." else f"{name}/{rel}")
        data = f"$JOB/IN/{name}/{os.path.basename(data)}" if _job_ok() else data
    elif kind == "maps":
        if not data:
            raise ValueError(f"No texture recognised for {name}")
        data = _job_in(data, name, rat, progress)
    if kind != "template" and _job_ok():
        import hou
        with open(f"{hou.getenv('JOB')}/IN/{name}/mke_matlib.json", "w", encoding="utf-8") as f:
            json.dump({"key": key, "name": name, "size": size}, f)
    return {"key": key, "name": name, "kind": kind, "data": data, "size": size}


def apply_scale(builder, size):
    """Real-world size (metres) -> triplanar tiling (repeats per metre, node 'tiling' next to 'position_tiled') and
    displacement scale (size x Megascans factor, pref megascans_disp_factor, 1 % by default)."""
    if not size:
        return
    import mke_megascans
    tiling = builder.node("tiling")
    if tiling is not None and builder.node("position_tiled") is not None:
        tiling.parm("value").set(round(1.0 / size, 4))
    disp = builder.node("mtlxdisplacement")
    if disp is not None and disp.input(0) is not None:
        disp.parm("scale").set(round(size * mke_megascans.disp_factor(), 5))


def selected_prims():
    """Prim paths selected in the first Scene Viewer (the Scene Graph Tree shares that selection)."""
    import hou
    if not hou.isUIAvailable():
        return []
    for tab in hou.ui.paneTabs():
        if tab.type() == hou.paneTabType.SceneViewer:
            return [p for p in tab.currentSceneGraphSelection() if p]
    return []


def _assign_after(node, matpath, prims, name):
    """Assign Material LOP inserted after node (its outputs move to it): prims <- matpath."""
    import hou
    assign = node.parent().createNode("assignmaterial", f"assign_{name}")
    assign.parm("primpattern1").set(" ".join(prims))
    assign.parm("matspecpath1").set(matpath)
    for conn in node.outputConnections():
        conn.outputNode().setInput(conn.inputIndex(), assign)
    assign.setInput(0, node)
    assign.setPosition(node.position() + hou.Vector2(0, -1.2))
    if node.isDisplayFlagSet():
        assign.setDisplayFlag(True)
    return assign


def build(item, template=None, library=None, parent=None, position=None, assign=None):
    """Material for a prepare() result. template: .cpio path, None = mke_material default setup.
    library: Material Library LOP to build in (default mke_material.material_library()).
    parent: LOP network for a drop: a new Material Library there (a Reference for MaterialX), at position.
    assign: prim paths: the material goes in a Material Library wired into the scene and an Assign Material follows.
    Returns (node, message)."""
    import hou
    import mke_material
    import mke_megascans
    name, kind, data = item["name"], item["kind"], item["data"]
    with hou.undos.group("MKE Material Library"):
        if kind == "mtlx":
            ref = reference_mtlx(data, name, parent, place=position is None or bool(assign))
            if position is not None:
                ref.setPosition(position - ref.size() * 0.5)
            message = f"AMD MaterialX {name} referenced (templates do not apply to AMD graphs)"
            if assign:
                _assign_after(ref, f"/materials/{name}", assign, name)
                message += f", assigned to {len(assign)} prim(s)"
            return ref, message
        new_lib = None
        if library is None and (parent is not None or assign):
            library = new_lib = (parent or mke_megascans._lop_parent()).createNode("materiallibrary", f"mat_{name}")
            if assign:
                mke_megascans._place(new_lib)  # wired after the display node, or assigning would do nothing
            if position is not None:
                new_lib.setPosition(position - new_lib.size() * 0.5)
        library = library or mke_material.material_library()
        if kind == "template":
            builder, _ = apply_template(data, {}, library, name)
            message = f"Template {name} -> {builder.path()}"
        elif template:
            builder, missing = apply_template(template, data, library, name)
            note = f"  (no node for: {', '.join(missing)})" if missing else ""
            message = f"{builder.path()}  <-  {', '.join(data)}{note}"
        else:
            builder = mke_material.build(None, name, library, data, layout=False)[0]
            message = f"{builder.path()}  <-  {', '.join(data)}"
        if position is not None and new_lib is None:  # dropped inside a Material Library: at the mouse
            builder.setPosition(position - builder.size() * 0.5)
        elif new_lib is None:  # button / double-click: next to the library's last material
            others = [n for n in library.children() if n != builder]
            if others:
                lowest = min(others, key=lambda n: n.position()[1])
                builder.setPosition(lowest.position() + hou.Vector2(0, -1.5))
        if kind != "template":
            apply_scale(builder, item.get("size"))
            if item.get("size"):
                message += f"  [{item['size']:g} m]"
        if assign:
            prefix = library.parm("matpathprefix").eval() if library.parm("matpathprefix") else "/materials/"
            _assign_after(library, prefix.rstrip("/") + "/" + builder.name(), assign, name)
            message += f", assigned to {len(assign)} prim(s)"
        return new_lib or builder, message


def create(key, root, template=None, progress=None, rat=False, assign=None):
    """prepare() + build() into the default Material Library. Returns (node, message)."""
    return build(prepare(key, root, progress, rat), template, assign=assign)


# ---------------------------------------------------------------- drag and drop
# Thumbnails drag as JSON {"type": "mke_matlib", "item": prepare() result, "template": .cpio or null}: the download
# and the $JOB/IN copy happen at drag start. The module is the network editor drop handler (nodegraphdrop, H22):
# in a LOP network = a Material Library (a Reference for AMD) at the drop point, inside a Material Library = the material.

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
    return payload if isinstance(payload, dict) and payload.get("type") == "mke_matlib" else None


def accepts(source):
    return _payload(source) is not None


def choices(pane, source):
    return ["material"], ["Create material"], ["Material from the MKE Material Library"]


def accept(pane, source, position, token):
    import hou
    payload = _payload(source)
    parent = pane.pwd()
    if payload is None:
        return False
    where = {"library": parent} if parent.type().name() == "materiallibrary" else \
        {"parent": parent} if parent.childTypeCategory() == hou.lopNodeTypeCategory() else None
    if where is None:
        return False
    try:
        prims = selected_prims() if payload.get("assign") else None
        node, _ = build(payload["item"], payload.get("template"), position=pane.cursorPosition(), assign=prims, **where)
    except (OSError, ValueError, hou.Error) as error:
        hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE Materials")
        return False
    node.setSelected(True, clear_all_selected=True)
    return True


def register_drop():
    import sys
    import nodegraphdrop
    nodegraphdrop.registerHandler(sys.modules[__name__])


# ---------------------------------------------------------------- templates


def save_template(builder, root, name=None, thumbnail=True):
    """Saves a Karma Material Builder (subnet) as <root>/MKE/Templates/<name>.cpio, then renders <name>.png."""
    import hou
    import mke_project
    if not mke_project.check_licence():
        raise RuntimeError("Not saved: Houdini is not running with an Indie licence.")
    name = _safe(name or builder.name())
    tpl_dir = f"{root}/MKE/Templates"
    os.makedirs(tpl_dir, exist_ok=True)
    path = f"{tpl_dir}/{name}.cpio"
    builder.parent().saveItemsToFile([builder], path)
    if thumbnail:
        render_thumbnail(path, f"{tpl_dir}/{name}.png")
    return path


def render_thumbnail(tpl_path, png, size=256, sample=None):
    """Karma render of the template on a UV sphere -> png, filled with the sample texture set
    (default: <Templates>/_sample, made by build_starter_templates). Runs in a throwaway LOP network."""
    if sample is None:
        import mke_material
        folder = f"{os.path.dirname(tpl_path)}/_sample"
        sample = mke_material.classify(folder)[0] if os.path.isdir(folder) else {}
    net, geo, karma = _thumbnail_net(tpl_path, png, size, sample)
    try:
        karma.parm("execute").pressButton()
    finally:
        net.destroy()
        geo.destroy()
    return png if os.path.isfile(png) else None


def _thumbnail_net(tpl_path, png, size, sample):
    """(lopnet, sop geo, karma LOP) for render_thumbnail."""
    import hou
    obj = hou.node("/obj")
    geo = obj.createNode("geo", "mke_matlib_ball")
    sphere = geo.createNode("sphere")
    sphere.parm("type").set("polymesh")
    sphere.parm("rows").set(64)
    sphere.parm("cols").set(64)
    uv = geo.createNode("uvproject")
    uv.parm("projtype").set("polar")
    uv.parm("urange2").set(2)  # tiles twice around, once top to bottom
    uv.setInput(0, sphere)
    normal = geo.createNode("normal")
    normal.setInput(0, uv)
    normal.setDisplayFlag(True)
    normal.setRenderFlag(True)

    net = obj.createNode("lopnet", "mke_matlib_thumb")
    ball = net.createNode("sopimport")
    ball.parm("soppath").set(normal.path())
    ball.parm("pathprefix").set("/ball")
    lib = net.createNode("materiallibrary")
    lib.setInput(0, ball)
    builder, _ = apply_template(tpl_path, sample, lib, "thumb")
    assign = net.createNode("assignmaterial")
    assign.setInput(0, lib)
    assign.parm("primpattern1").set("/ball")
    assign.parm("matspecpath1").set(f"/materials/{builder.name()}")
    cam = net.createNode("camera")
    cam.setInput(0, assign)
    cam.parm("primpath").set("/cam")
    cam.parm("tz").set(5.5)  # unit sphere fills ~85% of the frame at 50 mm
    cam.parm("aspectratiox").set(1)  # square frame (aperture mode "set ratio")
    cam.parm("aspectratioy").set(1)
    dome = net.createNode("domelight::3.0" if hou.nodeType(hou.lopNodeTypeCategory(), "domelight::3.0") else "domelight")
    dome.setInput(0, cam)
    key = net.createNode("distantlight::2.0" if hou.nodeType(hou.lopNodeTypeCategory(), "distantlight::2.0") else "distantlight")
    key.setInput(0, dome)
    key.parm("rx").set(-40)
    key.parm("ry").set(-35)
    karma = net.createNode("karma")
    karma.setInput(0, key)
    karma.parm("camera").set("/cam")
    karma.parm("resolutionx").set(size)
    karma.parm("resolutiony").set(size)
    karma.parm("picture").set(png)
    karma.parm("samplesperpixel").set(16)
    return net, geo, karma


# ---------------------------------------------------------------- browser


def _uv_tiling(builder):
    """texcoord x tiling (constant node 'tiling', float) into every mtlximage of the builder."""
    uv = builder.createNode("mtlxtexcoord", "uv")
    uv.parm("signature").set("vector2")
    tiling = builder.createNode("mtlxconstant", "tiling")
    tiling.parm("value").set(1.0)
    scaled = builder.createNode("mtlxmultiply", "uv_tiled")
    scaled.parm("signature").set("vector2FA")
    scaled.setNamedInput("in1", uv, 0)
    scaled.setNamedInput("in2", tiling, 0)
    for node in builder.children():
        if node.type().name() == "mtlximage":
            node.setNamedInput("texcoord", scaled, 0)
    return tiling


def _rough_range(builder):
    """mtlxrange 'rough_range' between the roughness map and the surface: outlow/outhigh = min/max roughness."""
    image, surface = builder.node("specular_roughness"), builder.node("mtlxstandard_surface")
    rng = builder.createNode("mtlxrange", "rough_range")
    rng.setNamedInput("in", image, 0)
    surface.setNamedInput("specular_roughness", rng, 0)


def build_starter_templates(root, sample_id="brick_wall_001"):
    """Builds the MKE starter templates in <root>/MKE/Templates (+ Karma thumbnails, sample set _sample = Poly Haven
    `sample_id` 1k). Overwrites templates of the same name. Returns the .cpio paths."""
    import shutil
    import hou
    import mke_material
    import voptoolutils
    tpl_dir = f"{root}/MKE/Templates"
    os.makedirs(tpl_dir, exist_ok=True)
    if not os.path.isdir(f"{tpl_dir}/_sample"):
        folder = polyhaven_download(sample_id, tpl_dir, "1k")
        os.replace(folder, f"{tpl_dir}/_sample")
    net = hou.node("/obj").createNode("lopnet", "mke_matlib_templates")
    lib = net.createNode("materiallibrary")

    def textured(name, channels):
        return mke_material.build(None, name, lib, {c: "" for c in channels}, layout=False)[0]

    def empty(name):
        return voptoolutils._setupMtlXBuilderSubnet(destination_node=lib, name=name, mask=voptoolutils.KARMAMTLX_TAB_MASK,
                                                    folder_label="Karma Material Builder", render_context="kma")

    builders = []
    # UV-mapped PBR: tiling knob, roughness min/max.
    b = textured("PBR_UV", ("base_color", "specular_roughness", "metalness", "normal", "displacement"))
    _uv_tiling(b)
    _rough_range(b)
    builders.append(b)

    # Triplanar in object space: no UVs needed. Knobs: tiling (per metre), blend.
    b = empty("PBR_Triplanar")
    surface, disp = b.node("mtlxstandard_surface"), b.node("mtlxdisplacement")
    pos = b.createNode("mtlxposition", "position")
    pos.parm("space").set("object")
    tiling = b.createNode("mtlxconstant", "tiling")
    tiling.parm("value").set(1.0)
    scaled = b.createNode("mtlxmultiply", "position_tiled")
    scaled.parm("signature").set("vector3FA")
    scaled.setNamedInput("in1", pos, 0)
    scaled.setNamedInput("in2", tiling, 0)
    blend = b.createNode("mtlxconstant", "blend")
    blend.parm("value").set(0.3)
    for channel, signature, is_color in (("base_color", "color3", True), ("specular_roughness", "default", False),
                                         ("metalness", "default", False), ("normal", "vector3", False),
                                         ("displacement", "default", False)):
        tri = b.createNode("mtlxtriplanarprojection", f"{channel}_tri")
        tri.parm("signature").set(signature)
        tri.setNamedInput("position", scaled, 0)
        tri.setNamedInput("blend", blend, 0)
        for axis in "xyz":
            space = tri.parm(f"file{axis}colorspace")
            if space is not None and not is_color:
                space.set("raw")
        if channel == "normal":
            nmap = b.createNode("mtlxnormalmap", "normal_map")
            nmap.setNamedInput("in", tri, 0)
            surface.setNamedInput("normal", nmap, 0)
        elif channel == "displacement":
            disp.setNamedInput("displacement", tri, 0)
            disp.parm("scale").set(0.05)
        else:
            surface.setNamedInput(channel, tri, 0)
    builders.append(b)

    # SOP attributes: Cd (displayColor primvar), rough, metallic. No textures.
    b = empty("SOP_Attributes")
    surface = b.node("mtlxstandard_surface")
    for node_name, prop, signature, default, slot in (("attr_Cd", "displayColor", "color3", (0.5, 0.5, 0.5), "base_color"),
                                                       ("attr_rough", "rough", "default", 0.4, "specular_roughness"),
                                                       ("attr_metallic", "metallic", "default", 0.0, "metalness")):
        attr = b.createNode("mtlxgeompropvalue", node_name)
        attr.parm("signature").set(signature)
        attr.parm("geomprop").set(prop)
        if signature == "color3":
            attr.parmTuple("default_color3").set(default)
        else:
            attr.parm("default").set(default)
        surface.setNamedInput(slot, attr, 0)
    builders.append(b)

    # Vegetation: thin-walled translucency + opacity cut-out.
    b = textured("Leaf_Translucent", ("base_color", "specular_roughness", "normal", "opacity", "subsurface_color"))
    _uv_tiling(b)
    builders.append(b)

    # Glass: transmission, roughness map for frosted areas, normal for imperfections.
    b = textured("Glass", ("specular_roughness", "normal"))
    surface = b.node("mtlxstandard_surface")
    surface.parm("transmission").set(1.0)
    surface.parm("specular_IOR").set(1.5)
    _uv_tiling(b)
    _rough_range(b)
    b.node("rough_range").parm("outhigh").set(0.3)  # glass stays fairly sharp
    builders.append(b)

    # Emissive screens / signs: the colour map also drives emission (node base_color_emit gets the same map).
    # Intensity = emission on the surface node.
    b = textured("Emissive", ("base_color", "specular_roughness", "normal"))
    emit = b.createNode("mtlximage", "base_color_emit")
    emit.parm("signature").set("color3")
    surface = b.node("mtlxstandard_surface")
    surface.setNamedInput("emission_color", emit, 0)
    surface.parm("emission").set(1.0)
    _uv_tiling(b)
    builders.append(b)

    paths = []
    try:
        for b in builders:
            b.layoutChildren()
            paths.append(save_template(b, root, b.name()))
    finally:
        net.destroy()
    return paths


def default_root():
    import mke_project
    return mke_project.get_pref("matlib_root") or DEFAULT_ROOT


def show_browser():
    """Focuses an existing MKE Materials pane tab, else opens one as a floating Houdini panel."""
    import hou
    for tab in hou.ui.paneTabs():
        if tab.type() == hou.paneTabType.PythonPanel and tab.activeInterface() \
                and tab.activeInterface().name() == "mke_matlib":
            tab.setIsCurrentTab()
            return tab
    tab = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.PythonPanel, size=(1100, 720))
    tab.setActiveInterface(hou.pypanel.interfaceByName("mke_matlib"))
    tab.showToolbar(False)
    return tab


def MaterialBrowser(parent=None):
    register_drop()
    return _browser_class()(parent)


def _browser_class():
    import hou
    import mke_megascans
    from hutil.Qt import QtCore, QtGui, QtWidgets

    class _Browser(QtWidgets.QWidget):
        ICON = 128

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("MKE Material Library")
            self.root = QtWidgets.QLineEdit(default_root())
            self.root.setToolTip("Library root: PolyHaven/, AMD/, MKE/Textures/, MKE/Templates/")
            self.source = QtWidgets.QComboBox()
            self.source.addItems(("All sources",) + VIEWS + SOURCES)
            self.source.insertSeparator(1 + len(VIEWS))
            self.source.insertSeparator(1)
            self.category = QtWidgets.QComboBox()
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("Search name, category or tag...")
            self.list = self.List()
            self.list.setViewMode(QtWidgets.QListView.IconMode)
            self.list.setIconSize(QtCore.QSize(self.ICON, self.ICON))
            self.list.setGridSize(QtCore.QSize(self.ICON + 16, self.ICON + 40))
            self.list.setResizeMode(QtWidgets.QListView.Adjust)
            self.list.setMovement(QtWidgets.QListView.Static)  # disables drag: re-enabled below
            self.list.setDragEnabled(True)
            self.list.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
            self.list.setWordWrap(True)
            self.list.setUniformItemSizes(True)
            self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            self.list.customContextMenuRequested.connect(self._menu)

            self.template = QtWidgets.QComboBox()
            self.template.setToolTip("Setup used for texture sets (Poly Haven, Megascans, your folders). "
                                     "Ignored for AMD MaterialX graphs.")
            self.sync_btn = QtWidgets.QPushButton("Sync online")
            self.sync_btn.setToolTip("Fetch the Poly Haven and AMD catalogs and thumbnails (textures download in 4k when used)")
            self.save_btn = QtWidgets.QPushButton("Save selected as template")
            self.save_btn.setToolTip("Selected Karma Material Builder -> MKE/Templates, with a Karma thumbnail.\n"
                                     "Texture nodes named base_color, roughness, metalness, normal, displacement, opacity,\n"
                                     "emission, translucency (or base_color_tri, roughness1...) get the maps when it is used.")
            self.create_btn = QtWidgets.QPushButton("Create material")
            self.create_btn.setToolTip("Double-click a thumbnail does the same.\nDrag a thumbnail into a LOP network "
                                       "(new Material Library there) or inside a Material Library.")
            import mke_project
            self.rat = QtWidgets.QCheckBox(".rat")
            self.rat.setToolTip("Convert the maps to .rat (mipmapped) when copying them to $JOB/IN:\n"
                                "faster loads and less memory in Karma. AMD MaterialX files keep their textures.")
            self.rat.setChecked(bool(mke_project.get_pref("matlib_rat", True)))
            self.rat.toggled.connect(lambda on: mke_project.set_pref("matlib_rat", on))
            self.assign = QtWidgets.QCheckBox("Assign to selection")
            self.assign.setToolTip("Assign the new material to the prims selected in the viewport / Scene Graph Tree\n"
                                   "(Material Library wired into the scene + Assign Material). Works on drop too.")
            self.assign.setChecked(bool(mke_project.get_pref("matlib_assign", False)))
            self.assign.toggled.connect(lambda on: mke_project.set_pref("matlib_assign", on))
            self.status = QtWidgets.QLabel()
            self.status.setStyleSheet("color: #8a8a8a;")

            top = QtWidgets.QHBoxLayout()
            top.addWidget(QtWidgets.QLabel("Library"))
            top.addWidget(self.root, 1)
            top.addWidget(self.source)
            top.addWidget(self.category)
            top.addWidget(self.search, 1)
            bottom = QtWidgets.QHBoxLayout()
            bottom.addWidget(self.status, 1)
            bottom.addWidget(self.sync_btn)
            bottom.addWidget(self.save_btn)
            bottom.addWidget(QtWidgets.QLabel("Template"))
            bottom.addWidget(self.template)
            bottom.addWidget(self.rat)
            bottom.addWidget(self.assign)
            bottom.addWidget(self.create_btn)
            layout = QtWidgets.QVBoxLayout(self)
            layout.addLayout(top)
            layout.addWidget(self.list, 1)
            layout.addLayout(bottom)

            self.root.editingFinished.connect(self.refresh)
            self.source.currentIndexChanged.connect(self._categories)
            self.category.currentIndexChanged.connect(self._filter)
            self.search.textChanged.connect(self._filter)
            self.list.itemSelectionChanged.connect(self._selection)
            self.list.itemDoubleClicked.connect(lambda *_: self._create())
            self.create_btn.clicked.connect(self._create)
            self.sync_btn.clicked.connect(self._sync)
            self.save_btn.clicked.connect(self._save)
            self.refresh()

        def _root(self):
            return self.root.text().strip().rstrip("/\\").replace("\\", "/")

        def refresh(self):
            import mke_project
            mke_project.set_pref("matlib_root", self._root())
            self.entries = entries(self._root(), mke_megascans.default_root())
            self.favs = set(favorites())
            self.list.clear()
            placeholder = QtGui.QPixmap(self.ICON, self.ICON)
            placeholder.fill(QtGui.QColor("#333"))
            for e in self.entries:
                item = QtWidgets.QListWidgetItem()
                item.setData(QtCore.Qt.UserRole, e)
                item.setIcon(QtGui.QIcon(self._pixmap(e["thumb"]) or placeholder))
                self._label(item)
                self.list.addItem(item)
            current = self.template.currentText()
            self.template.clear()
            self.template.addItem("Default (MKE)", None)
            for e in self.entries:
                if e["source"] == "Templates":
                    self.template.addItem(e["name"], e["key"][4:])
            self.template.setCurrentText(current)
            self._categories()

        def _label(self, item):
            e = item.data(QtCore.Qt.UserRole)
            online = e["source"] in ("Poly Haven", "AMD") and not e.get("local")
            item.setText(("★ " if e["key"] in self.favs else "") + e["name"] + ("  ☁" if online else ""))
            size = f"\nReal size {e['size']:g} m" if e.get("size") else ""
            item.setToolTip(f"{e['source']}  {e['category']}{size}" + ("\nDownloads in 4k when used" if online else "")
                            + "\nRight-click: favourite")

        def _menu(self, point):
            item = self.list.itemAt(point)
            if item is None:
                return
            key = item.data(QtCore.Qt.UserRole)["key"]
            menu = QtWidgets.QMenu(self)
            action = menu.addAction("Remove from favourites" if key in self.favs else "Add to favourites")
            if menu.exec_(self.list.mapToGlobal(point)) is action:
                if toggle_favorite(key):
                    self.favs.add(key)
                else:
                    self.favs.discard(key)
                self._label(item)
                self._filter()

        def _pixmap(self, path):
            if not path:
                return None
            reader = QtGui.QImageReader(path)
            reader.setDecideFormatFromContent(True)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(self.ICON, self.ICON, QtCore.Qt.KeepAspectRatio))
            pixmap = QtGui.QPixmap.fromImage(reader.read())
            return pixmap if not pixmap.isNull() else None

        def _categories(self):
            source = self.source.currentText()
            cats = sorted({e["category"] for e in self.entries
                           if e["category"] and source in (("All sources", e["source"]) + VIEWS)})
            current = self.category.currentText()
            self.category.blockSignals(True)
            self.category.clear()
            self.category.addItems(["All categories"] + cats)
            self.category.setCurrentText(current)
            self.category.blockSignals(False)
            self._filter()

        def _filter(self):
            source, cat = self.source.currentText(), self.category.currentText()
            words = self.search.text().lower().split()
            view = {"Favorites": self.favs, "Recent": set(recent()), "This project": project_keys()}.get(source)
            shown = 0
            for i in range(self.list.count()):
                item = self.list.item(i)
                e = item.data(QtCore.Qt.UserRole)
                text = f"{e['name']} {e['category']} {e['tags']}".lower()
                in_source = e["key"] in view if view is not None else source in ("All sources", e["source"])
                hide = not in_source or cat not in ("All categories", e["category"]) \
                    or not all(w in text for w in words)
                item.setHidden(hide)
                shown += not hide
            self.status.setText(f"{shown} materials")
            self._selection()

        def _selection(self):
            item = self.list.currentItem()
            self.create_btn.setEnabled(bool(item and item.isSelected() and not item.isHidden()))

        def _sync(self):
            try:
                counts = mke_hdri._with_progress("Material Library: online catalogs", lambda p: sync(self._root(), p))
            except OSError as error:
                hou.ui.displayMessage(f"Sync failed: {error}", severity=hou.severityType.Warning, title="MKE Materials")
                return
            self.refresh()
            self.status.setText("  ".join(f"{k}: {v}" for k, v in counts.items()))

        def _save(self):
            builder = next((n for n in hou.selectedNodes() if n.type().name() == "subnet"
                            and n.parent().type().name() == "materiallibrary"), None)
            if builder is None:
                hou.ui.displayMessage("Select a Karma Material Builder inside a Material Library LOP.",
                                      severity=hou.severityType.Warning, title="MKE Materials")
                return
            ok, name = hou.ui.readInput("Template name", buttons=("Save", "Cancel"), initial_contents=builder.name(),
                                        title="MKE Materials")
            if ok != 0 or not name.strip():
                return
            try:
                path = save_template(builder, self._root(), name.strip())
            except (RuntimeError, OSError, hou.Error) as error:
                hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE Materials")
                return
            self.refresh()
            self.status.setText(f"Template saved: {path}")

        def prepare(self, item):
            """prepare() for a list item under a progress bar. None on error/cancel."""
            e = item.data(QtCore.Qt.UserRole)
            try:
                prepared = mke_hdri._with_progress(f"Material Library: {e['name']}",
                                                   lambda p: prepare(e["key"], self._root(), p, self.rat.isChecked()))
            except (OSError, ValueError, hou.Error) as error:
                hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE Materials")
                return None
            add_recent(e["key"])
            if e["source"] in ("Poly Haven", "AMD") and not e.get("local"):
                e["local"] = True
                item.setData(QtCore.Qt.UserRole, e)
                self._label(item)
            return prepared

        def _create(self):
            item = self.list.currentItem()
            prepared = item and self.prepare(item)
            if not prepared:
                return
            prims = selected_prims() if self.assign.isChecked() else None
            try:
                node, message = build(prepared, self.template.currentData(), assign=prims)
            except (OSError, ValueError, hou.Error) as error:
                hou.ui.displayMessage(str(error), severity=hou.severityType.Warning, title="MKE Materials")
                return
            node.setSelected(True, clear_all_selected=True)
            if self.assign.isChecked() and not prims:
                message += "   (no prim selected: not assigned)"
            self.status.setText(message if _job_ok() else message + "   (no $JOB: maps used from the library)")

    class _List(QtWidgets.QListWidget):
        """Drag a thumbnail: download + $JOB/IN copy first, then JSON for the network editor drop handler."""

        def mimeData(self, items):
            browser = self.parent()
            while browser is not None and not isinstance(browser, _Browser):
                browser = browser.parent()
            prepared = browser.prepare(items[0]) if items and browser else None
            if not prepared:
                return None
            mime = QtCore.QMimeData()
            mime.setData(mime_type, json.dumps({"type": "mke_matlib", "item": prepared,
                                                "template": browser.template.currentData(),
                                                "assign": browser.assign.isChecked()}).encode("utf-8"))
            return mime

    _Browser.List = _List
    return _Browser


if __name__ == "__main__":  # self-check, no Houdini needed: python mke_matlib.py
    import tempfile
    assert channel_of_node("base_color") == "base_color" and channel_of_node("base_color_tri") == "base_color"
    assert channel_of_node("roughness1") == "specular_roughness" and channel_of_node("normal") == "normal"
    assert channel_of_node("normal_map") == "normal" and channel_of_node("mtlxstandard_surface") is None
    assert channel_of_node("roughness_remap") == "specular_roughness" and channel_of_node("colorcorrect") is None
    assert _package_choice({"a": "1k 8b", "b": "4k 16b", "c": "4k 8b", "d": "8k 8b"}, "4k") == "c"
    assert _package_choice({"a": "8k 8b"}, "4k") is None
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(f"{tmp}/MKE/Templates")
        open(f"{tmp}/MKE/Templates/triplanar.cpio", "w").close()
        os.makedirs(f"{tmp}/PolyHaven")
        with open(f"{tmp}/PolyHaven/polyhaven.json", "w") as f:
            json.dump({"brick": {"name": "Brick", "categories": ["brick", "wall"], "tags": ["red"], "dimensions": [2500, 2500]}}, f)
        os.makedirs(f"{tmp}/AMD")
        with open(f"{tmp}/AMD/amd.json", "w") as f:
            json.dump({"u1": {"title": "Oak", "category": "Wood", "tags": ["old"]}}, f)
        os.makedirs(f"{tmp}/ms/surface/rock_a")
        got = {e["key"]: e for e in entries(tmp, f"{tmp}/ms")}
        assert got[f"tpl:{tmp}/MKE/Templates/triplanar.cpio"]["source"] == "Templates"
        assert got["ph:brick"]["category"] == "Brick" and "red" in got["ph:brick"]["tags"]
        assert got["ph:brick"]["size"] == 2.5
        assert got["amd:u1"]["category"] == "Wood" and got[f"ms:{tmp}/ms/surface/rock_a"]["source"] == "Megascans"
        z = f"{tmp}/evil.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("../escape.txt", "x")
        try:
            _safe_extract(z, f"{tmp}/out")
            raise AssertionError("unsafe zip extracted")
        except OSError:
            pass
    print("ok")
