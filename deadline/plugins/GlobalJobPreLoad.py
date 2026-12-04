# Runs before every job on every worker (Deadline GlobalJobPreLoad).
# Workers other than MK_WORKSTATION load the workstation's Houdini tools mirrored on S:/_FARM by MKE_Tools mke_farmsync.py.
# Source copy: MKE_Tools/deadline/plugins/GlobalJobPreLoad.py
import os

WORKSTATION = "MK_WORKSTATION"
FARM_PACKAGES = "S:/_FARM/houdini22.0/packages"


def __main__(deadlinePlugin):
    if os.environ.get("COMPUTERNAME", "").upper() != WORKSTATION and os.path.isdir(FARM_PACKAGES):
        deadlinePlugin.SetProcessEnvironmentVariable("HOUDINI_PACKAGE_DIR", FARM_PACKAGES)
        deadlinePlugin.LogInfo("MKE farm: HOUDINI_PACKAGE_DIR=" + FARM_PACKAGES)
