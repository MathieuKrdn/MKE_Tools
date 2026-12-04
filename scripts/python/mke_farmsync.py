"""Mirror this workstation's Houdini tools to S:/_FARM so every Deadline worker loads the same packages and HDAs.

Runs before each Deadline submission (robocopy only copies what changed). Workers other than MK_WORKSTATION
get HOUDINI_PACKAGE_DIR=FARM_PACKAGES from the repository's custom/plugins/GlobalJobPreLoad.py.
Left out on purpose: axiom, paradigm, RenderMan (install/licence per machine), Prism, fxhoudinimcp,
Megascans LiveLink, OD Shelf Tools, the Deadline client package, qLib (its path is broken here).

Run by hand: hython mke_farmsync.py
"""
import json
import os
import subprocess
import sys

FARM_PACKAGES = "S:/_FARM/houdini22.0/packages"
DOCS = os.path.join(os.path.expanduser("~"), "Documents").replace("\\", "/")
PREFS = f"{DOCS}/houdini22.0"

# folder copied -> (source, extra robocopy args)
MIRRORS = {
    "MKE_Tools": (f"{PREFS}/packages/MKE_Tools", ["/XD", ".git", "backup", "non_commercial", "__pycache__", ".agent"]),
    "FicheCacheManager": (f"{PREFS}/packages/FicheCacheManager", ["/XD", "__pycache__", ".agent"]),
    "MOPS": (f"{DOCS}/MOPS-master", ["/XD", ".git"]),
    "AssetIngester": (f"{DOCS}/houdini21.0/packages/AssetIngester", ["/XD", "__pycache__"]),
    "MK_otls/otls": (f"{PREFS}/otls", ["*.hda", "*.hdalc", "*.hdanc", "*.otl", "/XD", "backup"]),
}

# package files written in FARM_PACKAGES ($HOUDINI_PACKAGE_PATH = the folder holding the .json)
PACKAGES = {
    "MKE_Tools": {
        "load_package_once": True, "name": "MKE_Tools",
        "env": [{"MKETOOLS_DIR": "$HOUDINI_PACKAGE_PATH/MKE_Tools",
                 "HOUDINI_TOOLBAR_PATH": "$HOUDINI_TOOLBAR_PATH;$MKETOOLS_DIR/toolbar",
                 "HOUDINI_PATH": "$HOUDINI_PATH;$MKETOOLS_DIR;&"},
                {"PYTHONPATH": "$HOUDINI_PATH;$MKETOOLS_DIR/scripts;&"}],
        "path": "$MKETOOLS_DIR"},
    "FicheCacheManager": {
        "env": [{"FCM": "$HOUDINI_PACKAGE_PATH/FicheCacheManager"},
                {"PYTHONPATH": {"method": "append", "value": "$FCM/python"}},
                {"HOUDINI_PYTHON_PANEL_PATH": {"method": "append", "value": "$FCM/python_panels"}}],
        "path": "$FCM"},
    "MOPS": {"env": [{"MOPS": "$HOUDINI_PACKAGE_PATH/MOPS"}], "hpath": ["$MOPS"]},
    "AssetIngester": {
        "name": "AssetIngester",
        "env": [{"ASSETINGESTER_DIR": "$HOUDINI_PACKAGE_PATH/AssetIngester",
                 "HOUDINI_TOOLBAR_PATH": "$HOUDINI_TOOLBAR_PATH;$ASSETINGESTER_DIR/toolbar",
                 "HOUDINI_PATH": "$HOUDINI_PATH;$ASSETINGESTER_DIR/config/icons;&"},
                {"PYTHONPATH": "$HOUDINI_PATH;$ASSETINGESTER_DIR/scripts;&"}],
        "path": "$ASSETINGESTER_DIR"},
    "MK_otls": {"path": "$HOUDINI_PACKAGE_PATH/MK_otls"},  # houdini22.0/otls, scanned as <path>/otls
}


def sync(root=FARM_PACKAGES):
    """Mirror everything to `root`. Returns the list of problems ('' items skipped); never raises."""
    problems = []
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    for dest, (src, extra) in MIRRORS.items():
        if not os.path.isdir(src):
            problems.append(f"missing source {src}")
            continue
        files = [a for a in extra if a.startswith("*")]
        opts = [a for a in extra if not a.startswith("*")]
        # /MIR keeps the farm copy identical (deletes what was deleted here); /R:2 /W:2 = don't hang on a locked file
        args = ["robocopy", src, f"{root}/{dest}", *files, "/MIR", "/R:2", "/W:2", "/NP", "/NFL", "/NDL", "/NJH", "/NJS", *opts]
        code = subprocess.run(args, capture_output=True, text=True, creationflags=flags).returncode
        if code >= 8:  # robocopy: 0-7 = success variants
            problems.append(f"robocopy {dest} failed (code {code})")
    for name, data in PACKAGES.items():
        path = f"{root}/{name}.json"
        text = json.dumps(data, indent=4)
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    continue
        except OSError:
            pass
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as error:
            problems.append(f"{path}: {error}")
    return problems


def sync_for_submit():
    """Called before a Deadline submission: a failed sync is reported, it does not block the job."""
    try:
        problems = sync()
    except Exception as error:
        problems = [str(error)]
    for p in problems:
        print(f"[mke_farmsync] {p}")
    return problems


if __name__ == "__main__":
    print(sync() or "farm tools in sync")
