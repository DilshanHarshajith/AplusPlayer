"""Build a Debian/Ubuntu .deb for Aplus Player.

The default package is intentionally *thin*: it ships the Python sources and a
private copy of pywebview, then uses the distribution's Python, GTK and
WebKitGTK. That keeps the download at a few megabytes (instead of bundling a
full Chromium) and automatically inherits the distribution's security updates.

``--bundled`` instead packages a PyInstaller binary produced by
``desktop/build.py`` (large, self-contained, useful for other distros).

Run on Linux with ``dpkg-deb`` installed::

    python3 desktop/build_deb.py --version 1.2.3
    python3 desktop/build_deb.py --version 1.2.3 --bundled --binary dist/desktop/AplusPlayer
"""
import argparse
import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_DIR = os.path.join(ROOT, "dist", "desktop")
PACKAGE = "aplusplayer"
APP_NAME = "AplusPlayer"
INSTALL_ROOT = "/usr/share/aplusplayer"

# The thin package uses these distribution packages. WebKitGTK is the Linux
# equivalent of Windows' WebView2 runtime: the app stays tiny and the browser
# engine is maintained by the OS.
_THIN_DEPENDS = (
    "python3 (>= 3.10), python3-flask, python3-requests, "
    "python3-cryptography, python3-typing-extensions, python3-gi, "
    "python3-gi-cairo, gir1.2-gtk-3.0, "
    "gir1.2-webkit2-4.1 | gir1.2-webkit2-4.0"
)
_THIN_RECOMMENDS = "ffmpeg, gstreamer1.0-libav, gstreamer1.0-plugins-bad"

# Optional fallback for the self-contained ``--bundled`` package.
_BUNDLED_DEPENDS = (
    "libc6 (>= 2.28), libgcc-s1, libstdc++6, "
    "libglib2.0-0 | libglib2.0-0t64, libnss3, libxkbcommon0, "
    "libxkbcommon-x11-0, libx11-6, libxcb1, libxcomposite1, "
    "libxdamage1, libxrandr2, libxi6, libxtst6, libdrm2, libgbm1, "
    "libegl1, libgl1, libxcb-cursor0, libxcb-icccm4, libxcb-image0, "
    "libxcb-keysyms1, libxcb-render-util0, libxcb-shape0, libxcb-util1, "
    "libxcb-xkb1, "
    "libasound2 | libasound2t64, libcups2 | libcups2t64, "
    "libatk-bridge2.0-0 | libatk-bridge2.0-0t64"
)

_DESKTOP = """[Desktop Entry]
Type=Application
Name=Aplus Player
Comment=Unofficial Aplus Education desktop client
Exec=/usr/bin/AplusPlayer
TryExec=/usr/bin/AplusPlayer
Icon=AplusPlayer
StartupWMClass=AplusPlayer
Terminal=false
Categories=Utility;Education;Video;
"""

_LAUNCHER = """#!/bin/sh
# Thin launcher: run the packaged sources with the system Python so the app
# can use the distribution's WebKitGTK and receive security updates.
export APLUS_DESKTOP_GUI="${APLUS_DESKTOP_GUI:-gtk}"
export PYTHONDONTWRITEBYTECODE=1
exec /usr/bin/python3 /usr/share/aplusplayer/launch.py "$@"
"""

_LAUNCH_PY = """#!/usr/bin/python3
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(APP_DIR, "_vendor"))
sys.path.insert(0, APP_DIR)

from desktop.launcher import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
"""

_POSTINST = """#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
"""

_POSTRM = """#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
"""


def deb_arch(machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    return {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "i386": "i386",
        "i686": "i386",
    }.get(machine, machine)


def deb_version(raw: str | None) -> str:
    """Turn a git tag into a Debian-compatible upstream version."""
    version = (raw or "").strip()
    if version.startswith("v"):
        version = version[1:]
    # A '-' in a Debian version separates the upstream version from the
    # packaging revision; tags use it as a plain separator, so flatten it.
    version = re.sub(r"[^0-9A-Za-z.+~:]", ".", version).strip(".")
    if not version or not version[0].isdigit():
        suffix = re.sub(r"[^0-9A-Za-z.+~]", "", version)
        version = "0.0.0" + (f"+{suffix}" if suffix else "")
    return version


def _install(source: str, destination: str, mode: int = 0o644) -> None:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    shutil.copy2(source, destination)
    os.chmod(destination, mode)


def _install_icon(stage: str) -> None:
    """Install the black-and-white "A+" logo into the hicolor icon theme.

    The same artwork ships in every release: scalable SVG (preferred on
    Linux) plus a 512px PNG fallback for environments without an SVG
    renderer. Windows uses icon.ico and macOS icon.icns from the same
    source image in desktop/assets/.
    """
    assets = os.path.join(ROOT, "desktop", "assets")
    svg = os.path.join(assets, f"{APP_NAME}.svg")
    if os.path.isfile(svg):
        _install(svg, os.path.join(
            stage, "usr", "share", "icons", "hicolor", "scalable", "apps",
            f"{APP_NAME}.svg"))
    png = os.path.join(assets, "icon.png")
    if os.path.isfile(png):
        _install(png, os.path.join(
            stage, "usr", "share", "icons", "hicolor", "512x512", "apps",
            f"{APP_NAME}.png"))


def _write(path: str, content: str, mode: int = 0o644) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, mode)


def _copy_python_tree(source: str, destination: str) -> None:
    shutil.copytree(
        source, destination,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def _vendor_pywebview(destination: str) -> None:
    """Copy pywebview and its small pure-Python dependencies into the package.

    Ubuntu/Debian do not package pywebview, so it is shipped here. Everything
    in this vendor tree is pure Python; the GTK/WebKit binary dependencies
    come from apt.
    """
    target = os.path.join(destination, "_vendor")
    os.makedirs(target, exist_ok=True)

    webview_spec = importlib.util.find_spec("webview")
    if webview_spec is None or not webview_spec.origin:
        raise SystemExit(
            "pywebview is not installed. Install the desktop requirements "
            "before building the .deb:\n  "
            f"{sys.executable} -m pip install -r "
            f"{os.path.join(ROOT, 'requirements-desktop.txt')}"
        )
    webview_dir = os.path.dirname(webview_spec.origin)
    shutil.copytree(
        webview_dir, os.path.join(target, "webview"),
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "*.pyo",
            # Windows/Android binaries are unused on Linux.
            "lib", "__pyinstaller",
        ),
    )

    bottle_spec = importlib.util.find_spec("bottle")
    if bottle_spec is None or not bottle_spec.origin:
        raise SystemExit("bottle is required to build the thin .deb.")
    shutil.copy2(bottle_spec.origin, os.path.join(target, "bottle.py"))

    proxy_spec = importlib.util.find_spec("proxy_tools")
    if proxy_spec is not None and proxy_spec.submodule_search_locations:
        shutil.copytree(
            list(proxy_spec.submodule_search_locations)[0],
            os.path.join(target, "proxy_tools"),
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )

    typing_spec = importlib.util.find_spec("typing_extensions")
    if typing_spec is not None:
        # Older releases ship a single typing_extensions.py; newer ones may
        # be a package. Support both rather than writing a broken module.
        if typing_spec.submodule_search_locations:
            shutil.copytree(
                list(typing_spec.submodule_search_locations)[0],
                os.path.join(target, "typing_extensions"),
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        elif typing_spec.origin:
            shutil.copy2(typing_spec.origin,
                         os.path.join(target, "typing_extensions.py"))


def _stage_thin(stage: str, app_dir: str) -> None:
    """Lay out the source-only package inside the .deb staging tree."""
    for name in ("desktop", "webapp", "player"):
        _copy_python_tree(os.path.join(ROOT, name),
                          os.path.join(app_dir, name))
    _install(os.path.join(ROOT, "desktop_main.py"),
             os.path.join(app_dir, "desktop_main.py"))
    _write(os.path.join(app_dir, "launch.py"), _LAUNCH_PY, 0o755)
    _vendor_pywebview(app_dir)

    _write(os.path.join(stage, "usr", "bin", APP_NAME),
           _LAUNCHER, 0o755)

    desktop_file = os.path.join(stage, "usr", "share", "applications",
                                f"{APP_NAME}.desktop")
    _write(desktop_file, _DESKTOP)

    _install_icon(stage)

    license_file = os.path.join(ROOT, "LICENSE")
    if os.path.isfile(license_file):
        _install(license_file, os.path.join(
            stage, "usr", "share", "doc", PACKAGE, "copyright"))


def _stage_bundled(stage: str, binary: str) -> None:
    _install(binary, os.path.join(stage, INSTALL_ROOT, APP_NAME), 0o755)
    bindir = os.path.join(stage, "usr", "bin")
    os.makedirs(bindir, exist_ok=True)
    os.symlink(f"../share/aplusplayer/{APP_NAME}",
               os.path.join(bindir, APP_NAME))

    desktop_file = os.path.join(stage, "usr", "share", "applications",
                                f"{APP_NAME}.desktop")
    _write(desktop_file, _DESKTOP)

    _install_icon(stage)

    license_file = os.path.join(ROOT, "LICENSE")
    if os.path.isfile(license_file):
        _install(license_file, os.path.join(
            stage, "usr", "share", "doc", PACKAGE, "copyright"))


def _installed_size(stage: str) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(stage):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return max(1, total // 1024)


def build_deb(binary: str | None, version: str, arch: str, output_dir: str,
              thin: bool = True) -> str:
    if sys.platform != "linux":
        raise SystemExit(".deb packages can only be built on Linux.")
    if shutil.which("dpkg-deb") is None:
        raise SystemExit("dpkg-deb is required (install the 'dpkg' package).")
    if not thin and not binary:
        raise SystemExit("A PyInstaller binary is required for --bundled.")
    if not thin and not os.path.isfile(binary):
        raise SystemExit(f"PyInstaller binary not found: {binary}")

    os.makedirs(output_dir, exist_ok=True)
    suffix = "" if thin else "-bundled"
    output = os.path.join(output_dir, f"{PACKAGE}_{version}_{arch}{suffix}.deb")

    with tempfile.TemporaryDirectory(prefix="aplusplayer-deb-") as stage:
        app_dir = os.path.join(stage, INSTALL_ROOT.lstrip("/"))
        os.makedirs(app_dir, exist_ok=True)

        if thin:
            _stage_thin(stage, app_dir)
        else:
            _stage_bundled(stage, binary)

        control_dir = os.path.join(stage, "DEBIAN")
        os.makedirs(control_dir, exist_ok=True)
        depends = _THIN_DEPENDS if thin else _BUNDLED_DEPENDS
        recommends = f"Recommends: {_THIN_RECOMMENDS}\n" if thin else ""
        description = (
            " Unofficial Aplus Education desktop player. Uses the system\n"
            " WebKitGTK engine and Python packages, so the package is tiny\n"
            " and shares the distribution's security updates."
            if thin else
            " Unofficial Aplus Education desktop player. Bundles Python,\n"
            " Flask and the Qt WebView backend so no separate runtime is\n"
            " needed."
        )
        control = (
            f"Package: {PACKAGE}\n"
            f"Version: {version}\n"
            "Section: utils\n"
            "Priority: optional\n"
            f"Architecture: {arch}\n"
            f"Installed-Size: {_installed_size(stage)}\n"
            "Maintainer: Aplus Player contributors <aplusplayer@users.noreply.github.com>\n"
            f"Depends: {depends}\n"
            f"{recommends}"
            "Description: Unofficial Aplus Education desktop player\n"
            f"{description}\n"
        )
        _write(os.path.join(control_dir, "control"), control)
        _write(os.path.join(control_dir, "postinst"), _POSTINST, 0o755)
        _write(os.path.join(control_dir, "postrm"), _POSTRM, 0o755)

        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", stage, output],
                       check=True)

    print(f"Debian package: {output} "
          f"({os.path.getsize(output) / (1024 * 1024):.1f} MB)")
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=os.path.join(DIST_DIR, APP_NAME),
                        help="PyInstaller Linux binary (used with --bundled)")
    parser.add_argument("--bundled", action="store_true",
                        help="Package the PyInstaller binary instead of the "
                             "thin system-WebKitGTK package")
    parser.add_argument("--version", default=os.environ.get("GITHUB_REF_NAME", "0.0.0"),
                        help="Package version (a leading 'v' is stripped)")
    parser.add_argument("--arch", default=deb_arch(), help="Debian architecture")
    parser.add_argument("--output-dir", default=DIST_DIR,
                        help="Where to write the .deb")
    args = parser.parse_args(argv)
    build_deb(args.binary, deb_version(args.version), args.arch,
              args.output_dir, thin=not args.bundled)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
