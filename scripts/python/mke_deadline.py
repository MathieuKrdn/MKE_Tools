"""Night queue on Deadline: send File Caches / ROPs as Deadline jobs (now or tonight), chained by node connections.

Jobs use Deadline's CommandLine plugin running this Houdini's hython on mke_deadline_cook.py, so they do not
depend on which Houdini versions the Deadline Houdini plugin knows. Submitted jobs are remembered per project
in PIPELINE/queue.json; their live state comes from deadlinecommand.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import hou

import mke_project

QUEUE_FILE = "PIPELINE/queue.json"
LOG_DIR = "PIPELINE/deadline_logs"
COOK_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mke_deadline_cook.py").replace("\\", "/")
DONE = ("Completed", "Failed")
NIGHT_DEFAULT = "20:00"
CHUNK_SIZE = 10  # frames per task when a cache is split across workers (each task reloads the scene)
WORKSTATION = "MK_WORKSTATION"
SHARED_DRIVES = ("D:", "W:", "S:", "M:")  # drives the second worker can read
NODE_HOUDINI = "22.0.429"
import mke_farmsync  # the node loads what mke_farmsync mirrors to S:/_FARM before each submission
NODE_HDA_LIBRARIES = ("Houdini 22.0.429", "SideFXLabs22.0") + tuple(src for src, _ in mke_farmsync.MIRRORS.values())


# ---------------------------------------------------------------- deadlinecommand

def deadline_command():
    found = shutil.which("deadlinecommand")
    if found:
        return found
    folder = os.environ.get("DEADLINE_PATH", r"C:\Program Files\Thinkbox\Deadline10\bin")
    path = os.path.join(folder, "deadlinecommand.exe" if sys.platform == "win32" else "deadlinecommand")
    return path if os.path.isfile(path) else None


def run(*args, timeout=60):
    exe = deadline_command()
    if not exe:
        raise RuntimeError("deadlinecommand not found: Deadline is not installed on this machine.")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    result = subprocess.run([exe, *map(str, args)], capture_output=True, encoding="utf-8", errors="replace",
                            timeout=timeout, creationflags=flags)  # deadlinecommand speaks UTF-8, not the Windows codepage
    return result.stdout


def _parse(text):
    data = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data.setdefault(key.strip(), value.strip())
    return data


def pools():
    try:
        return [p.strip() for p in run("-Pools").splitlines() if p.strip()]
    except Exception:
        return []


# ---------------------------------------------------------------- what can be sent

def is_filecache(node):
    return node.type().nameComponents()[2] == "filecache"


def is_top(node):
    """A TOP network, or a node driving one (ML Train Gaussian Splats): cooked whole, on the GPU workstation."""
    return node.parm("targettopnetwork") is not None or node.childTypeCategory() == hou.topNodeTypeCategory()


def can_submit(node):
    # RopNode also covers output nodes living inside other networks, e.g. Copernicus "ROP Image Output" in a copnet
    return node is not None and (is_filecache(node) or is_top(node) or isinstance(node, hou.RopNode)
                                 or node.type().category() == hou.ropNodeTypeCategory())


def frame_range(node):
    if is_top(node):  # one task: the TOP network handles its own work items
        return int(hou.frame()), int(hou.frame())
    if node.parm("trange") is not None and node.evalParm("trange") == 0:
        return int(hou.frame()), int(hou.frame())
    if node.parm("f1") is not None:
        return int(node.evalParm("f1")), int(node.evalParm("f2"))
    start, end = hou.playbar.playbackRange()
    return int(start), int(end)


def output_dir(node):
    """Folder the job writes to (used to measure progress by counting written frames)."""
    if node.parm("filemethod") is not None and node.evalParm("filemethod") == 1:  # File Cache in explicit file mode
        return os.path.dirname(node.parm("file").evalAsString()).replace("\\", "/")
    for name in ("cachedir", "sopoutput", "lopoutput", "copoutput", "vm_picture", "picture"):
        parm = node.parm(name)
        if parm is not None:
            value = parm.evalAsString()
            return (value if name == "cachedir" else os.path.dirname(value)).replace("\\", "/")
    return ""


def _upstream(node):
    """`node` and everything it pulls from (wires and node references), stopping at caches that read from disk."""
    seen, stack = {}, [node]
    while stack:
        current = stack.pop()
        if current.path() in seen:
            continue
        seen[current.path()] = current
        if current is not node and current.parm("loadfromdisk") is not None and current.evalParm("loadfromdisk"):
            continue
        stack.extend(n for n in list(current.inputs()) + list(current.references()) if n is not None)
    return list(seen.values())


def is_simulation(node):
    """True if cooking `node` runs a solver (DOPs, or a Copernicus block with Simulate on): its frames depend on
    each other, so they cannot be split."""
    dop = hou.dopNodeTypeCategory()

    def solves(n):
        return n.type().category() == dop or (n.parm("simulate") is not None and n.evalParm("simulate") == 1)

    for current in _upstream(node):
        if solves(current) or current.childTypeCategory() == dop:
            return True
        if current.isNetwork() and any(solves(c) for c in current.allSubChildren()):
            return True
    return False


def runs_on_node(node, hip):
    """The second worker only has this Houdini build, the shared drives, and the HDAs mirrored by mke_farmsync."""
    upstream = _upstream(node)
    paths = [hip, output_dir(node)] + _files_read(upstream)
    if any(p[:2].upper() not in SHARED_DRIVES for p in paths):
        return False
    if hou.applicationVersionString() != NODE_HOUDINI:
        return False
    for current in upstream:
        definition = current.type().definition()
        library = definition.libraryFilePath().replace("\\", "/") if definition else ""
        if library and library != "Embedded" and not library.startswith(hou.getenv("HFS")) \
                and not any(ok in library for ok in NODE_HDA_LIBRARIES):
            return False
    return True


def _files_read(nodes):
    """Absolute paths on a drive letter that `nodes` read (e.g. the EXRs of a Copernicus comp), Houdini's own files excluded."""
    scope = {n.path() for n in nodes}
    hfs = _long_path(hou.getenv("HFS") or "").replace("\\", "/").lower()
    found = []
    for parm, _ in hou.fileReferences():
        if parm is None or parm.node().path() not in scope or parm.node().isBypassed():
            continue
        path = parm.evalAsString().replace("\\", "/")
        if len(path) > 2 and path[1] == ":" and not path.lower().startswith(hfs):
            found.append(path)
    return found


def display_name(node):
    if node.parent() is not None and node.parent().type().name() == "MKE::rop_video::1.0":
        node = node.parent()  # the ROP inside MKE ROP Video Output is always called 'render'
    name =node.evalParm("basename") if is_filecache(node) and node.parm("basename") else node.name()
    if node.parm("enableversion") is not None and node.evalParm("enableversion"):
        name += f"  v{node.evalParm('version')}"
    return name


# ---------------------------------------------------------------- queue file (per project)

def project_for_scene():
    return None if hou.hipFile.isNewFile() else mke_project.find_project(os.path.dirname(hou.hipFile.path()))


def read_queue(info):
    try:
        with open(os.path.join(info["root"], QUEUE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def write_queue(info, entries):
    path = os.path.join(info["root"], QUEUE_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def forget(info, job_id):
    write_queue(info, [e for e in read_queue(info) if e["id"] != job_id])


# ---------------------------------------------------------------- night schedule

def night_start(now=None):
    """Next start time for 'tonight' jobs, or None when we are already inside the night (start right away)."""
    now = now or datetime.datetime.now()
    hh, mm = map(int, mke_project.get_pref("night_start", NIGHT_DEFAULT).split(":"))
    start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now >= start or now.hour < 7:
        return None
    return start


# ---------------------------------------------------------------- submission

def upstream_jobs(info, node, hip):
    """Jobs still pending/running in this project for nodes upstream of `node` in the same scene: they become dependencies."""
    ancestors = {n.path() for n in node.inputAncestors()}
    live = {j["id"]: j for j in job_states(info)}
    return [e["id"] for e in read_queue(info)
            if e["node"] in ancestors and e["hip"] == hip and live.get(e["id"], {}).get("Status") not in DONE + (None,)]


def _long_path(path):
    """$HFS can be an 8.3 path (C:/PROGRA~1/...): short names are per machine, the worker needs the real one."""
    if sys.platform != "win32":
        return path
    import ctypes
    buffer = ctypes.create_unicode_buffer(1024)
    return buffer.value if ctypes.windll.kernel32.GetLongPathNameW(path, buffer, 1024) else path


def ocio_env():
    """Job environment line giving the worker this session's OCIO config (ACEScg rendering space), or ''."""
    ocio = os.environ.get("OCIO")
    return f"OCIO={_long_path(ocio)}".replace("\\", "/") if ocio else ""


def submit(node, tonight=False, priority=100, pool=None, dependencies=None, info=None):
    """Send `node` to Deadline. The scene must be saved: the job renders the .hip as it is on disk."""
    hip = hou.hipFile.path()
    mke_farmsync.sync_for_submit()
    info = info or project_for_scene()
    start, end = frame_range(node)
    when = night_start() if tonight else None
    deps = dependencies if dependencies is not None else (upstream_jobs(info, node, hip) if info else [])
    portable = not is_top(node) and runs_on_node(node, hip)
    split = portable and not is_simulation(node)
    # both workers serve pool "houdini" first; a "none" job waits behind every houdini job (Karma renders)
    pool = pool or ("houdini" if "houdini" in pools() else "none")
    project = info["name"] if info else "NO_PROJECT"
    name = display_name(node)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_root = os.path.join(info["root"], LOG_DIR) if info else os.path.join(os.path.dirname(hip), "deadline_logs")
    log = os.path.join(log_root, f"{stamp}_{node.name()}.log").replace("\\", "/")
    # the worker has no MKE_Tools: the cook script travels next to the scene, on a drive it can read
    cook_script = f"{os.path.dirname(hip)}/.mke_deadline_cook.py"
    shutil.copyfile(COOK_SCRIPT, cook_script)
    hython = os.path.join(_long_path(hou.getenv("HFS")), "bin", "hython.exe" if sys.platform == "win32" else "hython").replace("\\", "/")

    job = {
        "Plugin": "CommandLine",
        "Name": f"[{project}] {name}",
        "BatchName": f"{project}  {datetime.date.today():%d/%m}",
        "Comment": f"{os.path.basename(hip)}  {node.path()}",
        "Pool": pool, "Priority": priority,
        "Frames": f"{start}-{end}",
        "ChunkSize": CHUNK_SIZE if split else end - start + 1,  # one task: simulations must cook in order
        "ExtraInfo0": node.path(), "ExtraInfo1": hip, "ExtraInfo2": info["root"] if info else "",
        "OutputDirectory0": output_dir(node),
    }
    if ocio_env():
        job["EnvironmentKeyValue0"] = ocio_env()
    if not portable:
        job["Whitelist"] = WORKSTATION
    if deps:
        job["JobDependencies"] = ",".join(deps)
    if when:
        job["ScheduledType"] = "Once"
        job["ScheduledStartDateTime"] = when.strftime("%d/%m/%Y %H:%M")
    plugin = {
        "Executable": hython,
        "Arguments": f'"{cook_script}" "{hip}" "{node.path()}" <STARTFRAME> <ENDFRAME> "{log}"' + (" split" if split else ""),
        "StartupDirectory": os.path.dirname(hip),
        "Shell": "default", "ShellExecute": "False",
    }
    folder = tempfile.mkdtemp(prefix="mke_deadline_")
    files = []
    for kind, data in (("job", job), ("plugin", plugin)):
        path = os.path.join(folder, f"{kind}_info.job")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(f"{k}={v}" for k, v in data.items()) + "\n")
        files.append(path)
    output = run(*files)
    shutil.rmtree(folder, ignore_errors=True)
    job_id = _parse(output).get("JobID")
    if not job_id:
        raise RuntimeError(f"Deadline rejected the job:\n{output.strip()[-600:]}")
    entry = {"id": job_id, "name": name, "node": node.path(), "hip": hip, "frames": [start, end], "log": log,
             "output": output_dir(node), "submitted": datetime.datetime.now().isoformat(timespec="seconds"),
             "scheduled": when.isoformat(timespec="minutes") if when else None, "deps": deps}
    if info:
        write_queue(info, read_queue(info) + [entry])
    import mke_video
    if mke_video.is_auto(node):  # ROP Image Output with auto-encode: MP4 + MOV once every chunk is done
        try:
            mke_video.submit_after(node, entry, info)
        except Exception as error:
            print(f"video job not sent: {error}")
    if split:  # no single task sees the whole cache: fingerprint it now, from the saved scene the job will cook
        try:
            import mke_cachestate
            mke_cachestate.record(node)
        except Exception as error:
            print(f"cache fingerprint not saved: {error}")
    return entry


# ---------------------------------------------------------------- live state

def job_states(info):
    """deadlinecommand -GetJob for every job of the project's queue, merged with what we stored."""
    states = []
    for entry in read_queue(info):
        try:
            data = _parse(run("-GetJob", entry["id"], timeout=20))
        except Exception:
            data = {}
        states.append({**entry, **data})
    return states


def written_frames(entry):
    folder = entry.get("output")
    if not folder or not os.path.isdir(folder):
        return 0
    return sum(1 for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f)))


def describe(job, now=None):
    """(group, label, color, percent, time text) shown in the queue tab."""
    now = now or datetime.datetime.now()
    status = job.get("Status")
    start, end = job["frames"]
    total = end - start + 1
    percent = 100 if status == "Completed" else min(99, int(100 * written_frames(job) / max(total, 1)))
    started = _date(job.get("StartedDateTimeString"))
    finished = _date(job.get("CompletedDateTimeString"))
    if status is None:
        return "Finished", "Not found in Deadline", "#8a8a8a", 0, "job deleted from Deadline?"
    if status == "Failed" or (status == "Active" and int(job.get("FailedChunks", 0) or 0)):
        return "Finished", "Error", "#d0603f", percent, _last_error(job)
    if status == "Completed":
        took = _duration(finished - started) if started and finished else ""
        return "Finished", "Finished", "#4caf61", 100, took
    if status == "Suspended":
        return "Waiting", "Suspended", "#8a8a8a", percent, ""
    if int(job.get("RenderingChunks", 0) or 0):
        elapsed = now - started if started else None
        eta = ""
        if elapsed and 0 < percent < 100:
            eta = f"  ·  ~{_duration(elapsed * (100 - percent) / percent)}"
        return "Running", "Cooking", "#4f86c6", percent, (_duration(elapsed) if elapsed else "") + eta
    if job.get("scheduled") and datetime.datetime.fromisoformat(job["scheduled"]) > now:
        return "Tonight", f"Scheduled {job['scheduled'][11:16]}", "#b08cd8", 0, _waiting(job)
    if status == "Pending":
        return "Waiting", "Waiting for another job", "#b08cd8", 0, _waiting(job)
    return "Waiting", "Queued", "#8a8a8a", 0, _waiting(job)


def _waiting(job):
    deps = job.get("deps") or []
    return f"after {len(deps)} job(s)" if deps else ""


def _date(text):
    if not text or text.startswith("01/01/0001"):
        return None
    try:
        return datetime.datetime.strptime(text, "%m/%d/%Y %H:%M:%S")
    except ValueError:
        return None


def _duration(delta):
    minutes = int(delta.total_seconds()) // 60
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def _last_error(job):
    try:
        with open(job["log"], encoding="utf-8", errors="replace") as f:
            lines = [l.strip() for l in f if l.strip()]
        errors = [l for l in lines if "ERROR" in l or "Error" in l or "error" in l]
        return (errors or lines or ["see the log"])[-1][:160]
    except OSError:
        return "see the log in Deadline Monitor"


def start_now(job):
    """Drop the 'tonight' schedule and let the job start as soon as the worker is free (dependencies still apply)."""
    run("-SetJobSetting", job["id"], "ScheduledType", "None")
    if not job.get("deps"):
        run("-ReleasePendingJob", job["id"])
    job["scheduled"] = None
    return job


def action(verb, job_id):
    """suspend / resume / requeue a job."""
    return run({"suspend": "-SuspendJob", "resume": "-ResumeJob", "requeue": "-RequeueJob"}[verb], job_id)


# ---------------------------------------------------------------- node right-click menu

def submit_now(node):
    submit_from_menu(node, tonight=False)


def submit_tonight(node):
    submit_from_menu(node, tonight=True)


def submit_from_menu(node, tonight):
    if not can_submit(node):
        return
    if hou.hipFile.isNewFile():
        hou.ui.displayMessage("Save the scene first: Deadline cooks the .hip as it is on disk.",
                              severity=hou.severityType.Warning)
        return
    if hou.hipFile.hasUnsavedChanges():
        if hou.ui.displayMessage("The scene has unsaved changes. Deadline cooks the file on disk.",
                                 buttons=("Save and send", "Cancel"), default_choice=0, close_choice=1) != 0:
            return
        hou.hipFile.save()
    import mke_check
    if not mke_check.report(mke_check.check([node]), title=f"Before sending {node.name()} to Deadline"):
        return
    try:
        entry = submit(node, tonight=tonight)
    except Exception as error:
        hou.ui.displayMessage(f"Could not send to Deadline: {error}", severity=hou.severityType.Error)
        return
    when = f"tonight at {entry['scheduled'][11:16]}" if entry["scheduled"] else "as soon as the worker is free"
    deps = f"\nIt will wait for {len(entry['deps'])} upstream job(s)." if entry["deps"] else ""
    choice = hou.ui.displayMessage(
        f"\"{entry['name']}\" sent to Deadline, cooking {when}.{deps}\n\n"
        "The job reads the scene as it is saved. To keep working without changing it, "
        "move to a new version.", buttons=("Save Up now", "Stay on this version"),
        default_choice=0, close_choice=1)
    if choice == 0:
        import saveUp
        saveUp.saveUp()
