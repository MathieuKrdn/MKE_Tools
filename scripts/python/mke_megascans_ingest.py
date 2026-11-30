"""Batch ingest of a Megascans library: one Component Builder USD per asset + Asset Catalog entry.

Run with hython (Indie), never from an Apprentice session:
    hython mke_megascans_ingest.py --root S:/_RESSOURCES/MEGASCAN_LIBRARY/Downloaded --workers 6
Options: --factor 0.01 (displacement = object size x factor), --rebuild, --limit N, --kind 3d|3dplant
Workers are separate hython processes; the master alone writes the catalog (sqlite).
"""
import argparse
import os
import subprocess
import sys
import time

import hou
import mke_megascans as ms

SETTLE = 300  # seconds: folders touched more recently are still being downloaded


def _busy(path):
    now = time.time()
    return any(now - os.path.getmtime(os.path.join(path, f)) < SETTLE for f in os.listdir(path))


def todo(root, rebuild=False, kind=None):
    jobs = []
    for k, path in ms.list_assets(root):
        if kind and k != kind or _busy(path):
            continue
        if not rebuild and ms.scan(path)["usd"]:
            continue
        jobs.append(path)
    return jobs


def work(paths, factor, log):
    with open(log, "a", encoding="utf-8") as out:
        for path in paths:
            hou.hipFile.clear(suppress_save_prompt=True)
            t = time.time()
            try:
                ms.build(path, write=True, factor=factor, catalog=False)
                out.write(f"OK\t{time.time() - t:.1f}\t{path}\n")
            except Exception as e:  # one broken asset must not stop the batch
                out.write(f"FAIL\t{time.time() - t:.1f}\t{path}\t{str(e).splitlines()[0] if str(e) else type(e).__name__}\n")
            out.flush()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=ms.default_root())
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) // 4))
    p.add_argument("--factor", type=float, default=None)
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--kind", choices=("3d", "3dplant"))
    p.add_argument("--worker-list")  # internal
    p.add_argument("--log")          # internal
    a = p.parse_args()

    if a.worker_list:
        with open(a.worker_list, encoding="utf-8") as f:
            work(f.read().splitlines(), a.factor, a.log)
        return

    jobs = todo(a.root, a.rebuild, a.kind)
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(jobs)} assets to build, {a.workers} workers", flush=True)
    if not jobs:
        return
    logdir = os.path.join(a.root, "_ingest_logs")
    os.makedirs(logdir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    t0, procs, logs = time.time(), [], []
    for i in range(a.workers):
        chunk = jobs[i::a.workers]
        if not chunk:
            continue
        lst = os.path.join(logdir, f"{stamp}_w{i}.txt")
        log = os.path.join(logdir, f"{stamp}_w{i}.log")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("\n".join(chunk))
        cmd = [sys.executable, os.path.abspath(__file__), "--worker-list", lst, "--log", log]
        if a.factor is not None:
            cmd += ["--factor", str(a.factor)]
        procs.append(subprocess.Popen(cmd))
        logs.append(log)
    for proc in procs:
        proc.wait()

    ok, failed = [], []
    for log in logs:
        if os.path.isfile(log):
            for line in open(log, encoding="utf-8"):
                parts = line.rstrip("\n").split("\t")
                (ok if parts[0] == "OK" else failed).append(parts)
    for parts in ok:
        try:
            ms.add_to_catalog(parts[2])
        except Exception as e:
            failed.append(["CATALOG", "0", parts[2], str(e)])
    dt = time.time() - t0
    print(f"Done in {dt / 60:.1f} min: {len(ok)} built, {len(failed)} failed "
          f"({dt / max(len(jobs), 1):.1f} s/asset wall). Logs: {logdir}", flush=True)
    for parts in failed:
        print("  " + " | ".join(parts[2:] + parts[:1]), flush=True)


if __name__ == "__main__":
    main()
