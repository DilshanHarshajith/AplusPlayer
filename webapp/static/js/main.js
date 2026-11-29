// Main JavaScript file for Aplus Player Web UI

// ---------------------------------------------------------------------------
// Server-backed user preferences (replaces browser-only localStorage state)
// ---------------------------------------------------------------------------
// `window.APLUS_*` globals are injected by base.html from the logged-in
// Flask session, so the cache is ready synchronously before page scripts run.
// localStorage is now only an offline mirror and a one-time migration source;
// the SQLite store behind /api/preferences is the source of truth.
const PREF_URL = '/api/preferences';
const USER_KEY = window.APLUS_USER_KEY || '';

const DEFAULT_PREFERENCES = {
    watched_lessons: {},
    read_files: {},
    hidden_groups: {},
    hidden_courses: {},
    hide_watched: false,
    video_positions: {},
    live_times: {},
    live_reminders: {},
    hide_old_live: false,
    hidden_title_parts: {},
};

// Old localStorage keys -> new preference keys, used only for migration.
const LEGACY_KEY_MAP = {
    watched_lessons: 'aplus_watched_lessons',
    read_files: 'aplus_read_files',
    hidden_groups: 'aplus_hidden_groups',
    hidden_courses: 'aplus_hidden_courses',
    hide_watched: 'aplus_hide_watched',
    video_positions: 'aplus_video_positions',
    live_times: 'aplus_live_times',
    live_reminders: 'aplus_live_reminders',
    hide_old_live: 'aplus_hide_old_live',
    hidden_title_parts: 'aplus_hidden_title_parts',
};
const LEGACY_TITLE_KEY = 'aplus_hide_title_contains';
const LEGACY_OWNER_KEY = 'aplus_pref_import_owner';
const MIRROR_PREFIX = 'aplus_prefs_v2:';

const LIVE_TIMES_KEY = LEGACY_KEY_MAP.live_times;
const REMIND_KEY = LEGACY_KEY_MAP.live_reminders;

let PREFERENCES = normalizePreferences(window.APLUS_PREFS || {});
let pendingWrites = {};
let flushTimer = null;
let retryTimer = null;
let flushing = false;

function normalizePreferences(raw) {
    const out = {};
    Object.entries(DEFAULT_PREFERENCES).forEach(([key, fallback]) => {
        const value = raw && raw[key];
        if (typeof fallback === 'boolean') {
            out[key] = typeof value === 'boolean' ? value : fallback;
        } else {
            out[key] = (value && typeof value === 'object' && !Array.isArray(value)) ? value : {};
        }
    });
    return out;
}

function asObject(value) {
    return (value && typeof value === 'object' && !Array.isArray(value)) ? value : {};
}

function safeGetItem(key) {
    try { return localStorage.getItem(key); } catch (error) { return null; }
}
function safeSetItem(key, value) {
    try { localStorage.setItem(key, value); } catch (error) { /* blocked/full */ }
}
function safeRemoveItem(key) {
    try { localStorage.removeItem(key); } catch (error) { /* blocked/full */ }
}

// Mirror for offline use and account-scoped recovery; never read when the
// server has data for this account.
function writeMirror() {
    if (!USER_KEY) return;
    safeSetItem(MIRROR_PREFIX + USER_KEY, JSON.stringify(PREFERENCES));
}

function readLegacyPreferences() {
    const imported = {};
    Object.entries(LEGACY_KEY_MAP).forEach(([prefKey, legacyKey]) => {
        const raw = safeGetItem(legacyKey);
        if (raw == null) return;
        try {
            if (typeof DEFAULT_PREFERENCES[prefKey] === 'boolean') {
                imported[prefKey] = JSON.parse(raw) === true;
            } else {
                const value = JSON.parse(raw);
                if (value && typeof value === 'object' && !Array.isArray(value)) {
                    imported[prefKey] = value;
                }
            }
        } catch (error) { /* ignore malformed legacy values */ }
    });
    // The very old single-phrase title filter becomes the first chip.
    const phrase = String(safeGetItem(LEGACY_TITLE_KEY) || '').trim();
    if (phrase && !Object.keys(asObject(imported.hidden_title_parts)).length) {
        imported.hidden_title_parts = { [phrase.toLocaleLowerCase()]: true };
    }
    return imported;
}

function markAllChanged() {
    Object.keys(DEFAULT_PREFERENCES).forEach(key => { pendingWrites[key] = PREFERENCES[key]; });
    scheduleFlush();
}

function initializePreferences() {
    if (!USER_KEY) return;  // login page: no account to associate with

    if (window.APLUS_PREFS_HAS_DATA) {
        writeMirror();      // server is authoritative
        return;
    }

    // Server empty but this browser has a mirror for the same account —
    // restore it (e.g. after the server DB was rebuilt).
    const mirrorRaw = safeGetItem(MIRROR_PREFIX + USER_KEY);
    if (mirrorRaw) {
        try { Object.assign(PREFERENCES, normalizePreferences(JSON.parse(mirrorRaw))); }
        catch (error) { /* ignore corrupt mirror */ }
        writeMirror();
        markAllChanged();
        return;
    }

    // First visit for this account. Import legacy browser data only if it
    // hasn't already been claimed by a different account on this browser.
    const owner = safeGetItem(LEGACY_OWNER_KEY);
    if (!owner) {
        Object.assign(PREFERENCES, normalizePreferences(readLegacyPreferences()));
        Object.values(LEGACY_KEY_MAP).forEach(key => safeRemoveItem(key));
        safeRemoveItem(LEGACY_TITLE_KEY);
        safeSetItem(LEGACY_OWNER_KEY, USER_KEY);
    }
    writeMirror();
    markAllChanged();       // seed the server, even with empty defaults
}

function scheduleFlush() {
    writeMirror();
    if (flushTimer) clearTimeout(flushTimer);
    flushTimer = setTimeout(() => { flushTimer = null; flushPreferences(); }, 300);
}

function markChanged(key) {
    pendingWrites[key] = PREFERENCES[key];
    scheduleFlush();
}

async function flushPreferences() {
    if (flushTimer) { clearTimeout(flushTimer); flushTimer = null; }
    if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
    const keys = Object.keys(pendingWrites);
    if (!keys.length || !USER_KEY) { pendingWrites = {}; return; }

    const values = {};
    keys.forEach(key => { values[key] = PREFERENCES[key]; });
    pendingWrites = {};
    flushing = true;
    try {
        const response = await fetch(PREF_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ values }),
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
    } catch (error) {
        // Keep failed keys queued; a newer local value for the same key wins.
        keys.forEach(key => { if (!(key in pendingWrites)) pendingWrites[key] = values[key]; });
        if (!retryTimer) {
            retryTimer = setTimeout(() => { retryTimer = null; flushPreferences(); }, 5000);
        }
    } finally {
        flushing = false;
    }
}

async function refreshPreferences() {
    if (!USER_KEY || flushing || Object.keys(pendingWrites).length) return;
    try {
        const response = await fetch(PREF_URL, { cache: 'no-store' });
        if (!response.ok) return;
        const data = await response.json();
        const incoming = normalizePreferences(data && data.preferences);
        if (JSON.stringify(incoming) === JSON.stringify(PREFERENCES)) return;
        Object.keys(DEFAULT_PREFERENCES).forEach(key => { PREFERENCES[key] = incoming[key]; });
        writeMirror();
        window.dispatchEvent(new CustomEvent('aplus:preferences-updated', {
            detail: { preferences: PREFERENCES },
        }));
        toast('Preferences updated on another device — reload to see the latest changes', 6000);
    } catch (error) { /* offline: keep the cached values */ }
}

document.addEventListener('visibilitychange', () => {
    if (document.hidden) flushPreferences();
    else refreshPreferences();
});
window.addEventListener('pagehide', () => {
    const keys = Object.keys(pendingWrites);
    if (!keys.length || !USER_KEY) return;
    const values = {};
    keys.forEach(key => { values[key] = PREFERENCES[key]; });
    pendingWrites = {};
    try {
        navigator.sendBeacon(
            PREF_URL,
            new Blob([JSON.stringify({ values })], { type: 'application/json' }),
        );
    } catch (error) { /* best effort; the debounced fetch already tried */ }
});

initializePreferences();

// Logout function
async function logout() {
    try {
        const response = await fetch('/api/logout', {
            method: 'POST'
        });

        if (response.ok) {
            window.location.href = '/login';
        } else {
            console.error('Logout failed');
        }
    } catch (error) {
        console.error('Network error during logout:', error);
        // Even if the API call fails, clear the session locally
        window.location.href = '/login';
    }
}

// Watched-lesson tracking. The vendor API has no concept of a "watched"
// flag, so this is a per-account UI preference stored on this server.
function getWatchedLessons() {
    return asObject(PREFERENCES.watched_lessons);
}

function isLessonWatched(lessonId) {
    return !!getWatchedLessons()[lessonId];
}

function setLessonWatched(lessonId, watched) {
    const watchedLessons = getWatchedLessons();
    if (watched) {
        watchedLessons[lessonId] = true;
    } else {
        delete watchedLessons[lessonId];
    }
    markChanged('watched_lessons');
}

// Per-file read tracking for file lessons (a card may hold several
// attachments, each marked read independently). Stored as
// { [lessonId]: { [fileIndex]: true }, ... }. The lesson-level
// "watched" flag stays separate — the file viewer derives it from
// "all files read" (see lesson.html).
function getReadFiles(lessonId) {
    return asObject(asObject(PREFERENCES.read_files)[lessonId]);
}

function isFileRead(lessonId, fileIndex) {
    return !!getReadFiles(lessonId)[fileIndex];
}

function setFileRead(lessonId, fileIndex, read) {
    const all = asObject(PREFERENCES.read_files);
    const files = asObject(all[lessonId]);
    if (read) {
        files[fileIndex] = true;
    } else {
        delete files[fileIndex];
    }
    all[lessonId] = files;
    PREFERENCES.read_files = all;
    markChanged('read_files');
}

// Hidden lesson categories (the group chips on a course page). A hidden
// category keeps its chip visible but removes its lessons from the menu.
// Stored per course as { [courseId]: { [groupName]: true }, ... }.
function getHiddenGroups(courseId) {
    const all = asObject(PREFERENCES.hidden_groups);
    return asObject(all[courseId]);
}

function isGroupHidden(courseId, group) {
    return !!getHiddenGroups(courseId)[group];
}

function setGroupHidden(courseId, group, hidden) {
    const all = asObject(PREFERENCES.hidden_groups);
    const groups = asObject(all[courseId]);
    if (hidden) {
        groups[group] = true;
    } else {
        delete groups[group];
    }
    all[courseId] = groups;
    PREFERENCES.hidden_groups = all;
    markChanged('hidden_groups');
}

// Hidden courses on the courses menu. Stored as { [courseId]: title, ... }
// (the title lets the hidden list show names even if a course disappears from
// the API response). Synced per account instead of per browser.
function getHiddenCourses() {
    return asObject(PREFERENCES.hidden_courses);
}

function setCourseHidden(courseId, title, hidden) {
    const all = getHiddenCourses();
    if (hidden) {
        all[courseId] = String(title || 'Untitled Course');
    } else {
        delete all[courseId];
    }
    markChanged('hidden_courses');
}

function clearHiddenCourses() {
    PREFERENCES.hidden_courses = {};
    markChanged('hidden_courses');
}

// Option to remove watched lessons from the course menu.
function getHideWatched() {
    return PREFERENCES.hide_watched === true;
}

function setHideWatched(hide) {
    PREFERENCES.hide_watched = !!hide;
    markChanged('hide_watched');
}

// Last-watched-position tracking — lets the player resume where you left off.
// Don't bother saving/resuming right at the very start or very end of a video.
const POSITION_MIN_SECONDS = 5;
const POSITION_END_BUFFER_SECONDS = 15;

function getVideoPositions() {
    return asObject(PREFERENCES.video_positions);
}

function getVideoPosition(lessonId) {
    return getVideoPositions()[lessonId] || 0;
}

// `duration` (optional) avoids saving a position right at the tail end of
// the video, so a finished lesson starts over next time instead of resuming
// with only a few seconds left.
function setVideoPosition(lessonId, seconds, duration) {
    const positions = getVideoPositions();
    const nearEnd = duration && seconds >= duration - POSITION_END_BUFFER_SECONDS;
    if (seconds > POSITION_MIN_SECONDS && !nearEnd) {
        positions[lessonId] = seconds;
    } else {
        delete positions[lessonId];
    }
    PREFERENCES.video_positions = positions;
    markChanged('video_positions');
}

function clearVideoPosition(lessonId) {
    const positions = getVideoPositions();
    delete positions[lessonId];
    PREFERENCES.video_positions = positions;
    markChanged('video_positions');
}

// Utility function to show error messages
function showError(message) {
    const errorDiv = document.getElementById('error-message') || document.getElementById('lesson-error');
    if (errorDiv) {
        errorDiv.textContent = message;
        errorDiv.classList.remove('hidden');
    }
}

// Utility function to hide error messages
function hideError() {
    const errorDivs = document.querySelectorAll('.error-message');
    errorDivs.forEach(div => div.classList.add('hidden'));
}

// Utility function to show loading state
function showLoading() {
    const loadingDiv = document.getElementById('loading') || document.getElementById('course-loading') || document.getElementById('lesson-loading');
    if (loadingDiv) {
        loadingDiv.classList.remove('hidden');
    }
}

// Utility function to hide loading state
function hideLoading() {
    const loadingDivs = document.querySelectorAll('.loading-spinner');
    loadingDivs.forEach(div => div.classList.add('hidden'));
}

// Format date helper
function formatDate(dateString) {
    if (!dateString) return 'N/A';
    const date = new Date(dateString);
    return date.toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric'
    });
}

// Debounce function for search inputs
function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

// Check authentication status
async function checkAuth() {
    try {
        const response = await fetch('/api/user');
        if (response.status === 401) {
            window.location.href = '/login';
            return false;
        }
        return true;
    } catch (error) {
        console.error('Auth check failed:', error);
        return false;
    }
}

// Initialize tooltips or other UI components
document.addEventListener('DOMContentLoaded', function() {
    // Add any global initialization here

    // Smooth scroll for anchor links
    document.querySelectorAll('a[href^="#"]').forEach(anchor => {
        anchor.addEventListener('click', function (e) {
            const href = this.getAttribute('href');
            if (href !== '#') {
                e.preventDefault();
                const target = document.querySelector(href);
                if (target) {
                    target.scrollIntoView({
                        behavior: 'smooth'
                    });
                }
            }
        });
    });
});

// Shared helpers used by the live-class UI below
// HTML-escape helper for values interpolated into innerHTML
function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

const PREF_KEY_FOR_LEGACY_JSON = {
    [LEGACY_KEY_MAP.live_times]: 'live_times',
    [LEGACY_KEY_MAP.live_reminders]: 'live_reminders',
};

function readJSON(key, fallback) {
    const prefKey = PREF_KEY_FOR_LEGACY_JSON[key];
    return prefKey ? asObject(PREFERENCES[prefKey]) : fallback;
}
function writeJSON(key, value) {
    const prefKey = PREF_KEY_FOR_LEGACY_JSON[key];
    if (!prefKey) return;
    PREFERENCES[prefKey] = value;
    markChanged(prefKey);
}

// Small non-blocking message at the bottom of the screen
function toast(message, ms) {
    let box = document.getElementById('toast-box');
    if (!box) { box = document.createElement('div'); box.id = 'toast-box'; document.body.appendChild(box); }
    const t = document.createElement('div');
    t.className = 'toast'; t.textContent = message; box.appendChild(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, ms || 3500);
}


// ---------------------------------------------------------------------
// Live classes: status chip, countdown, reminders
// ---------------------------------------------------------------------
const LIVE_WINDOW_MIN = 180;   // how long a class is considered "live"
const LIVE_SOON_MIN = 10;      // "starting soon" / reminder lead time

function parseLiveDate(title) {
    const m = /(\d{4})[-\/.](\d{1,2})[-\/.](\d{1,2})/.exec(title || '');
    return m ? { y: +m[1], mo: +m[2], d: +m[3] } : null;
}

// Map of lowercased title fragment -> true when it is hiding lessons.
function getTitleParts() {
    return asObject(PREFERENCES.hidden_title_parts);
}

function setTitleParts(parts) {
    PREFERENCES.hidden_title_parts = parts || {};
    markChanged('hidden_title_parts');
}

function getTitleHideText() {
    const parts = getTitleParts();
    return Object.keys(parts).find(phrase => parts[phrase]) || '';
}

function setTitleHideText(text) {
    const phrase = String(text || '').trim().toLocaleLowerCase();
    setTitleParts(phrase ? { [phrase]: true } : {});
}

function getHideOldLive() {
    return PREFERENCES.hide_old_live === true;
}

function setHideOldLive(hide) {
    PREFERENCES.hide_old_live = !!hide;
    markChanged('hide_old_live');
}

// Titles are "2027 LIVE 11.28": 2027 is the exam year, 11.28 is the class
// date. parseLiveDate only understands YYYY-MM-DD, so also accept MM.DD /
// MM-DD / MM/DD here. Skip clock times like "7.30 pm".
function parseLiveClassDate(title) {
    const full = parseLiveDate(title);
    if (full) return full;
    const s = String(title || '');
    const m = /(?:^|[^\d])(\d{1,2})[.\/-](\d{1,2})(?!\d)/.exec(s);
    if (!m || /\s*[ap]\.?m/i.test(s.slice(m.index + m[0].length))) return null;
    const mo = +m[1], d = +m[2];
    return (mo >= 1 && mo <= 12 && d >= 1 && d <= 31) ? { mo: mo, d: d } : null;
}

// Title dates carry the exam year ("2027 LIVE 11.28" on 2026-11-28), so only
// the month/day is meaningful. Undated classes stay visible — they may be
// happening right now. Course classes all belong to the same calendar year.
function isOldLiveLesson(lesson, now) {
    now = now || new Date();
    const dt = parseLiveClassDate((lesson && lesson.title) || '');
    if (dt) {
        const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const day = new Date(now.getFullYear(), dt.mo - 1, dt.d);
        return day < today;
    }
    // Undated titles (e.g. "Paper live -10") still carry the vendor's
    // month/year — treat anything from an earlier month as old too.
    const month = Number((lesson || {}).month);
    const year = Number((lesson || {}).year);
    if (!Number.isFinite(month) || month < 1 || month > 12) return false;
    if (!Number.isFinite(year) || year > now.getFullYear()) return false;
    return year < now.getFullYear() || month < now.getMonth() + 1;
}
function parseLiveTime(title) {
    const s = String(title || '').replace(/\d{4}[-\/.]\d{1,2}[-\/.]\d{1,2}/g, ' ');
    let m = /\b(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\.?m\b/i.exec(s);          // 7 PM, 7.30 pm
    if (m) { let h = +m[1] % 12; if (/p/i.test(m[3])) h += 12; return { h: h, mi: +(m[2] || 0) }; }
    m = /\b([01]?\d|2[0-3]):([0-5]\d)\b/.exec(s);                             // 19:30
    return m ? { h: +m[1], mi: +m[2] } : null;
}
function getLiveTimes() { return readJSON(LIVE_TIMES_KEY, {}); }
function saveLiveTime(id, hhmm, asDefault) {
    const t = getLiveTimes();
    if (asDefault) t._default = hhmm; else t[id] = hhmm;
    writeJSON(LIVE_TIMES_KEY, t);
}
// state: live | soon | upcoming | future | today | ended | unknown
function liveInfo(lesson, now) {
    now = now || new Date();
    const title = lesson.title || '';
    const dt = parseLiveDate(title);
    if (!dt) return { state: 'unknown' };
    const times = getLiveTimes();
    let tm = parseLiveTime(title);
    if (!tm) {
        const v = times[lesson._id] || times._default;
        if (v) { const parts = v.split(':').map(Number); tm = { h: parts[0], mi: parts[1] }; }
    }
    const day = new Date(dt.y, dt.mo - 1, dt.d);
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const days = Math.round((day - today) / 864e5);
    if (!tm) {
        if (days < 0) return { state: 'ended' };
        return days === 0 ? { state: 'today', needsTime: true } : { state: 'future', days: days, needsTime: true };
    }
    const start = new Date(dt.y, dt.mo - 1, dt.d, tm.h, tm.mi);
    const diff = (start - now) / 60000;
    if (diff > LIVE_SOON_MIN) return { state: days > 0 ? 'future' : 'upcoming', start: start, days: days };
    if (diff > 0) return { state: 'soon', start: start };
    if (-diff < LIVE_WINDOW_MIN) return { state: 'live', start: start };
    return { state: 'ended', start: start };
}
function fmtClock(d) { return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); }
function liveLabel(i) {
    switch (i.state) {
        case 'live': return 'LIVE NOW';
        case 'soon': case 'upcoming': {
            const s = Math.max(0, Math.round((i.start - new Date()) / 1000));
            const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
            return 'Starts in ' + (h ? h + 'h ' + m + 'm' : m + 'm ' + String(x).padStart(2, '0') + 's');
        }
        case 'future': return i.days === 1 ? 'Tomorrow' + (i.start ? ' \u00b7 ' + fmtClock(i.start) : '') : 'In ' + i.days + ' days';
        case 'today': return 'TODAY';
        case 'ended': return 'Ended';
        default: return '';
    }
}
function liveChipHTML(l) {
    const info = liveInfo(l);
    if (info.state === 'unknown') return '<span class="live-chip unknown"><span class="live-dot"></span>LIVE</span>';
    return '<span class="live-chip ' + info.state + '" data-live-id="' + esc(l._id) + '" data-live-title="' + esc(l.title || '') +
           '"><span class="live-dot"></span><span class="live-text">' + esc(liveLabel(info)) + '</span></span>';
}
function startLiveTicker() {
    if (window.__liveTicker) return;
    window.__liveTicker = setInterval(() => {
        document.querySelectorAll('[data-live-id]').forEach(el => {
            const info = liveInfo({ _id: el.dataset.liveId, title: el.dataset.liveTitle });
            el.className = 'live-chip ' + info.state;
            const t = el.querySelector('.live-text'); if (t) t.textContent = liveLabel(info);
        });
    }, 1000);
}
function askLiveTime(lessonId) {
    return new Promise(resolve => {
        const cur = getLiveTimes();
        const modal = document.createElement('div');
        modal.className = 'timestamp-modal';
        modal.innerHTML = '<div class="timestamp-modal-content"><h3>Class start time</h3>' +
            '<div class="form-group"><label for="lt-input">Start time (your local time)</label>' +
            '<input type="time" id="lt-input" value="' + (cur[lessonId] || cur._default || '') + '"></div>' +
            '<label class="file-picker-select-all"><input type="checkbox" id="lt-default"> Use this time for all live classes</label>' +
            '<div class="timestamp-modal-buttons"><button class="btn btn-primary" id="lt-save">Save</button>' +
            '<button class="btn btn-secondary" id="lt-cancel">Cancel</button></div></div>';
        document.body.appendChild(modal);
        const close = v => { modal.remove(); resolve(v); };
        modal.querySelector('#lt-save').onclick = () => {
            const v = modal.querySelector('#lt-input').value;
            if (!v) { toast('Pick a time first'); return; }
            saveLiveTime(lessonId, v, modal.querySelector('#lt-default').checked); close(true);
        };
        modal.querySelector('#lt-cancel').onclick = () => close(false);
        modal.addEventListener('click', e => { if (e.target === modal) close(false); });
    });
}

// Reminders fire only while a tab of this app is open (no push server).
const _remTimers = {};
function getReminders() { return readJSON(REMIND_KEY, {}); }
function scheduleReminders() {
    Object.values(_remTimers).forEach(clearTimeout);
    const all = getReminders(), now = Date.now(); let dirty = false;
    Object.entries(all).forEach(([id, r]) => {
        if (r.start < now) { delete all[id]; dirty = true; return; }
        const delay = Math.max(0, r.start - LIVE_SOON_MIN * 60000 - now);
        if (delay > 2147483000) return;
        _remTimers[id] = setTimeout(() => {
            fireReminder(id, r);
            const a = getReminders(); delete a[id]; writeJSON(REMIND_KEY, a);
        }, delay);
    });
    if (dirty) writeJSON(REMIND_KEY, all);
}
function fireReminder(id, r) {
    if ('Notification' in window && Notification.permission === 'granted') {
        const n = new Notification('Live class starting soon', { body: r.title + '\nStarts at ' + fmtClock(new Date(r.start)) });
        n.onclick = () => { window.focus(); location.href = '/lesson/' + id + '?live=1'; };
    }
    toast('Live class starting soon: ' + r.title, 12000);
}
// Returns true when a reminder is now set, false when removed / not possible
async function toggleReminder(lesson) {
    const all = getReminders();
    if (all[lesson._id]) { delete all[lesson._id]; writeJSON(REMIND_KEY, all); scheduleReminders(); toast('Reminder removed'); return false; }
    const info = liveInfo(lesson);
    if (!info.start || info.state === 'live' || info.state === 'ended') { toast('Set the class start time first'); return false; }
    if ('Notification' in window && Notification.permission === 'default') {
        try { await Notification.requestPermission(); } catch (e) { /* ignore */ }
    }
    all[lesson._id] = { start: info.start.getTime(), title: lesson.title || 'Live class' };
    writeJSON(REMIND_KEY, all); scheduleReminders();
    toast(('Notification' in window && Notification.permission === 'granted')
        ? 'Reminder set - we will notify you 10 minutes before (keep a tab open)'
        : 'Reminder set - notifications are blocked, so you will see an in-app alert');
    return true;
}
document.addEventListener('DOMContentLoaded', scheduleReminders);

// Export functions for use in other scripts
window.AplusPlayer = {
    logout,
    showError,
    hideError,
    showLoading,
    hideLoading,
    formatDate,
    debounce,
    checkAuth,
    syncPreferences: refreshPreferences,
    isLessonWatched,
    setLessonWatched,
    getHideWatched,
    setHideWatched,
    getHideOldLive,
    setHideOldLive,
    isOldLiveLesson,
    getTitleHideText,
    setTitleHideText,
    getTitleParts,
    setTitleParts,
    getHiddenGroups,
    isGroupHidden,
    setGroupHidden,
    getHiddenCourses,
    setCourseHidden,
    clearHiddenCourses,
    getReadFiles,
    isFileRead,
    setFileRead,
    getVideoPosition,
    setVideoPosition,
    clearVideoPosition,
    esc,
    toast,
    liveInfo,
    liveLabel,
    liveChipHTML,
    startLiveTicker,
    askLiveTime,
    getReminders,
    toggleReminder
};
