"""Encode an image sequence to <name>.mp4 (H.264) and/or <name>.mov (ProRes 422 HQ). No hou: runs in Houdini's python or on Deadline.

    python mke_video_encode.py PATTERN START END FPS FFMPEG HOIIOTOOL OCIO DISPLAY VIEW FORMATS [LOG]      (FORMATS: mp4,mov)

PATTERN uses printf numbering (beauty.%04d.exr). Scene-linear frames (EXR/HDR) first go through the OCIO display/view
(what the viewer shows, e.g. ACES 2.0 - SDR 100 nits (Rec.709)) into 16-bit PNGs; other formats are encoded as they are.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

LINEAR = (".exr", ".hdr")
# bt709 matrix explicitly: ffmpeg's RGB->YUV default is bt601
# setparams: the 16-bit PNGs carry a gAMA chunk that would otherwise tag the video as linear
VF = ("scale=trunc(iw/2)*2:trunc(ih/2)*2:out_color_matrix=bt709:out_range=tv,"
      "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv")
TAGS = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
CODECS = {  # extension -> ffmpeg codec options
    "mp4": ["-c:v", "libx264", "-crf", "16", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "mov": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-vendor", "apl0"],  # 3 = 422 HQ
}


def video_base(pattern):
    """D:/r/beauty.%04d.exr -> D:/r/beauty"""
    folder, name = os.path.split(pattern)
    name = re.sub(r"[._-]?%0?\d*d", "", os.path.splitext(name)[0]).rstrip("._-") or "video"
    return f"{folder}/{name}".replace("\\", "/")


def run(cmd, log):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    log.write("> " + subprocess.list2cmdline(cmd) + "\n")
    log.flush()
    result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
    if result.returncode:
        raise RuntimeError(f"{os.path.basename(cmd[0])} failed (exit {result.returncode})")


def encode(pattern, start, end, fps, ffmpeg, hoiiotool, ocio, display, view, formats=("mp4", "mov"), log=sys.stdout):
    temp = None
    source = pattern
    try:
        if os.path.splitext(pattern)[1].lower() in LINEAR:
            temp = tempfile.mkdtemp(prefix="mke_video_")
            source = os.path.join(temp, "f.%04d.png")
            run([hoiiotool, "--colorconfig", ocio, "--frames", f"{start}-{end}", pattern, "--ch", "R,G,B",
                 "--ociodisplay", display, view, "-d", "uint16", "-o", source], log)
        outputs = []
        for ext in formats:
            codec = CODECS[ext]
            out = f"{video_base(pattern)}.{ext}"
            run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-framerate", fps, "-start_number", str(start),
                 "-i", source, "-frames:v", str(end - start + 1), "-vf", VF, *codec, *TAGS, "-r", fps, out], log)
            outputs.append(out)
        return outputs
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    pattern, start, end, fps, ffmpeg, hoiiotool, ocio, display, view, formats = sys.argv[1:11]
    log = open(sys.argv[11], "a", encoding="utf-8") if len(sys.argv) > 11 else sys.stdout
    try:
        for out in encode(pattern, int(start), int(end), fps, ffmpeg, hoiiotool, ocio, display, view, formats.split(","), log):
            log.write(f"written {out}\n")
    except Exception as error:
        log.write(f"ERROR: {error}\n")
        sys.exit(1)
