"""Package Aplus Player as a standalone desktop app with PyInstaller.

Run from any working directory with the interpreter that has the desktop
requirements installed. PyInstaller cannot cross-compile, so the binary is
always built for the host OS; ``--target`` only validates your expectation.
"""
import argparse
import importlib.util
import os
import platform
import shlex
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
    name = {
        "Windows": "icon.ico",
        "Darwin": "icon.icns",
        "Linux": "icon.png",
    }.get(system)
    if not name:
        return None
    path = os.path.join(ROOT, "desktop", "assets", name)
    return path if os.path.isfile(path) else None


def write_linux_desktop_file(binary: str, icon: str | None) -> None:
    icon_line = f"Icon={icon}\n" if icon else ""
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Aplus Player\n"
        "Comment=Unofficial Aplus Education desktop client\n"
        f"Exec={shlex.quote(binary)}\n"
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

    print(f"Building Aplus Player desktop app for {system}...")

    workpath = os.path.join(ROOT, "build", "desktop")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--name", APP_NAME,
        "--distpath", DIST_DIR,
        "--workpath", workpath,
        "--specpath", workpath,
    ]
    if args.clean:
        cmd.append("--clean")
    cmd.append("--console" if args.console else "--windowed")
    cmd.append("--onedir" if args.onedir else "--onefile")

    # Flask resolves templates/static relative to the package; PyInstaller
    # unpacks data files into sys._MEIPASS, so ship them explicitly.
    for source, destination in (
        ("webapp/templates", "webapp/templates"),
        ("webapp/static", "webapp/static"),
    ):
        cmd += ["--add-data", os.path.join(ROOT, source) + os.pathsep + destination]

    # Blueprints and platform backends are imported dynamically.
    cmd += ["--collect-submodules", "webapp"]
    cmd += ["--collect-submodules", "player"]
    cmd += ["--collect-all", "webview"]
    if importlib.util.find_spec("qtpy"):
        cmd += ["--collect-submodules", "qtpy"]

    seed = None if args.no_seed_state else _find_seed_state(args.seed_state_db)
    if seed:
        cmd += ["--add-data", seed + os.pathsep + "."]
        print(f"[i] Bundling saved preferences from {seed}.")
        print("    This binary now contains local account state — don't share it.")

    icon = _icon(system)
    if icon:
        cmd += ["--icon", icon]

    cmd.append(os.path.join(ROOT, "desktop_main.py"))

    subprocess.run(cmd, cwd=ROOT, check=True)

    if system == "Linux":
        binary = os.path.join(
            DIST_DIR,
            APP_NAME if args.onedir else os.path.join(APP_NAME, APP_NAME),
        )
        write_linux_desktop_file(binary, icon)

    if args.deb:
        if system != "Linux":
            print("[!] .deb packages can only be built on Linux; skipping.")
        else:
            subprocess.run([
                sys.executable, os.path.join(ROOT, "desktop", "build_deb.py"),
                "--binary", binary,
                "--version", args.deb_version,
                "--output-dir", DIST_DIR,
            ], cwd=ROOT, check=True)

    print(f"\nBuild complete. Output is in {DIST_DIR}")
    if system == "Windows":
        print(f"  Executable: {os.path.join(DIST_DIR, APP_NAME + '.exe')}")
    elif system == "Darwin":
        print(f"  App bundle: {os.path.join(DIST_DIR, APP_NAME + '.app')}")
    else:
        print(f"  Binary: {os.path.join(DIST_DIR, APP_NAME)}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("Linux", "Darwin", "Windows"),
                        help="Assert which OS you expect to build for")
    parser.add_argument("--onedir", action="store_true",
                        help="Build a folder instead of a single file")
    parser.add_argument("--console", action="store_true",
                        help="Keep a console attached (useful for debugging)")
    parser.add_argument("--clean", action="store_true",
                        help="Clear PyInstaller caches before building")
    parser.add_argument("--seed-state-db",
                        help="State DB to bundle for first-run import")
    parser.add_argument("--no-seed-state", action="store_true",
                        help="Don't bundle local preferences into the binary")
    parser.add_argument("--deb", action="store_true",
                        help="Also build a .deb package (Linux only)")
    parser.add_argument("--deb-version",
                        default=os.environ.get("GITHUB_REF_NAME", "0.0.0"),
                        help="Version for the .deb (default: tag name or 0.0.0)")
    build(parser.parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
