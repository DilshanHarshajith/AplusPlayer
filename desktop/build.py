"""Package Aplus Player as a standalone desktop app with PyInstaller.

Run from any working directory with the interpreter that has the desktop
requirements installed. PyInstaller cannot cross-compile, so the binary is
always built for the host OS; ``--target`` only validates your expectation.

The generated spec deliberately trims the Qt WebEngine payload: only the
English Chromium locale, no WebEngine developer-tools bundle, no QML modules
and no unused Qt plugins are shipped. These are all optional for the embedded
browser and together save well over a hundred megabytes.

Windows builds default to a folder (``--onedir``) build with UPX disabled and
a version resource embedded. The previous single-file, UPX-packed build
tripped Smart App Control and could fail before any app code ran with
"Failed to load Python DLL ... LoadLibrary: Invalid access to memory
location", because it unpacked python312.dll into ``%TEMP%\\_MEIxxxxxx`` and
loaded the packed DLL from there.
"""
import argparse
import importlib.util
import os
import platform
import shutil
import sqlite3
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "AplusPlayer"
DIST_DIR = os.path.join(ROOT, "dist", "desktop")


def check_dependencies() -> None:
    missing = []
    for module, package in (("PyInstaller", "pyinstaller"),
                            ("webview", "pywebview")):
        try:
            if importlib.util.find_spec(module) is None:
                raise ImportError(module)
        except Exception:  # noqa: BLE001
            missing.append(package)
    if missing:
        raise SystemExit(
            f"Missing build dependencies: {', '.join(missing)}\n"
            "Install them with:\n  "
            f"{sys.executable} -m pip install -r "
            f"{os.path.join(ROOT, 'requirements-desktop.txt')}"
        )


def check_webview_backend(system: str) -> None:
    if system != "Linux":
        return
    if importlib.util.find_spec("qtpy") or importlib.util.find_spec("gi"):
        return
    print("[!] No Qt/GTK Python backend found; the packaged app will fall "
          "back to a browser.\n    Install one with: "
          f"{sys.executable} -m pip install 'pywebview[qt]'")


def _db_has_prefs(path: str) -> bool:
    try:
        conn = sqlite3.connect(path)
        try:
            return bool(conn.execute(
                "SELECT 1 FROM kv WHERE key LIKE 'pref:%' AND value NOT IN "
                "('{}', '[]', 'true', 'false', 'null', '') LIMIT 1"
            ).fetchone())
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _find_seed_state(explicit: str | None):
    paths = [explicit] if explicit else [
        os.path.join(ROOT, "data", "aplus_state.db"),
        os.path.join(ROOT, "aplus_state.db"),
    ]
    for path in paths:
        if path and os.path.isfile(path) and _db_has_prefs(path):
            return os.path.abspath(path)
    return None


def _icon(system: str):
    """Icon passed to PyInstaller (Linux desktop files use the SVG below).

    All platforms ship the same black-and-white "A+" artwork, converted per
    platform: icon.ico (Windows), icon.icns (macOS), AplusPlayer.svg +
    icon.png (Linux desktop entry / .deb / tarball).
    """
    name = {
        "Windows": "icon.ico",
        "Darwin": "icon.icns",
    }.get(system)
    if not name:
        return None
    path = os.path.join(ROOT, "desktop", "assets", name)
    return path if os.path.isfile(path) else None


def _version_info(system: str):
    """Windows version resource for the executable, or None elsewhere.

    An unsigned executable with no version metadata and no icon (as the
    old Windows build shipped) is exactly what Smart App Control /
    SmartScreen heuristics flag. Proper
    CompanyName/ProductName/FileDescription metadata does not replace code
    signing, but it stops the binary looking like a packed dropper.
    """
    if system != "Windows":
        return None
    path = os.path.join(ROOT, "desktop", "assets", "version_info.txt")
    return path if os.path.isfile(path) else None


def _desktop_icon():
    path = os.path.join(ROOT, "desktop", "assets", f"{APP_NAME}.svg")
    return path if os.path.isfile(path) else None


def _bundle_ffmpeg(system: str, workpath: str):
    """Return a static ffmpeg executable to embed, or None.

    Linux packages use the distribution's ffmpeg (the .deb declares it), so
    nothing is embedded there. Windows has no system ffmpeg, so the build
    uses imageio-ffmpeg's small static binary to keep MP4 output working.
    The binary is copied under a stable ``ffmpeg.exe`` name because
    imageio-ffmpeg ships it as ``ffmpeg-win-x86_64-vX.Y.exe`` and
    ``player.ffmpeg`` looks for the plain name.
    """
    if system != "Windows":
        return None
    try:
        import imageio_ffmpeg  # noqa: PLC0415
        path = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        print(f"[!] Could not obtain a bundled ffmpeg ({exc}).\n"
              "    Downloads will be delivered as .ts until ffmpeg is on PATH.")
        return None
    if not path or not os.path.isfile(path):
        return None
    os.makedirs(workpath, exist_ok=True)
    destination = os.path.join(workpath, "ffmpeg.exe")
    shutil.copy2(path, destination)
    os.chmod(destination, 0o755)
    return os.path.abspath(destination)


def _spec_source(*, onedir: bool, console: bool, strip: bool, icon,
                 seed, ffmpeg, system: str, upx: bool, version_info) -> str:
    """Render the PyInstaller spec for this build.

    Keeping the spec in-tree (rather than relying on CLI flags alone) lets us
    filter the Qt WebEngine data that PyInstaller's hooks collect. That filter
    is where most of the size reduction comes from.
    """
    def p(value):
        return repr(value)

    excludes = [
        "PyQt5",
        "PySide2",
        "PySide6",
        "tkinter",
    ]
    if system == "Linux":
        # The standalone build uses Qt WebEngine. Do not drag in PyGObject /
        # GTK just because the build machine happens to have them installed.
        excludes += ["gi", "PyGObject"]

    return f"""# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = {p(ROOT)}
APP_NAME = {p(APP_NAME)}
ONEDIR = {onedir!r}
CONSOLE = {console!r}
STRIP = {strip!r}
ICON = {p(icon)}
SEED = {p(seed)}
FFMPEG = {p(ffmpeg)}
UPX = {upx!r}
VERSION_INFO = {p(version_info)}

datas = [
    (os.path.join(ROOT, 'webapp', 'templates'), os.path.join('webapp', 'templates')),
    (os.path.join(ROOT, 'webapp', 'static'), os.path.join('webapp', 'static')),
]
binaries = []
hiddenimports = []
hiddenimports += collect_submodules('webapp')
hiddenimports += collect_submodules('player')

webview_data, webview_binaries, webview_hidden = collect_all('webview')
datas += webview_data
binaries += webview_binaries
hiddenimports += webview_hidden

if SEED:
    datas.append((SEED, '.'))
if FFMPEG:
    binaries.append((FFMPEG, '.'))

a = Analysis(
    [os.path.join(ROOT, 'desktop_main.py')],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes={excludes!r},
    noarchive=False,
    optimize=1,
)


def _keep_data(entry):
    destination, source = entry[0], entry[1]
    name = os.path.basename(source).lower()
    dest = destination.replace('\\\\', '/').lower()
    # Chromium only needs its own UI locale; shipping every translation is
    # ~44 MB of QtWebEngine locale packs.
    if 'qtwebengine_locales' in dest:
        return name in ('en-us.pak', 'en-gb.pak')
    # Qt's own UI translations are unused: the app is English-only.
    if dest.startswith('pyqt6/qt6/translations'):
        return False
    # DevTools resources are only needed with --debug.
    if name == 'qtwebengine_devtools_resources.pak':
        return False
    # QtWebEngineWidgets does not load QML; QtWebEngineQuick (unused) does.
    if dest.startswith('pyqt6/qt6/qml'):
        return False
    return True


def _keep_binary(entry):
    import re

    destination = entry[0]
    dest = destination.replace('\\\\', '/').lower()
    name = os.path.basename(dest)

    # QML modules are only used by QtWebEngineQuick; the app uses
    # QtWebEngineWidgets, which loads none of them.
    if '/qt6/qml/' in '/' + dest:
        return False

    # Drop Qt modules that neither the app nor QtWebEngine link against at
    # runtime (3D, Controls, Multimedia, sensors, ...). Names look like
    # libQt6Quick3DCore.so.6, hence the 'qt6' in the pattern.
    match = re.match(r'libqt6([a-z0-9]+)\\.so', name)
    if match:
        module = match.group(1)
        for prefix in ('quick3d', 'quickcontrols', 'quickdialogs',
                       'quicktemplates', 'quicklayouts', 'quickshapes',
                       'quickparticles', 'quicktimeline', 'quicktest',
                       'quickvectorimage', 'quickeffects', 'multimedia',
                       'shadertools', 'texttospeech', 'spatialaudio',
                       'remoteobjects', 'sensors', 'serialport',
                       'statemachine', 'websockets', 'concurrent',
                       'qmlcore', 'positioningquick', 'webchannelquick',
                       'webenginequick'):
            if module.startswith(prefix):
                return False
    if 'plugins/sqldrivers' in dest or 'plugins/multimedia' in dest:
        return False
    if ('plugins/sensors' in dest or 'plugins/position' in dest
            or 'plugins/networkinformation' in dest):
        return False
    return True


a.datas = [entry for entry in a.datas if _keep_data(entry)]
a.binaries = [entry for entry in a.binaries if _keep_binary(entry)]

pyz = PYZ(a.pure)

"""


def _spec_tail(*, onedir: bool) -> str:
    if onedir:
        return """
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AplusPlayer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=STRIP,
    upx=UPX,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
    version=VERSION_INFO,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=STRIP,
    upx=UPX,
    upx_exclude=[],
    name='AplusPlayer',
)
"""
    return """
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='AplusPlayer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=STRIP,
    upx=UPX,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
    version=VERSION_INFO,
)
"""


def write_linux_desktop_file(binary: str, icon: str | None) -> None:
    icon_line = f"Icon={icon}\n" if icon else ""
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Aplus Player\n"
        "Comment=Unofficial Aplus Education desktop client\n"
        f"Exec={binary}\n"
        f"{icon_line}"
        "Terminal=false\n"
        "Categories=Utility;Education;Video;\n"
    )
    path = os.path.join(DIST_DIR, "AplusPlayer.desktop")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    print(f"Desktop entry: {path}")


def build(args) -> None:
    check_dependencies()
    system = platform.system()
    check_webview_backend(system)

    target = args.target or system
    if target != system:
        print(f"[!] Building for {system}; PyInstaller cannot target {target} "
              f"from here. Run the build script on a {target} machine.")

    # Windows defaults to a folder (onedir) build, Linux/macOS to onefile.
    # A onefile build unpacks itself into %TEMP%\\_MEIxxxxxx and LoadLibrary()s
    # python312.dll from there; with UPX packing on top, Smart App Control /
    # Defender commonly intercept that and the launch dies with
    # "Failed to load Python DLL ... LoadLibrary: Invalid access to memory
    # location." (ERROR_NOACCESS) before any app code runs. A onedir build
    # loads the DLL straight from the install folder and needs no unpacking.
    onedir = args.onedir
    if args.onefile:
        onedir = False
    elif not onedir:
        onedir = system == "Windows"

    # UPX-packed executables are a classic malware heuristic and earn
    # SmartScreen/Smart App Control blocks; the size saving is small next to
    # the bundled WebView2/ffmpeg payload, so never UPX-pack on Windows.
    use_upx = not args.no_upx and system != "Windows"

    print(f"Building Aplus Player desktop app for {system} "
          f"({'folder' if onedir else 'single-file'} build"
          f"{', UPX' if use_upx else ', no UPX'})...")

    workpath = os.path.join(ROOT, "build", "desktop")
    os.makedirs(workpath, exist_ok=True)

    seed = None if args.no_seed_state else _find_seed_state(args.seed_state_db)
    if seed:
        print(f"[i] Bundling saved preferences from {seed}.")
        print("    This binary now contains local account state — don't share it.")

    ffmpeg = _bundle_ffmpeg(system, workpath)
    if ffmpeg:
        print(f"[i] Bundling ffmpeg from {ffmpeg}.")
    icon = _icon(system)
    version_info = _version_info(system)
    # Stripping Windows DLLs can corrupt architecture-specific payloads and
    # bootloader-adjacent binaries. Keep packaged Windows binaries intact.
    strip = (
        system != "Windows"
        and (not args.no_strip)
        and shutil.which("strip") is not None
    )

    spec_path = os.path.join(workpath, f"{APP_NAME}.spec")
    with open(spec_path, "w", encoding="utf-8") as handle:
        handle.write(_spec_source(
            onedir=onedir, console=args.console, strip=strip,
            icon=icon, seed=seed, ffmpeg=ffmpeg, system=system,
            upx=use_upx, version_info=version_info,
        ))
        handle.write(_spec_tail(onedir=onedir))

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--distpath", DIST_DIR,
        "--workpath", workpath,
    ]
    if args.clean:
        cmd.append("--clean")
    cmd.append(spec_path)

    subprocess.run(cmd, cwd=ROOT, check=True)

    if system == "Linux":
        binary = os.path.join(
            DIST_DIR,
            os.path.join(APP_NAME, APP_NAME) if onedir else APP_NAME,
        )
        write_linux_desktop_file(binary, _desktop_icon())

    if args.deb:
        if system != "Linux":
            print("[!] .deb packages can only be built on Linux; skipping.")
        else:
            # The .deb is intentionally the thin, system-WebKitGTK package:
            # it is a few megabytes instead of a couple of hundred and uses
            # the distribution's tested WebKit build.
            subprocess.run([
                sys.executable, os.path.join(ROOT, "desktop", "build_deb.py"),
                "--version", args.deb_version,
                "--output-dir", DIST_DIR,
            ], cwd=ROOT, check=True)

    print(f"\nBuild complete. Output is in {DIST_DIR}")
    if system == "Windows":
        exe = (os.path.join(DIST_DIR, APP_NAME, APP_NAME + ".exe") if onedir
               else os.path.join(DIST_DIR, APP_NAME + ".exe"))
        print(f"  Executable: {exe}")
        if onedir:
            print(f"  Zip/distribute the whole "
                  f"{os.path.join(DIST_DIR, APP_NAME)} folder, not just the .exe.")
    elif system == "Darwin":
        print(f"  App bundle: {os.path.join(DIST_DIR, APP_NAME + '.app')}")
    else:
        binary = (os.path.join(DIST_DIR, APP_NAME, APP_NAME) if onedir
                  else os.path.join(DIST_DIR, APP_NAME))
        print(f"  Binary: {binary}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("Linux", "Darwin", "Windows"),
                        help="Assert which OS you expect to build for")
    parser.add_argument("--onedir", action="store_true",
                        help="Build a folder instead of a single file "
                             "(the Windows default)")
    parser.add_argument("--onefile", action="store_true",
                        help="Build a single-file executable (the Linux/macOS "
                             "default). On Windows this unpacks to %%TEMP%%\\_MEI "
                             "at every launch, which Smart App Control blocks "
                             "and UPX packing can corrupt — avoid there.")
    parser.add_argument("--no-upx", action="store_true",
                        help="Do not UPX-pack binaries (always off on Windows)")
    parser.add_argument("--console", action="store_true",
                        help="Keep a console attached (useful for debugging)")
    parser.add_argument("--clean", action="store_true",
                        help="Clear PyInstaller caches before building")
    parser.add_argument("--no-strip", action="store_true",
                        help="Do not strip binaries on Linux/macOS")
    parser.add_argument("--seed-state-db",
                        help="State DB to bundle for first-run import")
    parser.add_argument("--no-seed-state", action="store_true",
                        help="Don't bundle local preferences into the binary")
    parser.add_argument("--deb", action="store_true",
                        help="Also build the thin .deb package (Linux only)")
    parser.add_argument("--deb-version",
                        default=os.environ.get("GITHUB_REF_NAME", "0.0.0"),
                        help="Version for the .deb (default: tag name or 0.0.0)")
    build(parser.parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
