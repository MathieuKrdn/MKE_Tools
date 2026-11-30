"""Download your acquired Megascans 3d / 3dplant assets into the MKE Megascans library (no Houdini needed).

Uses the legacy quixel.com API with YOUR session token (you paste it, it is never saved):
  quixel.com/megascans/purchased, logged in -> F12 > Application > Cookies > https://quixel.com > "auth"
  -> the value is URL-encoded JSON, copy its "token" field (or run in the console, it lands in the clipboard:
     copy(JSON.parse(decodeURIComponent(document.cookie.split('auth=')[1].split(';')[0])).token) )
Tokens expire after ~24 h.

  python mke_megascans_download.py --probe 1      # dump metadata of 1 asset + download it (first test)
  python mke_megascans_download.py                # everything not downloaded yet
  python mke_megascans_download.py --limit 50 --workers 4 --root S:/_RESSOURCES/MEGASCAN_LIBRARY/Downloaded

Each asset lands in <root>/<3d|3dplant>/<zip name>/ (the layout mke_megascans.scan reads), 4K jpg maps,
EXR displacement, FBX LODs. Already extracted assets are skipped; failures go to <root>/_download_failed.json.
Stops when the disk has less than --keep-free GB left.
"""
import argparse
import concurrent.futures
import getpass
import io
import json
import os
import re
import shutil
import sys
import threading
import urllib.error
import urllib.request
import zipfile

API = "https://quixel.com/v1"
FILES = "https://assetdownloads.quixel.com/download/{}?preserveStructure=true&url=https%3A%2F%2Fquixel.com%2Fv1%2Fdownloads"
MAPS = ("albedo", "roughness", "normal", "displacement", "opacity", "translucency", "metalness")
RES = "4096x4096"
LOCK = threading.Lock()


def call(token, url, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"authorization": f"Bearer {token}",
                                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers


def kind_of(meta):
    """'3d', '3dplant' or None (surfaces, atlases, brushes are skipped). Heuristic until a probe shows the real fields."""
    blob = json.dumps(meta).lower()
    cats = json.dumps(meta.get("categories") or meta.get("semanticTags") or "").lower()
    if any(k in cats for k in ("atlas", "surface", "brush", "decal", "imperfection")):
        return None
    if "3dplant" in blob or "3d plant" in blob or "plant" in cats:
        return "3dplant"
    if '"3d"' in blob or "3d asset" in blob or "_lod" in blob:
        return "3d"
    return None


def payload(asset_id, maps):
    components = [{"type": m, "resolution": RES, "mimeType": "image/x-exr" if m == "displacement" else "image/jpeg"}
                  for m in maps]
    return {"asset": asset_id, "components": components,
            "config": {"meshMimeType": "application/x-fbx", "lowerlod_meshes": True, "lowerlod_normals": True,
                       "highpoly": False, "ztool": False, "brushes": False}}


def request_download(token, asset_id):
    """POST /downloads, dropping map types / resolutions the asset does not have."""
    maps = list(MAPS)
    for _ in range(len(MAPS) + 2):
        try:
            body, _ = call(token, f"{API}/downloads", payload(asset_id, maps))
            return json.loads(body)["id"]
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")
            missing = next((m for m in maps if m in text.lower()), None)
            if error.code == 400 and missing:
                maps.remove(missing)  # 'type not found' / 'resolution not found' for this map
                continue
            if error.code == 400 and maps:
                maps = []  # let the server pick its defaults
                continue
            raise RuntimeError(f"HTTP {error.code}: {text[:300]}")
    raise RuntimeError("download request kept failing")


def extract(blob, filename, target_root):
    folder = os.path.join(target_root, re.sub(r"\.zip$", "", filename, flags=re.I))
    tmp = folder + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(tmp)
    inner = [os.path.join(tmp, d) for d in os.listdir(tmp)]
    src = inner[0] if len(inner) == 1 and os.path.isdir(inner[0]) else tmp  # zip with one top folder
    shutil.rmtree(folder, ignore_errors=True)
    shutil.move(src, folder)
    shutil.rmtree(tmp, ignore_errors=True)
    return folder


def done_ids(root):
    ids = set()
    for kind in ("3d", "3dplant"):
        base = os.path.join(root, kind)
        if os.path.isdir(base):
            ids.update(d.rsplit("_", 1)[-1] for d in os.listdir(base) if not d.endswith(".part"))
    return ids


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default="S:/_RESSOURCES/MEGASCAN_LIBRARY/Downloaded")
    parser.add_argument("--limit", type=int, default=0, help="max assets this run (0 = all)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--keep-free", type=float, default=200, help="GB to leave free on the disk")
    parser.add_argument("--probe", type=int, default=0, help="dump metadata of N assets to <root>/_probe and download them")
    args = parser.parse_args()
    token = (os.environ.get("MEGASCANS_TOKEN") or getpass.getpass("Quixel auth token (hidden): ")).strip().strip("'\"")
    if not token.isascii():
        sys.exit("The token was cut by the browser console (it contains '...'). Copy it with copy(...) instead.")

    try:
        acquired = json.loads(call(token, f"{API}/assets/acquired")[0])
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")[:400]
        sys.exit(f"Quixel refused the asset list (HTTP {error.code}): {body}")
    ids = [a["assetID"] for a in acquired]
    skip = done_ids(args.root)
    todo = [i for i in ids if i not in skip]
    limit = args.probe or args.limit
    print(f"{len(ids)} acquired, {len(ids) - len(todo)} already in the library, {len(todo)} to check")
    failed_file = os.path.join(args.root, "_download_failed.json")
    failed = json.load(open(failed_file)) if os.path.isfile(failed_file) else {}
    stats = {"ok": 0, "skipped": 0, "failed": 0}
    stop = threading.Event()

    def work(asset_id):
        if stop.is_set():
            return
        try:
            meta = json.loads(call(token, f"{API}/assets/{asset_id}")[0])
            if args.probe:
                os.makedirs(os.path.join(args.root, "_probe"), exist_ok=True)
                with open(os.path.join(args.root, "_probe", f"{asset_id}.json"), "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=1)
            kind = kind_of(meta)
            if kind is None and not args.probe:
                with LOCK:
                    stats["skipped"] += 1
                return
            kind = kind or "3d"
            if shutil.disk_usage(args.root if os.path.isdir(args.root) else os.path.dirname(args.root)).free < args.keep_free * 1e9:
                stop.set()
                print("Disk almost full, stopping.")
                return
            blob, headers = call(token, FILES.format(request_download(token, asset_id)), timeout=600)
            name = re.search(r'filename="?([^";]+)', headers.get("content-disposition", "")).group(1)
            folder = extract(blob, name, os.path.join(args.root, kind))
            with LOCK:
                stats["ok"] += 1
                failed.pop(asset_id, None)
                print(f"[{stats['ok']}] {kind:8} {os.path.basename(folder)}  ({len(blob) / 1e6:.0f} MB)")
        except Exception as error:  # noqa: BLE001 - one bad asset must not stop the batch
            with LOCK:
                stats["failed"] += 1
                failed[asset_id] = str(error)[:300]
                print(f"FAILED {asset_id}: {str(error)[:200]}")
                if "401" in str(error):
                    stop.set()
                    print("Token rejected or expired: grab a new one.")

    # ponytail: metadata is fetched per asset to filter 3d/3dplant; a cached type index would skip surfaces faster
    batch, started = [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for asset_id in todo:
            if limit and stats["ok"] + len(batch) >= limit or stop.is_set():
                break
            batch.append(pool.submit(work, asset_id))
            if len(batch) >= args.workers * 2:
                concurrent.futures.wait(batch)
                batch = []
        concurrent.futures.wait(batch)
    os.makedirs(args.root, exist_ok=True)
    with open(failed_file, "w") as f:
        json.dump(failed, f, indent=1)
    print(f"Done: {stats['ok']} downloaded, {stats['skipped']} skipped (not 3d/3dplant), {stats['failed']} failed")


if __name__ == "__main__":
    sys.exit(main())
