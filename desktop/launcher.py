"""Run the Aplus Player web UI inside a native desktop window.

The Flask app is served on a random loopback-only port and rendered by
pywebview (Qt WebEngine in the bundled Linux/Windows builds, WebKitGTK in the
system-package Linux build). If a WebView runtime is unavailable, the launcher
falls back to the user's default browser instead of leaving a windowless
process running.
"""
import argparse
import logging
import os
import sys
import traceback
import webbrowser

try:
    from .paths import prepare_environment
    from .paths import user_data_dir
    from .server import LocalServer, free_port
except ImportError:  # frozen entry point imports desktop_main at bundle root
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from desktop.paths import prepare_environment
    from desktop.paths import user_data_dir
    from desktop.server import LocalServer, free_port


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Aplus Player desktop app")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Loopback host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0,
                        help="Port to use; 0 picks a free one (default: 0)")
    parser.add_argument("--no-window", action="store_true",
                        help="Skip the native window and open in your browser")
    parser.add_argument("--print-url", action="store_true",
                        help="Print the local URL on startup")
    parser.add_argument("--debug", action="store_true",
                        help="Enable Flask's debugger and WebView dev tools")
    return parser.parse_args(argv)


def _write_url_file(data_dir: str, url: str) -> None:
    try:
        path = os.path.join(data_dir, "desktop-url.txt")
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(url + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        logging.error("Could not write desktop URL file: %s", exc)


def _configure_logging(data_dir: str) -> None:
    """Give a windowed build somewhere to record startup failures.

    PyInstaller ``--windowed`` builds have no console on every platform, so
    exceptions during WebView startup would otherwise vanish. Keep the log
    next to the state database and mirror stdout/stderr into it when they
    are missing (pythonw/AplusPlayer.exe).
    """
    log_path = os.path.join(data_dir, "AplusPlayer.log")
    try:
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        log_file = None

    if log_file is not None:
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

        def _hook(exc_type, exc, tb):
            traceback.print_exception(exc_type, exc, tb, file=log_file)
            log_file.flush()
            if sys.stderr is not log_file:
                traceback.print_exception(exc_type, exc, tb)

        sys.excepthook = _hook
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            stream=log_file,
        )
        logging.info("Aplus Player starting (frozen=%s, platform=%s)",
                     bool(getattr(sys, "frozen", False)), sys.platform)


def _configure_linux_webengine() -> None:
    """Work around Chromium sandbox restrictions on modern Linux distros.

    Ubuntu 23.10+ (and other distributions) restrict unprivileged user
    namespaces via AppArmor. The bundled QtWebEngine binary has no setuid
    sandbox helper, so Chromium refuses to start and the app appears to do
    nothing after installation. Disabling the sandbox inside our own
    packaged runtime is the standard fix for desktop bundles. Callers can
    still override the flags through QTWEBENGINE_CHROMIUM_FLAGS.
    """
    if not sys.platform.startswith("linux"):
        return
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--no-sandbox" not in flags.split():
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --no-sandbox").strip()


def _preferred_gui() -> str | None:
    """Pick a WebView backend deliberately instead of relying on probing.

    The bundled Linux build ships QtWebEngine. The .deb is intentionally thin
    and uses the distro's WebKitGTK (with PyGObject), so there is no qtpy to
    detect. ``APLUS_DESKTOP_GUI`` lets an administrator/tester force a
    backend when a machine has more than one installed.
    """
    requested = os.environ.get("APLUS_DESKTOP_GUI", "").strip().lower()
    if requested in ("qt", "gtk", "cef", "mshtml", "edgechromium"):
        return requested
    if sys.platform.startswith("linux"):
        try:
            import qtpy  # noqa: F401 - bundled build with QtWebEngine
            return "qt"
        except ImportError:
            pass
        try:
            import gi  # noqa: F401 - system WebKitGTK package
            return "gtk"
        except ImportError:
            return None
    return None


def _patch_qt_download_handler() -> None:
    """Teach pywebview's Qt backend the Qt6 download API.

    pywebview 6.2.x still calls ``QWebEngineDownloadItem.setPath()``, which
    was removed in Qt 6 in favour of ``setDownloadDirectory()`` +
    ``setDownloadFileName()``. Without this, the handler raises
    ``AttributeError`` and the download is never accepted, so nothing is
    written to disk. We also use the server's suggested filename (from
    ``Content-Disposition``) instead of the bare URL path, which has no
    extension.
    """
    try:
        from webview.platforms import qt as qt_backend
        from PyQt6.QtCore import QStandardPaths
        from PyQt6.QtWidgets import QFileDialog
    except Exception:  # noqa: BLE001 - not the Qt backend, or no Qt6
        return

    def on_download_requested(self, download):  # noqa: ANN001
        suggested = ""
        getter = getattr(download, "suggestedFileName", None)
        if getter is not None:
            suggested = getter() or ""
        suggested = suggested or os.path.basename(download.url().path()) or "download"
        download_dir = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        initial = os.path.join(download_dir, suggested) if download_dir else suggested
        extension = os.path.splitext(suggested)[1]
        name_filter = f"*{extension}" if extension else "*.*"

        caption = getattr(self, "localization", {}).get(
            "global.saveFile", "Save file")
        path, _ = QFileDialog.getSaveFileName(
            self, caption, initial, name_filter
        )
        if not path:
            download.cancel()
            return

        directory, filename = os.path.split(path)
        if extension and not os.path.splitext(filename)[1]:
            filename += extension
        if hasattr(download, "setDownloadDirectory"):
            download.setDownloadDirectory(directory or download_dir or os.getcwd())
            download.setDownloadFileName(filename)
        else:  # Qt 5 fallback
            download.setPath(os.path.join(directory or os.getcwd(), filename))
        download.accept()

    qt_backend.BrowserView.on_download_requested = on_download_requested


def _open_window(server: LocalServer, data_dir: str, debug: bool) -> bool:
    try:
        import webview
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"[!] pywebview is unavailable ({exc}).", file=sys.stderr)
        return False

    # pywebview cancels downloads unless this is enabled. With it on, the Qt,
    # GTK and WebView2 backends all show a native "Save as" dialog, so the
    # user chooses where lesson downloads go instead of losing them silently.
    webview.settings["ALLOW_DOWNLOADS"] = True

    try:
        window = webview.create_window(
            "Aplus Player", server.url,
            width=1280, height=820, min_size=(900, 600), resizable=True,
        )
        # Closing the window must also stop the local WSGI server thread.
        window.events.closed += server.shutdown
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"[!] Native window failed ({exc}).", file=sys.stderr)
        return False

    storage_path = os.path.join(data_dir, "webview")
    gui = _preferred_gui()
    start_args = {"gui": gui} if gui else {}
    if gui == "qt":
        _patch_qt_download_handler()

    try:
        webview.start(debug=debug, private_mode=False,
                      storage_path=storage_path, **start_args)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"[!] Native window failed ({exc}); using your browser instead.",
              file=sys.stderr)
        return False
    return True


def main(argv=None) -> int:
    args = parse_args(argv)
    server_port = args.port or free_port(args.host)
    server_url = f"http://{args.host}:{server_port}/"

    # Write both the data-directory marker and URL before environment
    # preparation. This lets smoke tests distinguish launch failures from app
    # initialization failures.
    data_dir = user_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    _write_url_file(data_dir, server_url)
    try:
        with open(os.path.join(data_dir, "AplusPlayer.log"), "a",
                  encoding="utf-8") as handle:
            handle.write(f"Aplus Player bootstrap: port={server_port}\n")
            handle.flush()
    except OSError:
        pass

    data_dir = prepare_environment()
    _configure_logging(data_dir)
    _configure_linux_webengine()

    try:
        from webapp import create_app
        app = create_app()
    except (Exception, SystemExit) as exc:
        logging.exception("Aplus Player failed to initialize: %s", exc)
        raise

    server = LocalServer(app, host=args.host, port=server_port, debug=args.debug)
    # Keep the URL file as an atomic handoff for already-running processes.
    _write_url_file(data_dir, server.url)
    server.start()

    if args.print_url or args.no_window:
        print(f"Aplus Player: {server.url}", flush=True)

    try:
        if not args.no_window and _open_window(server, data_dir, args.debug):
            return 0

        if not args.no_window:
            webbrowser.open(server.url)
        server.wait()
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
