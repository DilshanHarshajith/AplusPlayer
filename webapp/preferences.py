"""Per-account UI preferences, stored on the server instead of localStorage.

The browser keeps a small in-memory cache (hydrated from ``/api/preferences``
at page load) so all the existing synchronous helper functions keep working.
This module owns the server-side source of truth: one SQLite row per
``pref:<mobile>:<key>`` via :mod:`webapp.store`.

Routes
------
``GET  /api/preferences``      full preference object for the logged-in user
``POST /api/preferences``      merge/update one or more preference keys

The context processor injects the same data into every rendered page so the
cache is ready *before* page scripts run — no loading flash or async race.
"""
import copy
import json

from flask import (Blueprint, jsonify, request, session)

from . import store
from .decorators import login_required_api

bp = Blueprint("preferences", __name__)

# Keys mirror the old localStorage keys, but are named in neutral terms.
# Only these are accepted from the client; everything else is ignored.
DEFAULTS = {
    "watched_lessons": {},        # { [lessonId]: true }
    "read_files": {},             # { [lessonId]: { [fileIndex]: true } }
    "hidden_groups": {},          # { [courseId]: { [groupName]: true } }
    "hidden_courses": {},         # { [courseId]: title }
    "hide_watched": False,
    "video_positions": {},        # { [lessonId]: seconds }
    "live_times": {},             # { [lessonId|'_default']: 'HH:MM' }
    "live_reminders": {},         # { [lessonId]: { start, title } }
    "hide_old_live": False,
    "hidden_title_parts": {},     # { [lowercased fragment]: bool }
}

# Guard against a buggy or hostile client writing unbounded JSON blobs.
MAX_VALUE_CHARS = 500_000


def current_user() -> str:
    """Account identifier used to namespace every preference row."""
    return session.get("mobile") or ""


def get_for_user() -> tuple:
    """Return ``(preferences, has_stored_data)`` for the current account."""
    stored = store.get_preferences(current_user())
    values = {key: copy.deepcopy(default) for key, default in DEFAULTS.items()}
    for key, value in stored.items():
        if key in values and _is_valid(key, value):
            values[key] = value
    return values, bool(stored)


def _is_valid(key, value) -> bool:
    """Validate an incoming value against the shape of its default."""
    expected = DEFAULTS.get(key)
    if expected is None:
        return False
    if isinstance(expected, bool):
        return isinstance(value, bool)
    if not isinstance(value, dict):
        return False
    try:
        return len(json.dumps(value)) <= MAX_VALUE_CHARS
    except (TypeError, ValueError):
        return False


def update_for_user(values: dict) -> dict:
    """Persist valid keys and return just the keys that were saved."""
    accepted = {
        key: value for key, value in values.items() if _is_valid(key, value)
    }
    store.put_preferences(current_user(), accepted)
    return accepted


def inject_preferences() -> dict:
    """Make preferences available to every template (see base.html)."""
    if "token" not in session:
        return {
            "aplus_preferences": {},
            "aplus_preferences_has_data": False,
            "aplus_user_key": "",
        }
    values, has_data = get_for_user()
    return {
        "aplus_preferences": values,
        "aplus_preferences_has_data": has_data,
        "aplus_user_key": current_user(),
    }


@bp.route("/api/preferences", methods=["GET"])
@login_required_api
def api_get_preferences():
    """Return the logged-in user's full preference object."""
    values, _ = get_for_user()
    return jsonify({"preferences": values, "user": current_user()})


@bp.route("/api/preferences", methods=["POST"])
@login_required_api
def api_save_preferences():
    """Merge incoming preference values. Accepts ``{values: {...}}`` or a
    single ``{key, value}`` pair.
    """
    if not current_user():
        return jsonify({"error": "No account is logged in"}), 400

    data = request.get_json(silent=True) or {}
    values = data.get("values")
    if values is None and "key" in data:
        values = {data["key"]: data.get("value")}
    if not isinstance(values, dict):
        return jsonify({"error": "values must be an object"}), 400

    saved = update_for_user(values)
    return jsonify({"success": True, "preferences": saved})
