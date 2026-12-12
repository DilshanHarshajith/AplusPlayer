"""Loopback WSGI server hosting the Flask app for the native window."""
import contextlib
import socket
import threading
import time
import urllib.request

from werkzeug.debug import DebuggedApplication
from werkzeug.serving import make_server


def free_port(host: str) -> int:
    """Ask the OS for a currently unused loopback port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


class LocalServer:
    """A small threaded WSGI server with a readiness probe and clean shutdown."""

    def __init__(self, app, host="127.0.0.1", port=0, debug=False):
        self.host = host
        self.port = port or free_port(host)
        wsgi_app = DebuggedApplication(app, evalex=True) if debug else app
        self._server = make_server(self.host, self.port, wsgi_app, threaded=True)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="aplus-desktop-server",
            daemon=True,
        )
        self.url = f"http://{self.host}:{self.port}/"

    def start(self, timeout: float = 10.0) -> None:
        self._thread.start()
        deadline = time.monotonic() + timeout
        probe = self.url + "static/css/style.css"
        last_error = None
        while time.monotonic() < deadline:
            try:
                with contextlib.closing(urllib.request.urlopen(probe, timeout=1)) as res:
                    if res.status == 200:
                        return
            except Exception as exc:  # noqa: BLE001 - server may not be up yet
                last_error = exc
            time.sleep(0.05)
        raise RuntimeError(f"Local server did not start: {last_error}")

    def shutdown(self) -> None:
        if self._thread.is_alive():
            self._server.shutdown()
            self._thread.join(timeout=2)

    def wait(self) -> None:
        """Keep a browser-fallback process alive until Ctrl+C."""
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            return
