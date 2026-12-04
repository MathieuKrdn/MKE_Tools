# MKE_Tools — notes for Claude

Personal Houdini pipeline package of Mathieu (freelance VFX, solo + one Deadline worker).
Repo `MathieuKrdn/MKE_Tools`, working branch **`h22-qt6`**. User doc: `README.md`.

## Target environment
- **Houdini 22.0.429**, which ships **Python 3.11** (`$HFS/python311`), **Qt6/PySide6** via `hutil.Qt`
  (never import PySide2/PySide6 directly; `hutil.Qt` has no `QShortcut`, use `keyPressEvent`).
  `python3.11libs/pythonrc.py` is the one that runs; `python3.13libs/` is an identical copy for 22.0.459+ builds, keep both in sync.
- Also loaded by Houdini 21.0.596 (Python 3.11, same folders via absolute paths in `houdini21.0/packages`): don't use H22-only APIs
  in shared code without a fallback.
- hython: `C:/Program Files/Side Effects Software/Houdini 22.0.429/bin/hython.exe`.
- Windows, shared drive `S:` (HDRI library `S:/HDRI`, Megascans library under `S:/_RESSOURCES`).
- Deadline 10 (`deadlinecommand`, CommandLine plugin). Workstation hosts DB/repo, second worker has the same Houdini build and the shared drives but **no MKE_Tools HDAs**.

## Hard rules
- **Indie license only.** Never save, build or rebuild an HDA (`otls/*.hdalc`) or a scene from an Apprentice/Education session:
  SideFX won't let those files back into Indie. Builders check `hou.licenseCategory()` (`mke_project` `NON_COMMERCIAL`,
  `mke_postfx.build`). `.hdanc` / `non_commercial/` files are Apprentice leftovers, don't use them as sources.
- **Tool UI text is in English** (labels, tooltips, dialogs, status messages). Docstrings/comments in English too.
- **Don't commit Mathieu's local work.** `git status` usually shows his own uncommitted changes (e.g. `MKE_Tools.json`
  moved one level up to `packages/MKE_Tools.json`, `non_commercial/`, `otls/MKE_recipes.hdanc`). Stage only the files
  you changed (`git add <path>`, never `git add -A`/`.`), and **ask before committing or pushing**.
- Secrets never live in the package or in scenes: the Discord webhook comes from `$MKE_DISCORD_WEBHOOK` or the user prefs.
- `otls/backup/` is git-ignored; leave it alone.

## Layout
```
packages/MKE_Tools.json        package file (lives OUTSIDE the repo, next to the folder)
MainMenuCommon.xml             "MK Utils" main menu
OPmenu.xml                     node RMB: Deadline "now" / "tonight"
scripts/456.py                 on every scene load: manual update mode, $JOB/$CACHE from project
python3.1xlibs/pythonrc.py     on Houdini start: Projects dashboard (deferred until UI is up)
scripts/sop/filecache-2.0_OnCreated.py   hooks Discord callbacks on SideFX File Cache nodes
scripts/python/                all logic (see below)
python_panels/                 mke_projects / mke_hdri / mke_megascans pane tabs
otls/                          HDAs (lop_MKE.mke_submitter, mke_filecache, mke_render_layer, cop_MKE.postfx, ...)
deadline/events/MKEDiscord/    Deadline event plugin (copy into the Deadline repository's events/)
config/project_presets.json    project folder templates per type (ASSET, CHARACTER, ENVIRONMENT, FX, RND)
toolbar/                       shelves
```

## Modules (scripts/python)
- `mke_project.py` — core, no UI: presets, `PIPELINE/project.json`, `$JOB`/`$CACHE`, version parsing (`VERSION_RE`),
  shots/assets, version graph, prefs (`get_pref`/`set_pref` → `mke_projects_prefs.json` in the Houdini prefs dir),
  **autosave** (every 15 min to `<scene dir>/autosave/<name>_autosave.hip`, one per version), license check.
- `projectSetup.py` — Projects dashboard UI (tabs Versions, Media, Notes, Time, Disk, Queue). Big file, UI only.
- `saveUp.py` — version up current scene via `mke_project`.
- `mke_daily.py` — daily flipbook → mp4 `YYMMDD_PROJECT_CONTEXT_desc_v012_MK.mp4` in `_DAILIES/`.
- `mke_notify.py` — Discord webhook (file cache start/done, dailies). `configure()` = setup dialog.
- `mke_deadline.py` / `mke_deadline_cook.py` / `mke_husk_render.py` — night queue: jobs run this Houdini's hython via
  CommandLine plugin, chained by node connections, stored in `PIPELINE/queue.json`. Night start pref `night_start` (20:00).
- `mke_submitter.py` — UI behind the `mke_submitter` LOP HDA (USD export + husk job). EXR preset: `apply_exr_preset()`.
- `mke_check.py` — scene checks before farm submission. `mke_cachestate.py` — outdated cache fingerprints.
- `mke_hdri.py` — HDRI browser → Dome Light.
- `mke_matlib.py` — Material Library pane (`S:/MATERIALS`): Poly Haven textures, AMD MaterialX (referenced as-is), Megascans surfaces,
  own texture folders, Karma Material Builder templates (`MKE/Templates/*.cpio`, nodes filled by name, Karma sphere thumbnail). `mke_megascans*.py` — Megascans → Component Builder USD.
- `mke_gems.py` — builds SOP + LOP HDA `MKE::gem::1.0` (`otls/sop_MKE.gem.1.0.hdalc`, `lop_MKE.gem.1.0.hdalc`): 18 gem cuts as exact plane
  intersections, carat from density, OpenPBR material per stone (IOR, Abbe, absorption). Whole file = the HDAs' PythonModule.
  Rebuild: `mke_gems.build()` (Indie hython); geometry self-check: `python mke_gems.py`.
- `mke_comp.py` (Copernicus comp from AOVs), `mke_postfx.py` (builds `cop_MKE.postfx`), `mke_material.py`,
  `mke_tracking.py` (time/notes), `mke_archive.py` (end-of-job zip).

Separate package: **FicheCacheManager** (`packages/FicheCacheManager`, not a git repo, `$FCM`): File Cache Manager pane,
code in `python/filecache_manager/` (`script/python/` is the old standalone window).

## Conventions
- Keep logic in UI-free modules so it runs in hython; UI modules import them, not the reverse.
- Test with hython **launched from PowerShell** (Git Bash's HOME makes Houdini use a wrong prefs dir);
  Qt UIs with `QT_QPA_PLATFORM=offscreen` + `QWidget.grab()`. Example: `hython -c "import sys; sys.path.insert(0, r'<pkg>/scripts/python'); import mke_project; ..."`.
- Project data travels with the project in `<project>/PIPELINE/` (project.json, queue.json, time_log.json, notes.json, cache_state.json).
- Paths use forward slashes (`mke_project._slash`).
