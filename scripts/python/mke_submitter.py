from ast import arguments
import hou
from hutil.Qt import QtWidgets, QtCore, QtGui
import subprocess
import tempfile
import os
import time
import logging
import re
import mke_utils


LoggingMap = {
    "info": "Info",
    "warning": "Warning",
    "error": "Error",
    "debug": "Debug",
    0: "Info",
    1: "Warning",
    2: "Error",
    3: "Debug"
}
VERSION_REGEX = re.compile(r'v(\d{4})')

scriptDialog = None
ProjectManagementOptions = None
settings = None
shotgunPath = None
startup = None
versionID = None
deadlineJobID = None

logger = logging.getLogger(__name__)

#---------------- DEADLINE SUBMITTER ----------------#
def submitPythonJob(self, hda, jobName, jobOutput="", jobPool="", jobSndPool="", jobGroup="",
                    jobPrio=0, jobTimeOut=0, jobMachineLimit=0, jobFramesPerTask=0, jobComment="", jobBatchName="", frames=0,
                    suspended=False, dependencies=[], jobDependencies=[], environment={},
                    args=[], state="", exr_save_path="", startFrame=0, endFrame=0, IncFrame=1, renderName="", version="", group="", pool="", secondary_pool="", renderEngine=""):
    """
    Function to submit a Python job to Deadline.
    """
    hip_file = hou.hipFile.name()
    hip_name = os.path.splitext(os.path.basename(hip_file))[0]
    pool, group = farm_pool_group(renderEngine, pool, group)
    #Create Job file
    jobInfoFilename = os.path.join(tempfile.gettempdir(), "usd_job_info.job")
    with open(jobInfoFilename, "w", encoding="utf-8") as writer:
        writer.write("Plugin=CommandLine\n")  # husk of this Houdini, run by mke_husk_render.py (no HuskStandalone plugin needed)
        #writer.write("HouVersion={}\n".format(hou.applicationVersionString()[:-4]))
        writer.write("Name={}\n".format("["+hip_name.upper()+"] "+jobName+ "_" + version))
        writer.write("Comment={}\n".format(hip_name+" "+jobName+ "_" + version))
        writer.write("Priority={}\n".format(jobPrio))
        writer.write("MachineLimit={}\n".format(jobMachineLimit))
        writer.write("Pool={}\n".format(pool.strip('"')))
        writer.write("SecondaryPool={}\n".format(secondary_pool.strip('"')))
        writer.write("Group={}\n".format(group.strip('"')))
        writer.write("TaskTimeoutMinutes={}\n".format(jobTimeOut))
        import mke_deadline
        mke_deadline.mke_farmsync.sync_for_submit()  # workers load the tools mirrored on S:/_FARM
        if mke_deadline.ocio_env():  # same colour config (ACEScg) on every worker
            writer.write("EnvironmentKeyValue0={}\n".format(mke_deadline.ocio_env()))
        # picked frames: one per task, a chunk would render everything between its first and last frame
        writer.write("ChunkSize={}\n".format(1 if self.picked_frames else jobFramesPerTask))
        if suspended:
            writer.write("InitialStatus=Suspended\n")  # Use InitialStatus instead of SubmitSuspended
        if exr_save_path:
            writer.write("OutputFilename0={}\n".format(exr_save_path))  # Use OutputFilename0 instead of OutImage
            if self.exr_preset.isChecked():
                writer.write("OutputFilename1={}\n".format(data_output(exr_save_path)))

        #writer.write("RenderEngine={}\n".format(renderEngine))  # Add render engine to environment

        # if a framerange overide is not specified then just grab the nsi file range from the files
        if self.picked_frames:
            FrameList = self.picked_frames
        elif self.IncFrame == 1:
            FrameList = "{0}-{1}".format(self.startFrame, self.endFrame)
        #elif "FML" in hda.name():
            #FrameList = "{0},{1},{2}".format(self.startFrame, self.IncFrame, self.endFrame)
            
        else:
            frames = []
            frames.append(str(self.startFrame))
            i = self.startFrame
            while i < self.endFrame:
                if i % self.IncFrame == 0:
                    frames.append(str(i))
                i += 1
            FrameList = ",".join(frames)

        writer.write("Frames={}\n".format(FrameList))

    # Create plugin info file: Houdini's python runs husk for each task (works whatever Houdini version Deadline knows).
    import sys
    import datetime
    import mke_deadline
    import mke_project
    hfs = hou.getenv("HFS")
    # H21 ships python37/39/311 side by side: take the one this Houdini runs
    python = os.path.join(hfs, "python%d%d" % sys.version_info[:2], "python.exe")
    if not os.path.isfile(python):
        python = os.path.join(hfs, "bin", "hython.exe")
    husk = os.path.join(hfs, "bin", "husk.exe")
    # the second worker has no MKE_Tools: the script travels next to the USD, on a drive it can read
    script = os.path.join(os.path.dirname(self.scene_file), ".mke_husk_render.py")
    import shutil
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mke_husk_render.py"), script)
    renderer = {"0": "BRAY_HdKarma", "cpu": "BRAY_HdKarma", "1": "BRAY_HdKarmaXPU", "xpu": "BRAY_HdKarmaXPU"}.get(
        str(renderEngine).lower(), "BRAY_HdKarma")
    output = self.exr_save_path.replace("####", "$F4")
    if self.exr_preset.isChecked() and apply_exr_preset(self.scene_file):
        output += "," + data_output(output)  # husk: one -o name per render product
    info = mke_project.find_project(os.path.dirname(hou.hipFile.path()))
    log_dir = os.path.join(info["root"], mke_deadline.LOG_DIR) if info else os.path.join(tempfile.gettempdir(), "mke_deadline_logs")
    log = os.path.join(log_dir, datetime.datetime.now().strftime("%Y%m%d_%H%M%S_") + f"{jobName}_{version}.log")
    pluginInfoFilename = os.path.join(tempfile.gettempdir(), "USD_plugin_info.job")
    with open(pluginInfoFilename, "w", encoding="utf-8") as writer:
        # run through cmd: only the plugin's shell mode feeds "Progress: N%" lines to the task progress bar
        writer.write("ShellExecute=True\nShell=cmd\n")
        writer.write("Executable={}\n".format(python.replace("\\", "/")))
        writer.write('Arguments="{}" "{}" "{}" "{}" <STARTFRAME> <ENDFRAME> {} "{}" {} "{}"\n'.format(
            python, script, husk, self.scene_file, int(self.IncFrame or 1), output, renderer, log).replace("\\", "/"))
        writer.write("StartupDirectory={}\n".format(os.path.dirname(self.scene_file).replace("\\", "/")))

    # Copy of the scene next to the USD sent to the farm (mwrite -n: the open scene keeps its own path)
    hip_copy = os.path.splitext(self.scene_file)[0] + os.path.splitext(hou.hipFile.path())[1]
    hou.hscript('mwrite -n "{}"'.format(hip_copy.replace("\\", "/")))

    # Setup the command line arguments.
    arguments = [jobInfoFilename, pluginInfoFilename]

    # Now submit the job.
    deadline_cmd = r"C:\Program Files\Thinkbox\Deadline10\bin\DeadlineCommand.exe"
    results = subprocess.run([deadline_cmd] + arguments, capture_output=True, text=True)
    job_id = mke_deadline._parse(results.stdout).get("JobID")
    if job_id and info:  # show it in the Projects dashboard, File tab
        mke_deadline.write_queue(info, mke_deadline.read_queue(info) + [{
            "id": job_id, "name": f"{jobName}  {version}  (render)", "node": hda.path(), "hip": hou.hipFile.path(),
            "frames": [int(self.startFrame), int(self.endFrame)], "log": log.replace("\\", "/"),
            "output": os.path.dirname(self.exr_save_path).replace("\\", "/"),
            "submitted": datetime.datetime.now().isoformat(timespec="seconds"), "scheduled": None, "deps": []}])
    QtWidgets.QMessageBox.information(None, "Submission Results", results.stdout)
    hda.setColor(hou.Color((0, 1, 0)))  # Set color to green on successful submission
    hda.parm("exportexr").set(exr_save_path)


DWA_LEVEL = 45  # Nuke's default: visually lossless on beauty/light AOVs
AOV_FORMAT = "driver:parameters:aov:husk:format"
EXR_COMPRESSION = "driver:parameters:husk:OpenEXR:compression"


def data_output(path):
    """'.../v0001/name_v0001.$F4.exr' -> '.../v0001/_data/name_v0001_data.$F4.exr' ('_' folders are skipped by mke_comp)."""
    folder, name = os.path.split(path)
    stem, frame_ext = name.split(".", 1)
    return os.path.join(folder, "_data", f"{stem}_data.{frame_ext}")


def apply_exr_preset(usd_path):
    """Split each render product of the exported USD in two EXRs:
    beauty + light AOVs (lpe vars) as half float DWAA, data (P, depth, N, motion, Cryptomatte...: non-lpe vars)
    as float32 ZIP, lossless. Cryptomatte keeps its float channels and manifest metadata (it moves whole to the data EXR).
    Edits the USD in place. Returns True when a data product was added (husk then needs two outputs)."""
    from pxr import Usd, Sdf
    stage = Usd.Stage.Open(usd_path)
    split = False
    for settings in (p for p in stage.Traverse() if p.GetTypeName() == "RenderSettings"):
        products = settings.GetRelationship("products").GetTargets()
        if len(products) != 1:  # ponytail: only the single-product case (Karma Render Settings default) is split
            logger.warning("EXR preset skipped on %s: %d render products", settings.GetPath(), len(products))
            continue
        beauty = stage.GetPrimAtPath(products[0])
        vars_rel = beauty.GetRelationship("orderedVars")
        light, data = [], []
        for path in vars_rel.GetTargets():
            var = stage.GetPrimAtPath(path)
            (light if var.GetAttribute("sourceType").Get() == "lpe" else data).append(var)
        for vars_, to in ((light, _half), (data, _float)):
            for var in vars_:
                attr = var.GetAttribute(AOV_FORMAT)
                if attr and attr.Get():
                    attr.Set(to(attr.Get()))
        beauty.CreateAttribute(EXR_COMPRESSION, Sdf.ValueTypeNames.String).Set("dwaa" if light else "zip")
        beauty.CreateAttribute("driver:parameters:husk:OpenEXR:dwa_compression", Sdf.ValueTypeNames.Int).Set(DWA_LEVEL)
        if not (light and data):
            continue
        data_prim = stage.DefinePrim(beauty.GetPath().AppendElementString(beauty.GetName() + "_data"), "RenderProduct")
        for attr in beauty.GetAttributes():
            if attr.HasAuthoredValue():
                data_prim.CreateAttribute(attr.GetName(), attr.GetTypeName()).Set(attr.Get())
        data_prim.GetAttribute(EXR_COMPRESSION).Set("zip")
        name = beauty.GetAttribute("productName")
        if name and name.Get():  # local husk renders without -o
            data_prim.GetAttribute("productName").Set(data_output(name.Get()))
        data_prim.CreateRelationship("orderedVars").SetTargets([v.GetPath() for v in data])
        vars_rel.SetTargets([v.GetPath() for v in light])
        settings.GetRelationship("products").SetTargets([beauty.GetPath(), data_prim.GetPath()])
        split = True
    stage.GetRootLayer().Save()
    return split


def _half(fmt):   # husk formats: float/float3/color3f... -> half/half3/color3h
    return fmt.replace("float", "half") if fmt.startswith("float") else fmt[:-1] + "h" if fmt.startswith("color") else fmt


def _float(fmt):
    return fmt.replace("half", "float") if fmt.startswith("half") else fmt[:-1] + "f" if fmt.startswith("color") else fmt


KARMA_GROUPS = {"0": "karma_cpu", "cpu": "karma_cpu", "1": "karma_xpu", "xpu": "karma_xpu"}


def farm_pool_group(renderEngine, pool, group):
    """Karma CPU/XPU: pool 'houdini' and group karma_cpu/karma_xpu (Deadline names),
    unless the Pool/Group fields were filled by hand."""
    karma_group = KARMA_GROUPS.get(str(renderEngine).strip('"').lower())
    if not karma_group:
        return pool, group
    if pool.strip('"').lower() in ("", "none"):
        pool = "houdini"
    if group.strip('"').lower() in ("", "none"):
        group = karma_group
    return pool, group


def parse_frames(text, start, end):
    """'1318, 1336 1353-1355' -> '1318,1336,1353-1355' for Deadline. Every frame must be in the node's range
    (the USD is exported for that range only). Raises ValueError with a readable message."""
    tokens = [t for t in re.split(r"[,;\s]+", text.strip()) if t]
    for token in tokens:
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", token)
        if not match:
            raise ValueError(f"'{token}' is not a frame (use 1318 or 1318-1320).")
        first, last = int(match.group(1)), int(match.group(2) or match.group(1))
        if first > last or first < int(start) or last > int(end):
            raise ValueError(f"'{token}' is outside the node's frame range {int(start)}-{int(end)}.")
    return ",".join(tokens)


#---------------- WINDOW ----------------#
def get_main_window():
    return hou.ui.mainQtWindow()

class DeadlineSubmitUI(QtWidgets.QDialog):
    def __init__(self, parent=None, frame_range="", startFrame="", endFrame="", IncFrame="", scene_file="", exr_save_path="", renderName="", folder_path="", version="", group="", pool="", secondary_pool="", hda="", renderEngine=""):
        """ Initializes the Deadline Submit UI dialog."""
        super(DeadlineSubmitUI, self).__init__(parent)
        self.setWindowTitle("Deadline Submission")
        self.setMinimumWidth(450)
        self.setMinimumHeight(350)

        # DARK THEME STYLING - ORANGE ACCENT
        self.setStyleSheet("""
            QDialog {
                background-color: #2b2b2b;
                color: white;
            }
            QLabel {
                color: white;
                font-size: 12px;
            }
            QSpinBox {
                background-color: #404040;
                color: white;
                border: 1px solid #666666;
                padding: 4px;
                border-radius: 3px;
            }
            QSpinBox:focus {
                border: 2px solid #ff6b35;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                background-color: #505050;
                border: 1px solid #666666;
                width: 16px;
            }
            QSpinBox::up-button:hover, QSpinBox::down-button:hover {
                background-color: #606060;
            }
            QSpinBox::up-arrow {
                image: none;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-bottom: 4px solid white;
                width: 0px;
                height: 0px;
            }
            QSpinBox::down-arrow {
                image: none;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-top: 4px solid white;
                width: 0px;
                height: 0px;
            }
            QCheckBox {
                color: white;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                background-color: #404040;
                border: 1px solid #666666;
                border-radius: 3px;
            }
            QCheckBox::indicator:checked {
                background-color: #ff6b35;
                border: 1px solid #e55a2b;
            }
            QCheckBox::indicator:checked::after {
                content: "✓";
                color: white;
                font-weight: bold;
            }
            QPushButton {
                background-color: #ff6b35;
                color: white;
                border: none;
                padding: 8px 20px;
                border-radius: 4px;
                font-weight: bold;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #e55a2b;
            }
            QPushButton:pressed {
                background-color: #cc4f24;
            }
            QPushButton:disabled {
                background-color: #404040;
                color: #888888;
            }
        """)

        # Outer layout
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)

        # Title without icon
        title_layout = QtWidgets.QHBoxLayout()
        title_text = QtWidgets.QLabel("Deadline Submission")
        title_text.setStyleSheet("font-weight: bold; font-size: 18px; color: #ff6b35;")
        title_layout.addWidget(title_text)
        title_layout.addStretch()
        layout.addLayout(title_layout)

        # Add separator line
        separator = QtWidgets.QFrame()
        separator.setFrameShape(QtWidgets.QFrame.HLine)
        separator.setFrameShadow(QtWidgets.QFrame.Sunken)
        separator.setStyleSheet("color: #666666;")
        layout.addWidget(separator)

        # Form layout with better spacing
        form_widget = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(form_widget)
        form.setLabelAlignment(QtCore.Qt.AlignRight)
        form.setFormAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        form.setHorizontalSpacing(15)
        form.setVerticalSpacing(12)

        # Main fields with better labels (no emojis)
        self.priority = QtWidgets.QSpinBox()
        self.priority.setRange(0, 100)
        self.priority.setValue(50)
        self.priority.setToolTip("Job priority (0-100, higher = more priority)")

        self.frames_per_task = QtWidgets.QSpinBox()
        self.frames_per_task.setRange(1, 50)
        self.frames_per_task.setValue(1)
        self.frames_per_task.setToolTip("Number of frames to render per task")

        self.timeout = QtWidgets.QSpinBox()
        self.timeout.setRange(1, 9999)
        self.timeout.setValue(180)
        self.timeout.setToolTip("Task timeout in minutes")

        self.machine_limit = QtWidgets.QSpinBox()
        self.machine_limit.setRange(0, 100)
        self.machine_limit.setValue(0)
        self.machine_limit.setToolTip("Maximum number of machines to use (0 = no limit)")

        self.submit_suspended = QtWidgets.QCheckBox()
        self.submit_suspended.setToolTip("Submit job in suspended state")

        # Add fields to form without emojis
        priority_label = QtWidgets.QLabel("Priority:")
        priority_label.setStyleSheet("font-weight: bold;")
        form.addRow(priority_label, self.priority)

        frames_label = QtWidgets.QLabel("Frames per Task:")
        frames_label.setStyleSheet("font-weight: bold;")
        form.addRow(frames_label, self.frames_per_task)

        timeout_label = QtWidgets.QLabel("Task Timeout (min):")
        timeout_label.setStyleSheet("font-weight: bold;")
        form.addRow(timeout_label, self.timeout)

        suspended_label = QtWidgets.QLabel("Submit Suspended:")
        suspended_label.setStyleSheet("font-weight: bold;")
        form.addRow(suspended_label, self.submit_suspended)

        machine_label = QtWidgets.QLabel("Machine Limit:")
        machine_label.setStyleSheet("font-weight: bold;")
        form.addRow(machine_label, self.machine_limit)

        self.frame_list = QtWidgets.QLineEdit()
        self.frame_list.setPlaceholderText("All ({}-{})  or e.g. 1318, 1336, 1353".format(startFrame, endFrame))
        self.frame_list.setToolTip("Only render these frames (one task each). Ranges work too: 1318-1320.")
        self.frame_list.setStyleSheet("background-color: #404040; color: white; border: 1px solid #666666; padding: 4px;")
        frame_list_label = QtWidgets.QLabel("Only Frames:")
        frame_list_label.setStyleSheet("font-weight: bold;")
        form.addRow(frame_list_label, self.frame_list)

        self.exr_preset = QtWidgets.QCheckBox()
        self.exr_preset.setChecked(True)
        self.exr_preset.setToolTip("Beauty + light AOVs: half float, DWAA (lossy, small).\n"
                                   "Data AOVs (P, depth, N, motion vectors, Cryptomatte): float32, ZIP (lossless),\n"
                                   "written to a second EXR in the _data folder.")
        exr_label = QtWidgets.QLabel("EXR Compression Preset:")
        exr_label.setStyleSheet("font-weight: bold;")
        form.addRow(exr_label, self.exr_preset)

        layout.addWidget(form_widget)

        # Add some spacing
        layout.addStretch()

        # Submit button with better styling (no emoji)
        button_layout = QtWidgets.QHBoxLayout()
        button_layout.addStretch()
        
        self.submit_btn = QtWidgets.QPushButton("Submit to Deadline")
        self.submit_btn.setFixedHeight(40)
        self.submit_btn.setFixedWidth(200)
        button_layout.addWidget(self.submit_btn)
        button_layout.addStretch()
        
        layout.addLayout(button_layout)

        # Store parameters
        self.frame_range = frame_range
        self.scene_file = scene_file
        self.renderName = renderName
        self.startFrame = startFrame
        self.endFrame = endFrame
        self.IncFrame = IncFrame
        self.exr_save_path = exr_save_path
        self.folder_path = folder_path
        self.version = version
        self.group = group
        self.pool = pool
        self.secondary_pool = secondary_pool
        self.hda = hda
        self.renderEngine = renderEngine
        self.submit_btn.clicked.connect(self.on_submit_clicked)

    def on_submit_clicked(self):
        """Handles the submit button click event."""
        try:
            self.picked_frames = parse_frames(self.frame_list.text(), self.startFrame, self.endFrame)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, "Only Frames", str(error))
            return
        # Create a styled dark theme message box (no emoji)
        msg_box = QtWidgets.QMessageBox(self)
        msg_box.setWindowTitle("Deadline Submission")
        msg_box.setText("Submitting job to Deadline...")
        msg_box.setInformativeText("Please wait while your job is being submitted.")
        msg_box.setStandardButtons(QtWidgets.QMessageBox.NoButton)
        msg_box.setMinimumSize(400, 200)
        
        # Apply dark theme to message box
        msg_box.setStyleSheet("""
            QMessageBox {
                background-color: #2b2b2b;
                color: white;
            }
            QMessageBox QLabel {
                color: white;
                font-size: 13px;
            }
        """)
        
        msg_box.show()
    
        QtCore.QTimer.singleShot(1000, msg_box.accept)  # Close after 1 second
        
        # Call the function to submit the job
        QtCore.QTimer.singleShot(1000, lambda: submitPythonJob(
            self,
            jobName=self.renderName,
            jobOutput=None,
            jobPool="testing",
            jobSndPool="testing",
            jobGroup="None",
            jobPrio=self.priority.value(),
            jobTimeOut=self.timeout.value(),
            jobMachineLimit=self.machine_limit.value(),
            jobFramesPerTask=self.frames_per_task.value(),
            jobComment=None,
            frames="1",
            suspended=self.submit_suspended.isChecked(),  # Use the checkbox value
            exr_save_path=self.exr_save_path,
            startFrame=self.startFrame,
            endFrame=self.endFrame,
            IncFrame=self.IncFrame,
            version=self.version,
            group=self.group,
            pool=self.pool,
            secondary_pool=self.secondary_pool,
            hda=self.hda,
            renderName=self.renderName,
            renderEngine=self.renderEngine
        ))
        QtCore.QTimer.singleShot(1000, self.accept)  # Close main dialog after 1 second

