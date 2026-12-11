# Changelog

All notable changes to tidemark. Versions follow [Semantic Versioning](https://semver.org/);
releases are tagged on `main` (gitflow).

## [Unreleased]

### Documentation
- README: hardening section (transport encryption overview, SSH without
  password login, tunnel-only key, Screen Sharing without VNC password,
  Tailscale ACL / Tailnet Lock, viewer Mac).

## [0.2.0] — 2026-12-04

First release intended to replace TeamViewer (phase 0 + A). Accepted on real
hardware: phase 0 ([#7](https://github.com/rene404/tidemark/issues/7)),
managed mode ([#8](https://github.com/rene404/tidemark/issues/8), [docs](docs/VERWALTETER-MODUS.md)),
phase A ([#9](https://github.com/rene404/tidemark/issues/9), [docs](docs/VIEWER-NAHT.md)),
pinned dependencies ([#10](https://github.com/rene404/tidemark/issues/10)).

### Added
- **Managed mode**: root-owned `managed.json` with ownership/permission checks
  (agent refuses to start if unsafe), no pause/quit in the menu bar, settings only
  from the file, exit code 75 → restart by launchd, system-wide LaunchAgent.
- **Root watchdog** (LaunchDaemon, every 30 s): reloads or restarts the agent in
  the target user's session.
- `install-managed.command` to install / remove managed mode; refuses admin
  accounts as targets and removes an old per-user autostart.
- **Live screen (viewer seam, phase A)**: `GET /api/viewer`, `POST /api/viewer/session`,
  Apple Screen Sharing backend (`vnc://<tailscale-name>`), "Live-Bild" panel in
  the dashboard, `viewer.requested` / `viewer.refused` events (logged even while
  paused), `viewer_host` setting / `--viewer-host`.
- **Recorder service** (managed mode): root LaunchDaemon `local.macscope.recorder`
  owns database and access key (`/Library/Application Support/MacScope-Data`, 0700);
  the agent talks to it over a Unix socket with peer-credential checks and a fixed
  operation list without delete; events are buffered during short outages.
- **Heartbeat for the watchdog**: agent writes a heartbeat every 10 s; the watchdog
  restarts it after two consecutive stale checks (> 120 s), so waking from sleep
  does not trigger a restart.
- Log rotation for agent (1 MB, 3 generations) and watchdog (newsyslog).
- Detection of actual Screen Sharing connections (port 5900) as `viewer.opened` /
  `viewer.closed` with peer and duration; dashboard shows "Gerade verbunden".
- **Embedded viewer, layer 2**: minimal WebSocket, stream protocol v0
  (frames, cursor, pointer/wheel/key input), checked relay with mode lock, size
  and rate limits; one-time session IDs; demo source uses the embedded viewer
  (Apple Screen Sharing stays external).
- **Idle detection**: periods without mouse, keyboard or trackpad input
  (`user.idle` / `user.active`, threshold `--idle-minutes` / `idle_minutes`,
  default 5); sleep, a locked screen and switching to another account do not
  count as idle.
- **Screen lock detection**: `screen.locked` / `screen.unlocked` with duration,
  read from the session dictionary (`CGSSessionScreenIsLocked`); distributed
  notifications only trigger an immediate check. The dashboard shows
  "Bildschirm gesperrt seit …".
- **Remote access tools and new apps**: a built-in list of remote access tools
  (bundle ID and name match) raises `security.remote_tool` when one is launched,
  already running at agent start or installed; the dashboard shows a warning
  while one is running. New `.app` bundles in `/Applications` and
  `~/Applications` are recorded as `app.installed`, including apps added while
  the agent was not running. Nothing is blocked or removed.
- Dashboard headline shows the device name.
- **Daily usage summary** ([#34](https://github.com/rene404/tidemark/issues/34)):
  foreground time per app per day from stored events, cut at idle, sleep,
  screen lock, other accounts and paused recording; gaps (agent stopped,
  unclean restart, paused) are shown instead of estimated. Dashboard panel
  "Nutzung" with day and week view, `GET /api/summary`; in managed mode the
  recorder computes it (read-only operation `summary`). The agent marks the
  frontmost app in `app.observed`.
- `--port` for `install.command`, `start.command` and `autostart.py install`; the
  autostart writes the port into the LaunchAgent (unmanaged mode).
- `tools/capture-probe`: Swift test tool for phase-B risks (screen-recording
  permission prompts, responsible process, signing).
- CI on GitHub Actions: tests on macOS (Python 3.11 / 3.13), package install with
  PyObjC, Swift build, browser test (Playwright).
- Docs: managed mode, viewer seam, code-signing decision, phase-0 acceptance checklist.

### Changed
- Remote access via **Tailscale** instead of home network only.
- README rewritten in English; installation via `git clone`.
- Dashboard shows the agent version from `/api/status` instead of a fixed string.
- PyObjC versions pinned via `constraints.txt` (core and Cocoa 12.2.2); installer
  and CI install with constraints, CI runs `pip check`.

### Fixed
- Event filter "App gestartet" was missing due to a broken `<option>` tag.
- A failed start without a terminal (e.g. port already in use) exited silently; the
  error is now printed to stderr and a busy port is named.
- Browser smoke test was never runnable (CSP blocked Playwright's `wait_for_function`);
  race when loading older events.

## [0.1.0] — 2026-11-26

Initial prototype (MacScope): AppKit timeline, running apps, confirmed remote
quit for Firefox, loopback dashboard with access token, optional LaunchAgent.
