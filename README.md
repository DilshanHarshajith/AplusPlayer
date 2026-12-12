# Aplus Player — Web UI

Unofficial interoperability client for **apluseducation.lk**, exposed as a
Flask web app. Built for **personal use with your own paid account** — it
authenticates as you, requests only what your token authorizes, and enforces
every server-side rule the official app does.

## What's different from the official site

Things you'll notice as you use the app:

- **Download lessons** — save a video as `.mp4` (or `.ts`) in the quality you
  choose, with a progress bar and a Cancel button. You can start a download
  straight from the course list, without opening the lesson first.
- **Hide a course** — click the **✕** on its card. Hidden courses can be brought
  back from **Hidden courses (N)** at the top of the page.
- **Hide a whole category** — right-click a category chip on a course page to
  hide all lessons in it; right-click again to restore them.
- **Hide lessons by title** — type a phrase into **Add title text...** and press
  Enter, then right-click its chip to hide or unhide matching lessons.
- **Hide watched lessons** — tick **Hide watched** to remove lessons you've
  already finished. Use the checkbox on a card or in the player to mark one as
  watched.
- **More ways to find things** — year, month, and category filters, lessons
  grouped by month, and a separate **Live** tab for live/Zoom classes with a
  **Hide old live classes** switch. Purchase-locked lessons are left out.
- **Better video controls** — pick a quality, change speed from 0.5× to 4×,
  use keyboard shortcuts (Space, F, ↑/↓, T), and resume automatically where you
  left off.
- **Timestamps** — add a note and color at any point in a video, edit or delete
  them later, and click one to jump straight back to that moment.
- **File lessons** — PDFs and other attachments open in the browser with a tab
  for each file, a "mark as read" checkbox per file, and a download button for
  each one.
- **Settings follow your account** — hidden courses, hidden categories, hidden
  title phrases, watched and read state, and playback positions are saved for
  your account, so they're there when you use another browser or device.
- **Use it anywhere** — it runs in a normal web browser on Linux, macOS,
  Windows, and phones/tablets, not only in the official desktop app.

## How it works

The official app is an Electron shell whose remote renderer talks to a
GraphQL backend and plays AES-protected HLS video. This project reimplements
that flow as two Python packages: `player/` (pure site/API interaction and
lesson processing — no Flask) and `webapp/` (the Flask web UI, including
streaming/proxy routes):

```
loginStudent (mobile+password) ──> JWT
MyCourses / GetCourseDetails   ──> pick course + lesson
GetLessonDetails               ──> link_params
GetLessonContent               ──> {key, hash}  (encrypted lesson metadata)
       │
       ▼  local decrypt chain (recovered from the official app)
AES-256-CBC unwrap ──> playback URL, per-lesson Bearer token,
                       playback_key/playback_sec/playback_hash
OTP byte-subtraction  ──> intermediate key material
AES-256-CBC unwrap    ──> 16-byte HLS video key (verified vs real segment)
       │
       ▼
either:
  browser HLS playback (via the built-in proxy routes)     or   MP4/TS download
    - decrypts playlists (CDN serves them hex-wrapped)          - fetches every segment
    - serves the reconstructed key at /api/proxy/video.key       - decrypts each with the
    - injects Authorization: Bearer on every upstream request      verified AES key
    - rewrites playlist URLs to point back at the proxy          - streams a single file to
                                                                     the browser, remuxing to
                                                                     .mp4 via ffmpeg if available
```

## Project layout

```
AplusPlayer.py      entrypoint — python3 AplusPlayer.py [--host] [--port] [--debug]
desktop_main.py     entrypoint for the native desktop app / PyInstaller build
requirements.txt
requirements-desktop.txt

desktop/                   native desktop wrapper (same Flask app, no rewrite)
├── launcher.py            starts a loopback WSGI server + pywebview window
├── server.py              threaded local server with readiness/shutdown
├── paths.py               per-user data dir, persisted secret, state migration
├── build.py               PyInstaller build helper (Linux / Windows)
├── build_deb.py           builds a Debian/Ubuntu .deb from the Linux binary
├── install-linux.sh       user-level installer for the Linux tar.gz
└── assets/                    black-&-white "A+" logo (SVG + PNG + .ico + .icns,
                             shared by every platform's release)
.github/workflows/build-desktop.yml   builds and publishes releases on tag push

player/                 lesson processing + site/API interaction — no Flask
├── __init__.py
├── config.py            endpoints, device model, crypto key ids, UA
├── crypto.py             AES-CBC + OTP decrypt routines
├── api.py                 GraphQL client (login, courses, lessons)
├── session.py              PlaybackSession — resolves + verifies the video key
├── streaming.py             playlist decrypt/rewrite logic for the HLS proxy
└── download_engine.py        segment fetch/decrypt/remux logic for downloads

webapp/                 everything HTTP-facing — pages, JSON API, streaming
├── __init__.py           Flask application factory; registers all blueprints
├── auth.py                login page + login/logout + auth-status API
├── courses.py              home redirect, course listing, course details
├── lessons.py               lesson page, lesson details, playback prepare,
│                            and Zoom live-link discovery endpoints
├── downloads.py              streams a download, using player/download_engine.py
├── proxy.py                   HLS proxy routes, using player/streaming.py
├── store.py                    shared SQLite KV store (user-scoped, worker-safe)
├── decorators.py                login_required_page / login_required_api guards
├── errors.py                     404/500 error handlers
├── static/
│   ├── css/style.css
│   └── js/main.js
└── templates/
    ├── base.html
    ├── login.html
    ├── courses.html
    ├── course.html
    ├── lesson.html
    └── error.html
```

The split is by what the code touches, down to the function level:
`player/` never imports Flask and never sees an HTTP request — it only does
GraphQL calls, decryption, playlist processing, and segment/remux work.
`webapp/` is every Flask blueprint; `downloads.py` and `proxy.py` in
particular are now thin HTTP wrappers — they handle routing, auth, request/
response objects, and progress polling, but delegate all the actual
CDN-fetching/decrypting/remuxing work to `player/download_engine.py` and
`player/streaming.py`.

## Desktop app (Linux / Windows)

The web UI can also run as a standalone desktop application. A small wrapper
starts the unchanged Flask app on a random loopback-only port and shows it in
a native window (pywebview). Nothing is exposed to your LAN: only the local
machine can reach the server.

Run it from source:

```bash
pip install -r requirements-desktop.txt
python3 desktop_main.py                 # native window
python3 desktop_main.py --print-url     # window + show the local URL
python3 desktop_main.py --no-window     # open in your browser instead
```

The Linux `.deb` is deliberately **thin**: it ships the app and a private copy
of pywebview, then uses the distribution's Python, GTK and WebKitGTK — the
same idea as Windows using the system WebView2 runtime. The package is only a
couple of hundred kilobytes and inherits the OS security updates for the
browser engine.
The portable `.tar.gz` bundles Qt WebEngine instead, so it also works on
distros without the right WebKit packages. On Windows the native window needs
the Edge WebView2 runtime (preinstalled on Windows 11 and most Windows 10
installs). If no WebView runtime can start, the launcher writes the reason to
`AplusPlayer.log` in the data directory and opens the UI in your default
browser instead.

Lesson downloads are streamed by the native WebView download manager: clicking
**Download** opens a **Save as** dialog (Windows, Qt and WebKitGTK backends) and
writes straight to disk. The page keeps polling server-side progress, but the
video is never buffered as a JavaScript blob — that used to exhaust the
WebView2 renderer on large files and made downloads silently fail on Windows.
The Windows build embeds a static ffmpeg so downloads are saved as MP4; the
Linux `.deb` recommends the distro's ffmpeg, `gstreamer1.0-libav` and
`gstreamer1.0-plugins-bad` (install them for MP4 output and H.264/AAC playback,
otherwise the raw `.ts` stream is saved). Set `APLUS_FFMPEG` to use a specific
binary.

Linux desktop bundles disable the Chromium sandbox inside their own Qt runtime
(`QTWEBENGINE_CHROMIUM_FLAGS=--no-sandbox`), because Ubuntu 23.10+ and other
distros now restrict unprivileged user namespaces. Without that, the installed
app could exit before showing a window. The thin `.deb` uses WebKitGTK and is
not affected. `APLUS_DESKTOP_GUI=qt|gtk` can force a backend on machines that
have both installed.

Build a local binary for the current OS:

```bash
python3 -m pip install -r requirements-desktop.txt
python3 desktop/build.py --no-seed-state          # single file in dist/desktop/
python3 desktop/build.py --onedir --no-seed-state # folder build (Windows default)
python3 desktop/build.py --no-seed-state --deb    # also build the thin .deb (Linux)

# Optional: package the self-contained PyInstaller binary instead of the
# thin system-WebKitGTK .deb.
python3 desktop/build_deb.py --bundled --version 1.2.3 \
  --binary dist/desktop/AplusPlayer
```

The build helper bundles `webapp/templates`, `webapp/static`, the Python
packages, and the WebView backend. The PyInstaller spec it generates also
trims non-essential Qt WebEngine payload (all Chromium UI locales except
English, the DevTools bundle, QML modules, and unused Qt plugins), cutting the
Linux single-file build by roughly a third (the folder build by about 200 MB).
Add `--seed-state-db path/to/aplus_state.db` to bake saved preferences into a
**private** build for your own machine; the default is to import a local state
DB if one exists, so always pass `--no-seed-state` for binaries you intend to
share. PyInstaller cannot cross-compile — build Linux on Linux and Windows on
Windows.

The `.deb` uses the tag name as its version (leading `v` removed); override it
locally with `--deb-version 1.2.3`. It installs the sources under
`/usr/share/aplusplayer`, adds `/usr/bin/AplusPlayer`, and registers a desktop
launcher and icon. Its `Depends:` line pulls in `python3-gi`,
`gir1.2-webkit2-4.1` and the Python libraries, so `apt install ./aplusplayer_*.deb`
sets everything up.

State (SQLite store, session secret, optional `.env` credentials, and WebView
storage) lives outside the executable in `%APPDATA%\AplusPlayer` on Windows and
`$XDG_DATA_HOME/AplusPlayer` (or `~/.local/share/AplusPlayer`) on Linux, so it
survives upgrades. Override it with `APLUS_DESKTOP_DATA_DIR`. On first run,
saved preferences are imported from `data/aplus_state.db` / `aplus_state.db`
(or `APLUS_DESKTOP_IMPORT_DB`).

### Automatic tag builds

Pushing any tag runs `.github/workflows/build-desktop.yml`, which builds both
targets, uploads the archives as workflow artifacts, and attaches them to the
tag's GitHub Release:

- `AplusPlayer-linux-x86_64.tar.gz` — the self-contained Qt binary plus
  `install.sh`, which installs it under `~/.local/share/AplusPlayer` and
  creates a desktop launcher
- `aplusplayer_<version>_amd64.deb` — the thin, sub-megabyte Debian/Ubuntu
  package that uses the system WebKitGTK (recommended on Ubuntu/Debian)
- `AplusPlayer-windows-x86_64.zip` — the `AplusPlayer` folder containing
  `AplusPlayer.exe` and its DLLs (bundled ffmpeg)

```bash
# Linux, option 1: .deb (system-wide)
sudo apt install ./aplusplayer_1.2.3_amd64.deb

# Linux, option 2: user-level install from the tarball
tar -xzf AplusPlayer-linux-x86_64.tar.gz
cd dist/desktop   # or wherever you extracted it
./install.sh
```

On Windows, extract the ZIP keeping the `AplusPlayer` folder intact and run
`AplusPlayer\AplusPlayer.exe` — the DLLs next to it are required. If the
WebView2 runtime is missing, Windows will prompt you to install it (or the app
opens in your browser).

> **Smart App Control / SmartScreen:** Windows builds are folder builds with
> UPX disabled and a version resource, which avoids the false-positive blocks
> and `Failed to load Python DLL ... Invalid access to memory location`
> launch failure of the old UPX-packed single-file build (that one unpacked
> `python312.dll` into `%TEMP%\_MEIxxxxxx` on every start). Builds are still
> **unsigned**, so a copy downloaded from the internet may be blocked until
> you allow it ("More info" → "Run anyway", or unblock the downloaded ZIP via
> Properties) — only a paid code-signing certificate removes that prompt
> entirely.

Release builds always use `--no-seed-state`, so they contain no local account
data. The workflow can also be triggered manually from the Actions tab.

## Requirements

- Python 3.10+ (Linux, macOS, or Windows 10/11)
- `pip install -r requirements.txt`
- `ffmpeg` (optional) — only used to remux downloaded lessons from `.ts` to
  `.mp4`; without it, downloads are served as raw `.ts` files (playable in
  mpv/VLC and most players). The Windows desktop build bundles ffmpeg and the
  Linux `.deb` recommends the distro package.

## Setup

Keep `AplusPlayer.py`, the `webapp/` package, and the `player/` package
together in the same directory.

Credentials are entered directly on the web login page — every user logs in
with their own Aplus account.

For a **private, single-user** instance (e.g. Docker on your own PC) you can
instead save your credentials in `.env`:

```bash
cp .env.example .env
# set APLUS_MOBILE and APLUS_PASSWORD in .env
docker compose up -d          # recreates the container with the new variables
```

The app then signs in automatically whenever a session is missing. Logging out
shows the login form again, but it keeps a **Login as &lt;mobile&gt;** button
that signs back in with the saved credentials in one click — you don't have to
type the password again. The button is only shown when both variables are set;
real environment variables override values in `.env` (so a plain
`python3 AplusPlayer.py` run picks them up too). Keep `.env` private: it is
git-ignored and excluded from the Docker image, but anyone with access to the
host filesystem can read it. Do not use this on shared or public deployments —
leave both variables unset there so every user logs in with their own account.

## Usage

```bash
python3 AplusPlayer.py                          # http://127.0.0.1:5000
python3 AplusPlayer.py --host 0.0.0.0 --port 8080 --debug
```

After logging in you're taken straight to your courses page, where you can:
- Browse all your enrolled courses
- Watch lessons in-browser (auto-prepared, HLS via `webapp/proxy.py`)
- Download lessons as `.mp4`/`.ts` (via `webapp/downloads.py`), with a live
  progress bar and cancel support
- Hide a course from the courses menu with the small **✕** button in the
  top-right corner of its card. Use **Hidden courses (N)** at the top of the
  page to see what's hidden and unhide individual courses (or all of them).
  This display preference is saved per account on the server.
- Hide lesson categories on a course page by right-clicking a category chip.
  The chip stays visible but blurred, while every video in that category is
  removed from the list. Right-click again to restore it; hidden categories are
  remembered per course per account on the server.
- Tick "Hide watched" in the course filters to leave out lessons you've marked
  as watched. The choice is remembered per account on the server.
- Type text into **Add title text...** (for example `විභාග ගැටලු`) and press
  Enter: each phrase becomes a chip, and you can add as many as you like.
  Adding a chip does not hide anything by itself — right-click it to hide or
  unhide matching lessons in both tabs (blurred = hiding). Use the chip's
  **× Remove** button to delete a phrase. Chips are remembered per account on
  the server.
- **Live / Zoom classes** live in their own **Live** tab; the **Recordings**
  tab contains only recorded lessons. Zoom classes carry status chips (LIVE
  NOW, starting soon, today / upcoming). The **Get Zoom link** button tries to
  obtain your personal join URL using the same "Get Link" flow as the official
  site, but the vendor may not return one; it reports an error in that case.
  Vendor `LIVE_STREAM` lessons instead play their unencrypted HLS stream
  directly in the player.
  **Hide old live classes** on the Live tab removes classes whose title date
  has passed (or, for undated titles, whose course month is before this month).
  Classes with no date at all stay visible. It's remembered per account on the
  server.
  Countdowns and the **Set start time** / **Remind me** controls only appear for
  titles with a full `YYYY-MM-DD` date. When available, **Set start time** lets
  you enter the time in your local time — optionally as the default for all
  live classes — and **Remind me** schedules a browser notification 10 minutes
  before class; a tab of the app must stay open because there is no push
  server. Times and reminders are stored per account on the server, but the
  timer itself still needs an open tab. Live classes aren't downloadable, so
  their Download button is hidden.

### Windows (native)

The app runs natively on Windows 10/11. From a terminal in the project directory:

```powershell
py -3 -m pip install -r requirements.txt
py -3 AplusPlayer.py                          # http://127.0.0.1:5000
py -3 AplusPlayer.py --host 0.0.0.0 --port 8080 --debug
```

Notes:

- `python3` in the commands above is the Linux/macOS spelling; Windows uses the
  `py -3` launcher (or plain `python`, if it points to Python 3.10+). The
  `#!/usr/bin/env python3` shebang in `AplusPlayer.py` is ignored on Windows, so
  invoke the file through `py` as shown.
- `ffmpeg` is optional: download a Windows build, put `ffmpeg.exe` on your
  `PATH`, and downloads are remuxed to `.mp4`; otherwise they're served as
  raw `.ts`.
- State lives in `aplus_state.db` in the project directory. Leave
  `APLUS_STATE_DB` unset, or set it to a Windows path such as
  `C:\Users\<you>\aplus_state.db`. The `/data/aplus_state.db` value in
  `.env.example` is for Docker only.
- **Gunicorn, `wsgi.py`, and the systemd/Docker instructions below are
  Unix-only** (gunicorn needs `os.fork`). For a local Windows instance, use the
  Flask server above. For a production Windows service, use a Windows-compatible
  WSGI server such as `waitress`:
  `py -3 -m pip install waitress` then
  `py -3 -m waitress --listen=0.0.0.0:5000 wsgi:app`, managed by e.g. Task
  Scheduler or a Windows service wrapper.

## Running as a multi-user web service

The app is built to be shared: **every user logs in with their own Aplus
account**, and their sessions, playback state, and download progress are
isolated per user and shared safely across gunicorn workers via a SQLite
store (`webapp/store.py`, default file `aplus_state.db`).

### Quick start — Docker (recommended)

```bash
# 1. Set a strong session-signing key
export FLASK_SECRET_KEY="$(openssl rand -hex 32)"

# 2. Set your host UID/GID so the container runs as your user.
#    This avoids SQLite file-permission conflicts on the mounted ./data volume.
#    The defaults (1000:1000) match the first non-root user on most Linux systems.
#    If your UID/GID differ, override them:
export APLUS_UID=$(id -u)
export APLUS_GID=$(id -g)

# 3. Build and run (SQLite state persists in the aplus_state volume)
docker compose up --build -d
# → http://<host>:5000
```

See `docker-compose.yml` and `.env.example` for the supported environment
variables (`FLASK_SECRET_KEY`, `APLUS_STATE_DB`, optional `APLUS_MOBILE` /
`APLUS_PASSWORD` for a private single-user setup, and `GUNICORN_*`).

> **Existing data — one-time ownership fix:** If you upgrade from a version that
> ran the container as `appuser` (uid `10001`), the DB file is still owned by
> that uid and the new `user: 1000:1000` container will get
> `attempt to write a readonly database`. Fix it once:
>
> ```bash
> docker run --rm -v ./data:/data python:3.12-slim chown 1000:1000 /data/aplus_state.db
> docker run --rm -v ./data:/data python:3.12-slim chmod 644 /data/aplus_state.db
> docker compose up --build -d
> ```
>
> If your host UID/GID are not `1000/1000`, replace `1000:1000` with
> `$(id -u):$(id -g)` and set `APLUS_UID`/`APLUS_GID` accordingly.

### Bare server — gunicorn + systemd

```bash
pip install -r requirements.txt
export FLASK_SECRET_KEY="$(openssl rand -hex 32)"
gunicorn -c gunicorn.conf.py wsgi:app
```

A minimal `systemd` unit:

```ini
[Unit]
Description=Aplus Player web service
After=network.target

[Service]
WorkingDirectory=/opt/aplus-player
Environment=FLASK_SECRET_KEY=change-me
ExecStart=/opt/aplus-player/.venv/bin/gunicorn -c gunicorn.conf.py wsgi:app
Restart=always
User=www-data
Group=www-data

[Install]
WantedBy=multi-user.target
```

Put an nginx/Caddy reverse proxy in front for TLS and to shield the app from
the public network. The app binds `0.0.0.0:5000` by default (`GUNICORN_BIND`).

### Multi-user notes

- **Login is per-account.** The form is always blank — every user enters
  their own credentials. Automatic login and the one-click saved-account button
  only appear when both `APLUS_MOBILE` and `APLUS_PASSWORD` are configured;
  keep those unset on a shared instance.
- **State is user-scoped.** The store keys everything by
  `<namespace>:<user>:<lesson>`, so two users watching the *same* lesson never
  clobber each other's session or download progress. UI preferences use
  `pref:<len>:<user>:<key>` rows instead of the lesson suffix.
- **Preferences follow the account.** Watched lessons, per-file read flags,
  hidden courses/categories, title-hide chips, hide-watched / hide-old-live
  switches, video resume positions, live start times and reminders are read
  from SQLite on every page load (`GET /api/preferences`) and written back in
  small batches (`POST /api/preferences`). They work across browsers and
  devices; devices that were already open pick up changes when refocused (the
  page shows a prompt to reload). Existing `localStorage` values are imported
  once per account on first use. `localStorage` is kept only as an offline
  mirror, not as the source of truth.
- **State is worker-safe & durable.** SQLite in WAL mode with a busy timeout is
  shared by every gunicorn worker, and the DB file persists across restarts
  (mount it on a volume in Docker).
- **Workers + threads.** `gunicorn.conf.py` runs a few worker processes with
  threaded workers so long-running downloads and the HLS proxy don't serialize
  behind one another.

## Security notes

- Video decryption keys are never exposed to the browser directly — only
  through the authenticated `/api/proxy/*` routes.
- Sessions are stored server-side via Flask's session mechanism; set
  `FLASK_SECRET_KEY` in your environment for anything beyond local/dev use.
- Zoom join links are fetched on demand through the authenticated
  `/api/lesson/<id>/live-link` route; the app neither caches nor shares them.
  The two `/api/_diag/live...` endpoints exist only for debugging live-link
  discovery — they are login-protected but should be removed or restricted on
  a public deployment.

## Legal Disclaimer & Terms of Use

### 1. Independent Cross-Platform Client
AplusPlayer is an unofficial, independent open-source media player developed solely to enable cross-platform playback (such as Linux and macOS) for students who hold valid, legally purchased access to educational courses. It is not affiliated with, authorized, or endorsed by the platform owners.

### 2. Content Ownership & Playback
* AplusPlayer does **not** host, store, or re-distribute copyrighted video files on external servers. Videos are retrieved directly from official course servers using valid user access.
* All course content, media materials, and trademarks remain the sole intellectual property of their respective owners.
* This application is provided strictly "as-is" for personal educational access and interoperability.

### 3. User Responsibility & Liability
* Users are solely responsible for ensuring their use of this application complies with their local laws, platform Terms of Service, and licensing agreements.
* Any commercial redistribution, monetization, or unauthorized downloading of decrypted media files is strictly prohibited.
* The developer assumes **no liability** for account suspensions, legal disputes, or damages arising from the use or misuse of this software.
