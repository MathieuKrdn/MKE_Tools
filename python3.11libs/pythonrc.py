# Runs once when Houdini 22 starts: once the UI is up, Manual update mode and the Projects dashboard.
import hou

if hou.isUIAvailable():
    import hdefereval

    def _startup():
        import mke_project
        import projectSetup
        mke_project.startup()
        projectSetup.open_at_startup()
        import mke_hdri
        mke_hdri.register_drop()  # HDRI thumbnails drop into LOP network editors
        import mke_matlib
        mke_matlib.register_drop()  # material thumbnails drop into LOP networks / Material Libraries

    hdefereval.executeDeferred(_startup)
