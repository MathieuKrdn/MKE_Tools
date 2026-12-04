"""MKE ROP Video Output (COP HDA MKE::rop_video::1.0): a Copernicus ROP Image Output that can also write
<name>.mp4 (H.264) and/or <name>.mov (ProRes 422 HQ) next to the frames.

Each format has its own toggle. Render to Disk ends with the videos (post-render script of the inner ROP);
the Deadline buttons queue a video job that waits for every chunk of the render. Frame rate = $FPS.
EXR frames get the session's OCIO display/view (the viewer's ACES 2.0 SDR Rec.709) first.
The encode itself is mke_video_encode.py (no hou), run with Houdini's python.
Rebuild the HDA from an Indie session: mke_video.build().
"""
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile

import hou

TYPE_NAME = "MKE::rop_video::1.0"
LABEL = "MKE ROP Video Output"
HDA_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "otls", "cop_MKE.rop_video.1.0.hda").replace("\\", "/")
ENCODE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mke_video_encode.py").replace("\\", "/")
# farm renders (hython, no UI) skip it before importing: the dependent Deadline video job encodes them
POSTRENDER = 'if hou.isUIAvailable():\n    __import__("mke_video").after_render(hou.pwd())'


def _hda(rop):
    parent = rop.parent()
    return parent if parent is not None and parent.type().name() == TYPE_NAME else None


def formats(rop):
    """Video formats the HDA holding `rop` asks for: subset of ['mp4', 'mov']."""
    hda = _hda(rop)
    if hda is None:
        return []
    return [ext for ext, parm in (("mp4", "make_mp4"), ("mov", "make_prores")) if hda.evalParm(parm)]


def is_auto(rop):
    return bool(formats(rop))


# ---------------------------------------------------------------- what to encode

def sequence(rop):
    """(printf pattern, start, end) of the frames `rop` writes."""
    import mke_deadline
    start, end = mke_deadline.frame_range(rop)
    if end <= start:
        raise RuntimeError("The ROP writes a single frame: set a frame range to make a video.")
    parm = rop.parm("copoutput")
    a, b = parm.evalAtFrame(start).replace("\\", "/"), parm.evalAtFrame(start + 1).replace("\\", "/")
    # the frame number is the digit run that differs between two consecutive frames
    for m in re.finditer(r"\d+", a):
        if len(a) == len(b) and b[:m.start()] == a[:m.start()] and b[m.start():m.end()] != m.group():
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


def arguments(rop):
    pattern, start, end = sequence(rop)
    hfs = _long_path(hou.getenv("HFS"))
    display, view = ocio_display()
    ocio = _long_path(os.environ.get("OCIO") or hou.Color.ocio_configPath())
    return [pattern, str(start), str(end), f"{hou.fps():g}", ffmpeg(), f"{hfs}/bin/hoiiotool.exe", ocio, display, view,
            ",".join(formats(rop))]


def log_path(pattern):
    import mke_video_encode
    return mke_video_encode.video_base(pattern) + "_video.log"


# ---------------------------------------------------------------- local

def encode_local(rop):
    """Start the encode in the background; Houdini stays usable. Returns the arguments."""
    args = arguments(rop)
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen([python(), ENCODE_SCRIPT, *args, log_path(args[0])], creationflags=flags, close_fds=True)
    return args


def _message(args):
    names = " + ".join({"mp4": "MP4 (H.264)", "mov": "MOV (ProRes 422 HQ)"}[f] for f in args[9].split(","))
    return f"Encoding {names} in the background, {args[3]} fps, OCIO {args[8]}  (log: {log_path(args[0])})"


def after_render(rop):
    """Post-render script of the inner ROP."""
    if not hou.isUIAvailable() or not is_auto(rop):
        return
    try:
        hou.ui.setStatusMessage(_message(encode_local(rop)))
    except Exception as error:
        hou.ui.setStatusMessage(f"Video not encoded: {error}", severity=hou.severityType.Warning)


def encode_button(hda):
    rop = hda.node("render")
    if not is_auto(rop):
        hou.ui.displayMessage("Turn on MP4 and/or ProRes first.")
        return
    try:
        hou.ui.displayMessage(_message(encode_local(rop)).replace("  (", "\n\n("))
    except Exception as error:
        hou.ui.displayMessage(f"Could not encode: {error}", severity=hou.severityType.Error)


# ---------------------------------------------------------------- Deadline

def submit_after(rop, render, info=None):
    """Queue a video job that waits for the Deadline job `render` (every chunk). Runs on the workstation (ffmpeg)."""
    import mke_deadline
    args = arguments(rop)
    log = log_path(args[0])
    job = {
        "Plugin": "CommandLine",
        "Name": f"{render['name']}  [video]",
        "BatchName": f"{info['name'] if info else 'NO_PROJECT'}  {datetime.date.today():%d/%m}",
        "Comment": f"{args[9]} of {rop.path()}",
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
    entry = {"id": job_id, "name": job["Name"], "node": rop.path(), "hip": render["hip"], "frames": [0, 0],
             "log": log, "output": "", "submitted": datetime.datetime.now().isoformat(timespec="seconds"),
             "scheduled": None, "deps": [render["id"]]}
    if info:
        mke_deadline.write_queue(info, mke_deadline.read_queue(info) + [entry])
    return entry


# ---------------------------------------------------------------- HDA

def _button(name, label, script, join=False):
    t = hou.ButtonParmTemplate(name, label, script_callback=script, script_callback_language=hou.scriptLanguage.Python)
    if join:
        t.setJoinWithNext(True)
    return t


def _interface():
    g = hou.ParmTemplateGroup()
    rop = 'kwargs["node"].node("render")'
    g.append(_button("execute", "Render to Disk", f'{rop}.parm("execute").pressButton()', join=True))
    g.append(_button("deadline_now", "Deadline: Now", f'__import__("mke_deadline").submit_now({rop})', join=True))
    g.append(_button("deadline_tonight", "Deadline: Tonight", f'__import__("mke_deadline").submit_tonight({rop})'))
    g.append(hou.MenuParmTemplate("trange", "Valid Frame Range", ("off", "normal", "on"),
                                  ("Render Current Frame", "Render Frame Range", "Render Frame Range Only (Strict)"),
                                  default_value=1))
    f = hou.FloatParmTemplate("f", "Start/End/Inc", 3, default_value=(1, 240, 1),
                              naming_scheme=hou.parmNamingScheme.Base1)  # f1 f2 f3, like ROPs
    f.setDefaultExpression(("$FSTART", "$FEND", "1"))
    f.setDefaultExpressionLanguage((hou.scriptLanguage.Hscript,) * 3)
    f.setConditional(hou.parmCondType.DisableWhen, "{ trange == off }")
    g.append(f)
    g.append(hou.StringParmTemplate("copoutput", "Output Picture", 1, default_value=("$HIP/comp/$OS/$OS.$F4.exr",),
                                    string_type=hou.stringParmType.FileReference,
                                    file_type=hou.fileType.Image))
    g.append(hou.SeparatorParmTemplate("sep_video"))
    g.append(hou.LabelParmTemplate("video_label", "Video", column_labels=("Videos next to the frames, at $FPS, "
                                                                           "through the viewer's OCIO view",)))
    g.append(hou.ToggleParmTemplate("make_mp4", "MP4 (H.264)", default_value=True))
    g.append(hou.ToggleParmTemplate("make_prores", "MOV (ProRes 422 HQ)", default_value=True))
    g.append(_button("encode_now", "Encode Videos from Existing Frames", 'import mke_video; mke_video.encode_button(kwargs["node"])'))
    return g


def build(path=HDA_FILE):
    """Create the HDA from scratch and save it to MKE_Tools/otls (Indie or Commercial session only)."""
    if hou.licenseCategory() not in (hou.licenseCategoryType.Indie, hou.licenseCategoryType.Commercial):
        raise hou.Error(f"Build {LABEL} from an Indie session, not {hou.licenseCategory()}")
    net = hou.node("/img").createNode("copnet", "mke_rop_video_build")
    sub = net.createNode("subnet", "rop_video")
    sub.parm("inputs").set(1)
    sub.parm("inputlabel1").set("C")
    sub.parm("inputtype1").set("vector4")
    sub.parm("outputs").set(1)
    sub.parm("outputlabel1").set("C")
    sub.parm("outputtype1").set("vector4")
    g = _interface()
    for t in sub.parmTemplateGroup().entries():
        t.hide(True)
        g.append(t)
    sub.setParmTemplateGroup(g)

    rop = sub.createNode("rop_image", "render")
    rop.setInput(0, sub.node("inputs"))
    sub.node("outputs").setInput(0, sub.node("inputs"))  # pass-through, so the node can sit mid-chain
    rop.parm("trange").setExpression('ch("../trange")')
    for i in "123":
        rop.parm("f" + i).setExpression(f'ch("../f{i}")')
    rop.parm("copoutput").setExpression('chs("../copoutput")')
    rop.parm("mkpath").set(1)
    rop.parm("tpostrender").set(1)
    rop.parm("lpostrender").set("python")
    rop.parm("postrender").set(POSTRENDER)
    rop.setPosition(sub.node("inputs").position() + hou.Vector2(2, -1.5))
    sub.node("outputs").setPosition(sub.node("inputs").position() + hou.Vector2(0, -3))

    hda = sub.createDigitalAsset(name=TYPE_NAME, hda_file_name=path, description=LABEL,
                                 min_num_inputs=1, max_num_inputs=1)
    d = hda.type().definition()
    d.setParmTemplateGroup(g)
    d.setIcon("COP_rop_image")
    d.addSection("Tools.shelf", _shelf_tool())
    d.setExtraFileOption("UnlockOnCreate", False)
    d.save(path, hda)
    net.destroy()
    return path


def _shelf_tool():
    return """<?xml version="1.0" encoding="UTF-8"?>
<shelfDocument>
  <tool name="$HDA_DEFAULT_TOOL" label="$HDA_LABEL" icon="$HDA_ICON">
    <toolMenuContext name="viewer"><contextNetType>COP</contextNetType></toolMenuContext>
    <toolMenuContext name="network"><contextOpType>$HDA_TABLE_AND_NAME</contextOpType></toolMenuContext>
    <toolSubmenu>Output</toolSubmenu>
    <toolSubmenu>MKE</toolSubmenu>
    <script scriptType="python"><![CDATA[import coptoolutils
coptoolutils.genericTool(kwargs, '$HDA_NAME')]]></script>
  </tool>
</shelfDocument>
"""
