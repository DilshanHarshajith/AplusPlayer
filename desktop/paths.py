"""Per-user data directory and first-run state import for the desktop wrapper.

Keeping state outside the application bundle matters for PyInstaller: the
bundle is replaced on every upgrade, while the SQLite store, session secret
and optional credentials must survive upgrades.

On first run we import saved preferences from (in order of preference):

1. ``APLUS_DESKTOP_IMPORT_DB`` if set,
2. ``<project>/data/aplus_state.db`` — the canonical store for source/Docker,
3. ``<project>/aplus_state.db`` — legacy default from older versions,
4. the copy bundled inside the executable by ``desktop/build.py``.

The legacy root file is only read for migration; nothing writes to it anymore.

If the target DB already exists but contains only empty/default preferences,
the real values and timestamps are merged in instead of being discarded.
"""
import os
import secrets
import shutil
import sqlite3
import sys

APP_NAME = "AplusPlayer"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL
)
"""

_UPSERT = """
INSERT INTO kv(key, value, updated_at) VALUES(?, ?, ?)
ON CONFLICT(key) DO UPDATE SET
  value=excluded.value, updated_at=excluded.updated_at
"""

_INSERT_OR_IGNORE = "INSERT OR IGNORE INTO kv(key, value, updated_at) VALUES(?, ?, ?)"


def project_root() -> str:
    """Directory holding the app sources (or the PyInstaller bundle root)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def user_data_dir() -> str:
    """Writable, per-user location for the database, secret and settings."""
    override = os.environ.get("APLUS_DESKTOP_DATA_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))

    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, APP_NAME)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(_SCHEMA)
    return conn


def _pref_rows(path: str) -> list:
    try:
        conn = _connect(path)
        try:
            return conn.execute(
                "SELECT key, value, updated_at FROM kv WHERE key LIKE 'pref:%'"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []


def _is_blank_pref(value: str) -> bool:
    # Values written by the UI as empty defaults should not beat real state.
    return str(value).strip() in ("", "{}", "[]", "true", "false", "null")


def _has_meaningful_prefs(path: str) -> bool:
    return any(not _is_blank_pref(value) for _, value, _ in _pref_rows(path))


def _copy_state(source: str, target: str) -> None:
    # SQLite WAL/SHM sidecars may hold the newest commits, so copy all three.
    for suffix in ("", "-wal", "-shm"):
        src = source + suffix
        if os.path.exists(src):
            shutil.copy2(src, target + suffix)


def _merge_state(source: str, target: str) -> None:
    try:
        source_conn = _connect(source)
        target_conn = _connect(target)
    except sqlite3.Error:
        return

    try:
        source_prefs = source_conn.execute(
            "SELECT key, value, updated_at FROM kv WHERE key LIKE 'pref:%'"
        ).fetchall()
        target_prefs = target_conn.execute(
            "SELECT value FROM kv WHERE key LIKE 'pref:%'"
        ).fetchall()

        # Only fill in preferences the target hasn't customised yet.
        if source_prefs and not any(not _is_blank_pref(v) for (v,) in target_prefs):
            target_conn.executemany(_UPSERT, source_prefs)

        # Timestamps are additive; never overwrite what the user already has.
        stamps = source_conn.execute(
            "SELECT key, value, updated_at FROM kv WHERE key LIKE 'timestamps:%'"
        ).fetchall()
        if stamps:
            target_conn.executemany(_INSERT_OR_IGNORE, stamps)
        target_conn.commit()
    except sqlite3.Error:
        pass  # A corrupt old DB must never stop the app from starting.
    finally:
        source_conn.close()
        target_conn.close()


def _candidate_state_dbs():
    seen = set()

    def add(path):
        if not path:
            return None
        path = os.path.abspath(os.path.expanduser(path))
        if path in seen:
            return None
        seen.add(path)
        return path

    configured = os.environ.get("APLUS_DESKTOP_IMPORT_DB")
    if configured:
        path = add(configured)
        if path:
            yield path

    root = project_root()
    for path in (
        os.path.join(root, "data", "aplus_state.db"),
        os.path.join(root, "aplus_state.db"),
        os.path.join(getattr(sys, "_MEIPASS", ""), "aplus_state.db"),
    ):
        path = add(path)
        if path:
            yield path


def _import_state(target: str) -> None:
    candidates = [
        path for path in _candidate_state_dbs()
        if os.path.isfile(path) and os.path.abspath(path) != os.path.abspath(target)
    ]
    if not candidates:
        return

    # Prefer the first DB with actual saved preferences over a blank one.
    source = next((p for p in candidates if _has_meaningful_prefs(p)), candidates[0])
    try:
        if not os.path.exists(target):
            _copy_state(source, target)
        else:
            _merge_state(source, target)
    except (OSError, sqlite3.Error):
        pass


def _secret_key(data_dir: str) -> str:
    path = os.path.join(data_dir, "secret.key")
    try:
        with open(path, encoding="utf-8") as handle:
            key = handle.read().strip()
        if key:
            return key
    except OSError:
        pass

    # Create with owner-only permissions where supported (POSIX).
    key = secrets.token_hex(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(key)
    except OSError:
        pass
    return key


def prepare_environment() -> str:
    """Point the web app at persistent state and return the data directory."""
    data_dir = user_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    _import_state(os.path.join(data_dir, "aplus_state.db"))

    os.environ.setdefault("APLUS_STATE_DB", os.path.join(data_dir, "aplus_state.db"))
    os.environ.setdefault("FLASK_SECRET_KEY", _secret_key(data_dir))

    # auth.py reads APLUS_ENV_FILE if present, so a private single-user setup
    # can keep credentials beside the database instead of in the install dir.
    env_file = os.path.join(data_dir, ".env")
    if os.path.isfile(env_file):
        os.environ.setdefault("APLUS_ENV_FILE", env_file)

    return data_dir
