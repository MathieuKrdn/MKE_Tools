"""Videos from a Copernicus ROP Image Output: <name>.mp4 (H.264) + <name>.mov (ProRes 422 HQ) next to the frames.

Right-click a ROP Image Output:
  - "Video: encode MP4 + MOV"            encodes the frames already on disk (background process).
  - "Video: auto-encode after render"    puts a post-render script on the ROP, so every local render ends with
                                         the videos; "Deadline: cache now/tonight" then also queues a video job that
                                         waits for the whole render (all chunks).
Frame rate = $FPS. EXR frames get the session's OCIO display/view (the viewer's ACES 2.0 SDR Rec.709) first.
The encode itself is mke_video_encode.py (no hou), run with Houdini's python.
"""
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile

import hou

ENCODE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mke_video_encode.py").replace("\\", "/")
# farm renders (hython, no UI) skip it before importing: the dependent Deadline video job encodes them
POSTRENDER = 'if hou.isUIAvailable():\n    __import__("mke_video").after_render(hou.pwd())'


def is_image_rop(node):
    return node is not None and node.type().name() == "rop_image"


def is_auto(node):
    return is_image_rop(node) and node.evalParm("tpostrender") == 1 and "mke_video" in node.evalParm("postrender")


def set_auto(node, on):
    if on:
        old = node.evalParm("postrender")
        if old.strip() and "mke_video" not in old:
            if hou.ui.displayMessage(f"The ROP already has a post-render script:\n\n{old}\n\nReplace it?",
                                     buttons=("Replace", "Cancel"), close_choice=1) != 0:
                return
        node.parm("postrender").set(POSTRENDER)
        node.parm("lpostrender").set("python")
    node.parm("tpostrender").set(on)


# ---------------------------------------------------------------- what to encode

def sequence(node):
    """(printf pattern, start, end) of the frames `node` writes."""
    import mke_deadline
    start, end = mke_deadline.frame_range(node)
    if end <= start:
        raise RuntimeError("The ROP writes a single frame: set a frame range to make a video.")
    parm = node.parm("copoutput")
    a, b = parm.evalAtFrame(start).replace("\\", "/"), parm.evalAtFrame(start + 1).replace("\\", "/")
    # the frame number is the digit run that differs between two consecutive frames
    for m in re.finditer(r"\d+", a):
        if b[:m.start()] == a[:m.start()] and b[m.start():m.end()] != m.group() and len(a) == len(b):
            return a[:m.start()] + f"%0{len(m.group())}d" + a[m.end():], start, end
    raise RuntimeError(f"No frame number in the output path:\n{parm.unexpandedString()}")


def _long_path(path):
    import mke_deadline
    return mke_deadline._long_path(path).replace("\\", "/")


def ffmpeg():
    found = shutil.which("ffmpeg")  # system ffmpeg (winget): Houdini's hffmpeg has neither x264 nor ProRes
    if not found:
        raise RuntimeError("ffmpeg not found on PATH (install it with: winget install Gyan.FFmpeg).")
    return found.replace("\\", "/")


def python():
    hfs = _long_path(hou.getenv("HFS"))
    exe = "python.exe" if sys.platform == "win32" else "bin/python3"
    return f"{hfs}/python{sys.version_info.major}{sys.version_info.minor}/{exe}"


def ocio_display():
    display = hou.Color.ocio_defaultDisplay()
    view = hou.Color.ocio_defaultView() or hou.Color.ocio_views(display)[0]
    return display, view


def arguments(node):
    pattern, start, end = sequence(node)
    hfs = _long_path(hou.getenv("HFS"))
    display, view = ocio_display()
    ocio = _long_path(os.environ.get("OCIO") or hou.Color.ocio_configPath())
    return [pattern, str(start), str(end), f"{hou.fps():g}", ffmpeg(), f"{hfs}/bin/hoiiotool.exe", ocio, display, view]


def log_path(pattern):
    import mke_video_encode
    return mke_video_encode.video_base(pattern) + "_video.log"


# ---------------------------------------------------------------- local

def encode_local(node, quiet=False):
    """Start the encode in the background; Houdini stays usable."""
    args = arguments(node)
    log = log_path(args[0])
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen([python(), ENCODE_SCRIPT, *args, log], creationflags=flags, close_fds=True)
    if not quiet:
        import mke_video_encode
        base = mke_video_encode.video_base(args[0])
        hou.ui.setStatusMessage(f"Encoding {os.path.basename(base)}.mp4 + .mov in the background (log: {log})")
    return args


def after_render(node):
    """Post-render script. Farm renders (no UI) are encoded by the dependent Deadline job instead."""
    if not hou.isUIAvailable():
        return
    try:
        encode_local(node)
    except Exception as error:
        hou.ui.setStatusMessage(f"Video not encoded: {error}", severity=hou.severityType.Warning)


def encode_from_menu(node):
    try:
        args = encode_local(node, quiet=True)
    except Exception as error:
        hou.ui.displayMessage(f"Could not encode: {error}", severity=hou.severityType.Error)
        return
    hou.ui.displayMessage(f"Encoding in the background:\n{os.path.dirname(args[0])}\n\n"
                          f"MP4 (H.264) + MOV (ProRes 422 HQ), {args[3]} fps, OCIO {args[7]} / {args[8]}.")


# ---------------------------------------------------------------- Deadline

def submit_after(node, render, info=None):
    """Queue a video job that waits for the Deadline job `render` (every chunk). Runs on the workstation (ffmpeg)."""
    import mke_deadline
    args = arguments(node)
    log = log_path(args[0])
    job = {
        "Plugin": "CommandLine",
        "Name": f"{render['name']}  [video]",
        "BatchName": f"{info['name'] if info else 'NO_PROJECT'}  {datetime.date.today():%d/%m}",
        "Comment": f"MP4 + MOV of {node.path()}",
        "Pool": "houdini" if "houdini" in mke_deadline.pools() else "none", "Priority": 100,
        "Frames": "0", "ChunkSize": 1,
        "Whitelist": mke_deadline.WORKSTATION,
        "JobDependencies": render["id"],
        "OutputDirectory0": os.path.dirname(args[0]),
    }
    if mke_deadline.ocio_env():
        job["EnvironmentKeyValue0"] = mke_deadline.ocio_env()
    plugin = {
        "Executable": python(),
        "Arguments": subprocess.list2cmdline([ENCODE_SCRIPT, *args, log]),
        "StartupDirectory": os.path.dirname(args[0]),
        "Shell": "default", "ShellExecute": "False",
    }
    folder = tempfile.mkdtemp(prefix="mke_video_")
    files = []
    for kind, data in (("job", job), ("plugin", plugin)):
        path = os.path.join(folder, f"{kind}_info.job")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(f"{k}={v}" for k, v in data.items()) + "\n")
        files.append(path)
    output = mke_deadline.run(*files)
    shutil.rmtree(folder, ignore_errors=True)
    job_id = mke_deadline._parse(output).get("JobID")
    if not job_id:
        raise RuntimeError(f"Deadline rejected the video job:\n{output.strip()[-600:]}")
    entry = {"id": job_id, "name": job["Name"], "node": node.path(), "hip": render["hip"], "frames": [0, 0],
             "log": log, "output": "", "submitted": datetime.datetime.now().isoformat(timespec="seconds"),
             "scheduled": None, "deps": [render["id"]]}
    if info:
        mke_deadline.write_queue(info, mke_deadline.read_queue(info) + [entry])
    return entry
