"""Run on the farm by Deadline (CommandLine plugin):
    hython mke_deadline_cook.py <scene> <node path> <start> <end> <log file>
Cooks a File Cache (its internal 'render' ROP) or any ROP over the frame range, and writes a readable log."""
import os
import sys
import time
import types


class Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
            stream.flush()

    def flush(self):
        for stream in self.streams:
            stream.flush()


def mute_notify(split):
    """File Caches call mke_notify in their pre/post-render scripts. It is missing on workers without MKE_Tools,
    and a split job would notify once per task: Deadline's MKEDiscord event reports the job instead."""
    try:
        if not split:
            import mke_notify
            return
    except ImportError:
        pass
    sys.modules["mke_notify"] = types.SimpleNamespace(cache_started=lambda *a: None, cache_done=lambda *a: None)


def cook_top(hou, node):
    """Cooks a TOP network's output node (what its 'Cook Output Node' button does), blocking, with its own schedulers."""
    import pdg
    if node.parm("targettopnetwork") is not None:  # e.g. ML Train Gaussian Splats: a LOP subnet driving a topnet
        node = node.parm("targettopnetwork").evalAsNode()
    target = node.displayNode()
    print(f"cooking TOP output node {target.path()}")
    target.cookWorkItems(block=True)
    items = target.getPDGNode().workItems
    if not items or any(item.state != pdg.workItemState.CookedSuccess for item in items):
        states = sorted({str(item.state) for item in items})
        raise SystemExit(f"ERROR: {target.path()} did not cook ({len(items)} work items, states {states})")


def main(scene, path, start, end, log_path, split=False):
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log = open(log_path, "a", encoding="utf-8")
    sys.stdout = sys.stderr = Tee(sys.__stdout__, log)
    print(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')}  {path}  frames {start}-{end}\nscene: {scene}")
    import hou
    mute_notify(split)
    hou.hipFile.load(scene, suppress_save_prompt=True, ignore_load_warnings=True)
    node = hou.node(path)
    if node is None:
        raise SystemExit(f"ERROR: node not found in the scene: {path}")
    started = time.time()
    if node.parm("targettopnetwork") is not None or node.childTypeCategory() == hou.topNodeTypeCategory():
        cook_top(hou, node)
        print(f"=== OK in {int(time.time() - started)} s")
        return
    rop = node.node("render") if node.type().nameComponents()[2] == "filecache" else node
    try:
        rop.render(frame_range=(start, end), verbose=True, output_progress=True)
    except hou.OperationFailed as error:
        print(f"ERROR: {error}")
        raise SystemExit(1)
    try:  # outdated-cache detection (the post-render hook may not exist on older nodes)
        if not split:  # split jobs were fingerprinted at submission
            import mke_cachestate
            mke_cachestate.record(node)
    except Exception as error:
        print(f"cache fingerprint not saved: {error}")
    print(f"=== OK in {int(time.time() - started)} s")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4]), sys.argv[5], "split" in sys.argv[6:])
