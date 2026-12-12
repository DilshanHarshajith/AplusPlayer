"""Native desktop wrapper for the Aplus Player web UI.

The Flask app is unchanged: :mod:`desktop.launcher` starts it on a random
loopback port and shows it in a pywebview window, so the same UI works as a
standalone desktop application.
"""

__all__ = ["launcher", "paths", "server"]
