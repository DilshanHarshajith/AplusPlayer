"""Run the Aplus Player web UI inside a native desktop window.

The Flask app is served on a random loopback-only port and rendered by
pywebview. If a WebView runtime is unavailable, the launcher falls back to the
user's default browser instead of leaving a windowless process running.
"""
import argparse
import os
import sys
import webbrowser

try:
    from .paths import prepare_environment
    from .server import LocalServer
except ImportError:  # frozen entry point imports desktop_main at bundle root
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from desktop.paths import prepare_environment
    from desktop.server import LocalServer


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
        with open(os.path.join(data_dir, "desktop-url.txt"), "w",
                  encoding="utf-8") as handle:
            handle.write(url + "\n")
    except OSError:
        pass


def _open_window(server: LocalServer, data_dir: str, debug: bool) -> bool:
    try:
        import webview
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"[!] pywebview is unavailable ({exc}).", file=sys.stderr)
        return False

    # pywebview cancels downloads unless this is enabled. With it on, the Qt
    # and WebView2 backends both show a native "Save as" dialog, so the user
    # chooses where lesson downloads go instead of losing them silently.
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
    gui = {}
    if sys.platform.startswith("linux"):
        # pywebview's GTK backend needs system gir packages that most distros
        # don't ship by default; the bundled Qt backend works everywhere.
        try:
            import qtpy  # noqa: F401 - selects the Qt backend
            gui["gui"] = "qt"
        except ImportError:
            pass

    try:
        webview.start(debug=debug, private_mode=False,
                      storage_path=storage_path, **gui)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"[!] Native window failed ({exc}); using your browser instead.",
              file=sys.stderr)
        return False
    return True


def main(argv=None) -> int:
    args = parse_args(argv)
    data_dir = prepare_environment()

    from webapp import create_app
    app = create_app()

    server = LocalServer(app, host=args.host, port=args.port, debug=args.debug)
    server.start()
    _write_url_file(data_dir, server.url)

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
