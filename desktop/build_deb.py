"""Build a Debian/Ubuntu .deb from the PyInstaller Linux binary.

Run on Linux with ``dpkg-deb`` installed::

    python3 desktop/build_deb.py --version 1.2.3

The package installs the single-file binary under /usr/share/AplusPlayer,
adds a symlink in /usr/bin, and registers a desktop launcher and icon.
"""
import argparse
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

_DEPENDS = (
    "libc6 (>= 2.28), libgcc-s1, libstdc++6, "
    "libglib2.0-0 | libglib2.0-0t64, libnss3, libxkbcommon0, "
    "libxkbcommon-x11-0, libx11-6, libxcb1, libxcomposite1, "
    "libxdamage1, libxrandr2, libxi6, libxtst6, libdrm2, libgbm1, "
    # Qt's xcb platform plugin and QtWebEngine need these explicitly; a
    # clean Debian/Ubuntu install does not otherwise bring in libEGL.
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
Terminal=false
Categories=Utility;Education;Video;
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


def build_deb(binary: str, version: str, arch: str, output_dir: str) -> str:
    if not os.path.isfile(binary):
        raise SystemExit(f"PyInstaller binary not found: {binary}")
    if sys.platform != "linux":
        raise SystemExit(" .deb packages can only be built on Linux.")
    if shutil.which("dpkg-deb") is None:
        raise SystemExit("dpkg-deb is required (install the 'dpkg' package).")

    os.makedirs(output_dir, exist_ok=True)
    output = os.path.join(output_dir, f"{PACKAGE}_{version}_{arch}.deb")

    with tempfile.TemporaryDirectory(prefix="aplusplayer-deb-") as stage:
        control_dir = os.path.join(stage, "DEBIAN")
        os.makedirs(control_dir, exist_ok=True)

        control = (
            f"Package: {PACKAGE}\n"
            f"Version: {version}\n"
            "Section: utils\n"
            "Priority: optional\n"
            f"Architecture: {arch}\n"
            "Maintainer: Aplus Player contributors <aplusplayer@users.noreply.github.com>\n"
            f"Depends: {_DEPENDS}\n"
            "Description: Unofficial Aplus Education desktop player\n"
            " Watch and download Aplus Education lessons in a native desktop\n"
            " window. Python, Flask and the Qt WebView backend are bundled, so\n"
            " no separate Python installation is needed.\n"
        )
        with open(os.path.join(control_dir, "control"), "w", encoding="utf-8") as fh:
            fh.write(control)
        os.chmod(os.path.join(control_dir, "control"), 0o644)

        _install(binary, os.path.join(stage, "usr", "share", APP_NAME, APP_NAME), 0o755)
        bindir = os.path.join(stage, "usr", "bin")
        os.makedirs(bindir, exist_ok=True)
        os.symlink("../share/AplusPlayer/AplusPlayer",
                   os.path.join(bindir, APP_NAME))

        desktop_file = os.path.join(stage, "usr", "share", "applications",
                                    f"{APP_NAME}.desktop")
        os.makedirs(os.path.dirname(desktop_file), exist_ok=True)
        with open(desktop_file, "w", encoding="utf-8") as fh:
            fh.write(_DESKTOP)
        os.chmod(desktop_file, 0o644)

        icon = os.path.join(ROOT, "desktop", "assets", f"{APP_NAME}.svg")
        if os.path.isfile(icon):
            _install(icon, os.path.join(
                stage, "usr", "share", "icons", "hicolor", "scalable", "apps",
                f"{APP_NAME}.svg"))

        license_file = os.path.join(ROOT, "LICENSE")
        if os.path.isfile(license_file):
            _install(license_file, os.path.join(
                stage, "usr", "share", "doc", PACKAGE, "copyright"))

        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", stage, output],
                       check=True)

    print(f"Debian package: {output}")
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=os.path.join(DIST_DIR, APP_NAME),
                        help="PyInstaller Linux binary to package")
    parser.add_argument("--version", default=os.environ.get("GITHUB_REF_NAME", "0.0.0"),
                        help="Package version (a leading 'v' is stripped)")
    parser.add_argument("--arch", default=deb_arch(), help="Debian architecture")
    parser.add_argument("--output-dir", default=DIST_DIR,
                        help="Where to write the .deb")
    args = parser.parse_args(argv)
    build_deb(args.binary, deb_version(args.version), args.arch, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
