"""Locate the ffmpeg executable used to remux downloaded lessons to MP4.

The desktop builds do not all ship ffmpeg the same way:

* Linux packages rely on the distribution's ``ffmpeg`` (declared by the
  ``.deb``) to keep the download small.
* Windows builds bundle a static ``ffmpeg.exe`` next to the app, because
  Windows does not provide one.

``APLUS_FFMPEG`` can always point at a specific binary.
"""
import os
import shutil
import sys

APP_NAME = "AplusPlayer"


def _executable_name() -> str:
    return "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"


def _candidate_paths():
    override = os.environ.get("APLUS_FFMPEG")
    if override:
        yield os.path.abspath(os.path.expanduser(override))

    # PyInstaller onefile extracts to sys._MEIPASS; onedir keeps binaries in
    # _internal (also exposed as sys._MEIPASS on PyInstaller 6+). Check the
    # executable directory too for hand-assembled builds.
    names = (_executable_name(),)
    for base in (getattr(sys, "_MEIPASS", None),
                 os.path.dirname(os.path.abspath(sys.executable))):
        if base:
            for name in names:
                yield os.path.join(base, name)

    found = shutil.which("ffmpeg")
    if found:
        yield found


def find_ffmpeg() -> str | None:
    """Return a usable ffmpeg path, or ``None`` when it is not installed."""
    seen = set()
    for path in _candidate_paths():
        if not path or path in seen:
            continue
        seen.add(path)
        if not os.path.isfile(path):
            continue
        # PyInstaller preserves the executable bit, but copied/zip-extracted
        # builds may lose it. Make it runnable when we can.
        if not os.access(path, os.X_OK):
            try:
                os.chmod(path, os.stat(path).st_mode | 0o111)
            except OSError:
                pass
        if os.access(path, os.X_OK):
            return path
    return None
