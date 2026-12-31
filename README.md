# MKE Tools

Houdini pipeline package for freelance VFX work: projects and scene versions, autosave, dailies,
Discord notifications, Deadline night queue and Karma farm renders, HDRI library.

Requires **Houdini 22.0.429** (also loads in 21.0.596), **Indie** license. Never open or save the MKE HDAs
from an Apprentice/Education session: files saved there can't come back to Indie.

## Install

1. Clone into `Documents/houdini22.0/packages/MKE_Tools` (branch `h22-qt6`).
2. Put the package file **next to** the folder, as `packages/MKE_Tools.json`:
   ```json
   {
     "load_package_once": true,
     "name": "MKE_Tools",
     "env": [
       {"MKETOOLS_DIR": "$HOUDINI_PACKAGE_PATH/MKE_Tools",
        "HOUDINI_TOOLBAR_PATH": "$HOUDINI_TOOLBAR_PATH;$MKETOOLS_DIR/toolbar",
        "HOUDINI_PATH": "$HOUDINI_PATH;$MKETOOLS_DIR;&"},
       {"PYTHONPATH": "$HOUDINI_PATH;$MKETOOLS_DIR/scripts;&"}
     ],
     "path": "$MKETOOLS_DIR"
   }
   ```
3. Restart Houdini. Everything is in the **MK Utils** main menu.

Optional environment variables: `MKE_DISCORD_WEBHOOK` (overrides the webhook stored in the prefs),
`MKE_SERVER_PATH` (warns when a project is not on the server), `DEADLINE_PATH` (if `deadlinecommand` is not on PATH).

## Tools

### Projects dashboard
*MK Utils > Projects*. Opens at startup; can be docked as a pane (*New Pane Tab Type > Misc > MKE Projects*).
- **New project**: creates the folder tree from `config/project_presets.json` (types ASSET, CHARACTER,
  ENVIRONMENT, FX, RND), a starter scene and `PIPELINE/project.json`. An existing folder can be adopted instead.
- **Shot / asset**: adds shots (with frame range) and assets, with their folders.
- Tabs: **Versions** (scene versions with comments, thumbnails and lineage), **Media** (dailies, renders),
  **Notes** (notes and status per shot), **Time** (time spent per project and shot, idle time ignored),
  **Disk** (cache usage), **Queue** (the project's Deadline jobs).
- Opening a scene sets `$JOB` / `$CACHE` from its project and switches Houdini to **Manual** update mode.

### Save Up
*MK Utils > Save Up*. Saves the next version (`name_v012.hip` → `name_v013.hip`) with an optional comment,
shown in the Versions tab.

### Autosave
Every 15 minutes, if the scene has unsaved changes, a copy is written to `<scene folder>/autosave/<name>_autosave.hip`
(one file per version, overwritten each time). The open scene keeps its name and unsaved state.
Opening an autosave points the session at the next free version, so Ctrl+S never overwrites a real version.
Toggle: *Autosave every 15 min* checkbox in the dashboard.

### Daily flipbook
*MK Utils > Daily Flipbook*. Viewport flipbook encoded to mp4 in the project's `_DAILIES` folder, named
`YYMMDD_PROJECT_CONTEXT_description_v012_MK.mp4`. Posted to Discord when notifications are on.

### Playblast and Screenshot
*MK Utils > MKE Playblast / MKE Screenshot*. Small dialogs prefilled from the scene (camera, resolution, range, fps).
Playblast renders the viewport flipbook supersampled (2x by default), burns in scene, camera and focal, frame, date,
artist and custom text, and encodes an H.264 mp4 to `<dailies>/playblast/<hip>_v###.mp4`. Screenshot grabs the
current frame at a chosen width and aspect ratio to `<dailies>/screenshots/<hip>_f####_v###.png` and copies it to
the clipboard. Both show up in the dashboard Media tab; settings are remembered between sessions.

### Discord notifications
*MK Utils > Discord Notifications...*: paste your webhook URL (stored in your Houdini prefs, never in a scene or
in this package) and optionally your Discord user ID for @mentions. Then:
- *MK Utils > Discord: enable on the scene's File Caches*: a message when a cache starts and when it finishes
  (size, duration). New File Cache nodes are hooked automatically.
- Dailies are posted with the video attached (up to Discord's 10 MB limit).
- Farm side: copy `deadline/events/MKEDiscord` into the Deadline repository's `events/` folder and enable it
  (job failed, render finished, morning recap).

### Deadline queue (caches and ROPs)
Right-click a File Cache or a ROP: **Deadline: cache tonight** or **Deadline: cache now**.
This includes Copernicus exports: the **ROP Image Output** node inside a COP network (split in 10-frame chunks,
one task if a block has Simulate on; kept on MK_WORKSTATION if it reads files outside the shared drives).
- Save the scene first: the job cooks the `.hip` as it is on disk.
- Jobs run this Houdini's own hython (Deadline CommandLine plugin), whatever Houdini versions Deadline knows.
- Jobs are chained by node connections: a cache waits for the upstream caches still in the queue.
- Caches with no simulation upstream are split into 10-frame chunks over the workers; simulations run as one task.
- "Tonight" jobs start at 20:00 (pref `night_start`). Follow them in the dashboard **Queue** tab.
- *MK Utils > Check Scene* runs the pre-submit checks on its own.

### MKE Submitter (Karma renders on Deadline)
LOP node **MKE Submitter**: exports the USD, then sends a husk render job (Karma CPU or XPU) to Deadline.
Pool and group are picked from the render delegate when left empty.
- **EXR Compression Preset** (checkbox, on by default) splits each frame into two EXRs:
  - beauty, light AOVs and albedo: half float, DWAA (small, lossy, fine for comp);
  - data AOVs (P, depth, N, motion vectors, Cryptomatte): float32 ZIP, lossless, in
    `<version>/_data/<name>_data.####.exr`.

  Untick it to get a single EXR with Karma's default settings.

### HDRI Browser
*MK Utils > HDRI Browser...* (or the *MKE HDRI* pane). Browses `S:/HDRI` (roots are editable) with thumbnails and
search, plus the Poly Haven catalog (CC0, files downloaded on demand). **Create Dome Light** sets the HDRI on the
selected Dome Light, or creates one in the current LOP network.

### File Cache Manager (separate package)
`packages/FicheCacheManager` with its own `FicheCacheManager.json`. Pane *File Cache Manager*: every File Cache of
the scene with its versions, sizes and paths. Open in Explorer, dive to node, read from disk / cook live,
**Check to recache** (partial, empty or outdated caches), recache here or on Deadline (now / tonight), delete versions.

### Other tools
Megascans Browser (Megascans → Component Builder USD), Material from Texture Folder (Karma MaterialX),
Copernicus Comp from Render (AOV comp, replaces After Effects), Add Post FX to Karma Render Settings,
RAT converter, Lineup, USD dependency checker, end-of-job archive (`mke_archive`).

## Layout

```
MainMenuCommon.xml / OPmenu.xml   MK Utils menu / right-click Deadline entries
scripts/python/                   all the code (mke_project.py = core, projectSetup.py = dashboard)
scripts/456.py, python3.1xlibs/   scene-load and startup hooks
python_panels/                    dockable panes
otls/                             HDAs
deadline/events/MKEDiscord/       Deadline event plugin
config/project_presets.json       project folder templates
```

Project data lives in each project's `PIPELINE/` folder (project.json, queue.json, time_log.json, notes.json),
so it travels with the project. Personal settings are in `mke_projects_prefs.json` in the Houdini prefs folder.
