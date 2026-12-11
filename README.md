# tidemark

[![CI](https://github.com/rene404/tidemark/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/rene404/tidemark/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Self-hosted TeamViewer replacement for remote access between Macs: an
activity timeline, safe remote actions and live screen access over
[Tailscale](https://tailscale.com). No cloud service; traffic is end-to-end
encrypted, even when Tailscale has to relay it.
Everything stays on the target Mac and is reached through an encrypted tunnel.

> **Status: 0.2 in preparation.** Unit, HTTP and browser tests run in CI, but
> the native macOS parts (AppKit events, LaunchAgents, managed mode) have **not
> yet been accepted on real hardware**. See [Roadmap](#roadmap).

The Python package is called `macscope` (the original prototype name); the
project and repository are called `tidemark`. The dashboard UI and the detailed
docs in [`docs/`](docs) are in German.

## How it works

```mermaid
flowchart LR
    subgraph Viewer["Viewer Mac (laptop)"]
      B["Browser: dashboard"]
      SS["Screen Sharing.app"]
    end
    subgraph Target["Target Mac"]
      A["macscope agent<br/>(user session, AppKit)"]
      R["root recorder<br/>(LaunchDaemon)"]
      DB[("SQLite timeline")]
      W["root watchdog<br/>(LaunchDaemon)"]
      ARD["Apple Screen Sharing<br/>(system service)"]
    end
    B -- "SSH tunnel over Tailscale" --> A
    A -- "Unix socket" --> R
    R --> DB
    W -. "keeps the agent running" .-> A
    SS -- "VNC over Tailscale" --> ARD
```

- An **agent** runs in the logged-in user session on the target Mac. It records
  app launches, quits, activations, sleep and wake, screen lock / unlock, and
  periods without user input (idle, default 5 minutes) into a local SQLite database and serves a dashboard on `127.0.0.1` only.
- The **viewer** opens that dashboard through an SSH tunnel over Tailscale.
  Access additionally requires a secret access token.
- **Live screen (phase A):** the dashboard opens Apple's built-in Screen
  Sharing (`vnc://<tailscale-name>`). An own Swift module may replace it later
  behind the same interface ([docs/VIEWER-NAHT.md](docs/VIEWER-NAHT.md)).
- **Managed mode:** the watched account is a standard user. The program files
  belong to root, a root watchdog restarts the agent, and a root recorder service
  owns the timeline, so the user can neither switch it off nor delete the
  history; only an administrator can ([docs/VERWALTETER-MODUS.md](docs/VERWALTETER-MODUS.md)).

## Features

| Area | What it does |
|---|---|
| Timeline | GUI app launched / quit / activated, sleep / wake, screen lock / unlock, session changes; apps already running at agent start are marked as such, not as new launches |
| Running apps | Name, bundle ID, PID and launch time, refreshed every second |
| Remote quit | Normal quit request for allow-listed apps (Firefox by default). "Request sent" and "app actually quit" are separate, logged states |
| Live screen | Opens Apple Screen Sharing over Tailscale; every request and every actual connection (peer, duration) is logged in the timeline |
| Remote access tools | Launching or installing a known remote access tool (AnyDesk, TeamViewer, RustDesk, ScreenConnect, Splashtop, …) is recorded as a highlighted `security.remote_tool` event; the dashboard warns while one is running |
| New apps | Every new `.app` in `/Applications` or `~/Applications` is recorded as `app.installed`; apps present on first start are learned, not reported |
| Search | By app / bundle ID and event type, paging into older entries |
| Retention | 30 days by default, pruned at start and hourly |
| Managed mode | No pause / quit in the menu bar, settings only from a root-owned file, automatic restart, root watchdog that also detects a hung or stopped agent, timeline stored by a root service (append-only for the user) |
| Access | Loopback only, access token, host and origin checks, strict CSP |

**Not collected:** browser URLs, window titles, file contents or changes,
network connections, background processes, screenshots. The AppKit collector
is **not** a complete process audit and only sees the logged-in GUI session.

## Requirements

- macOS 12 or later on the target Mac (Intel or Apple Silicon); macOS 14+ for
  the Swift test tool
- Python 3.11–3.14, recommended: 3.13 from [python.org](https://www.python.org/downloads/macos/)
- Tailscale on both Macs, Remote Login (SSH) enabled on the target Mac
- Xcode Command Line Tools for `git` (or download the ZIP from GitHub)

## Installation

```bash
git clone https://github.com/rene404/tidemark.git
cd tidemark
```

### Recommended: managed mode

Run from an **administrator** account on the target Mac. `USER` is the
**standard** account to be watched; `TARGET-MAC` is its Tailscale name.

```bash
sudo bash install-managed.command install --user USER --viewer-host TARGET-MAC
```

Options: `--allow-app BUNDLE-ID` (repeatable; default: Firefox only),
`--retention-days N`, `--idle-minutes N` (1–240, default 5),
`--remote-tool BUNDLE-ID` (repeatable, adds to the built-in remote access tool list),
`--erlaube-admin` (allow an admin target, for tests only).
The installer refuses admin accounts as targets, puts the program under
`/Library/Application Support/MacScope` (owned by root), installs a system-wide
LaunchAgent and the watchdog LaunchDaemon, and starts the agent if the user is
logged in.

Show the access token (as admin):

```bash
sudo "/Library/Application Support/MacScope/venv/bin/macscope" token
```

Check the status:

```bash
"/Library/Application Support/MacScope/venv/bin/macscope" diagnose   # "mode": "verwaltet für USER"
```

### Alternative: single user, unmanaged

For testing in your own account. No sudo; the user can pause or quit it.

```bash
bash install.command                  # installs to ~/Applications/MacScope
bash ~/Applications/MacScope/start.command
~/Applications/MacScope/.venv/bin/macscope token     # in a second terminal
```

Autostart at login: `bash install.command --autostart`, or later
`~/Applications/MacScope/.venv/bin/python ~/Applications/MacScope/scripts/autostart.py install`.

If port 8765 is already used by another local service, pick a fixed port with
`--port` (1024–65535). It applies to all three entry points:

```bash
bash install.command --autostart --port 8766
bash ~/Applications/MacScope/start.command --port 8766
~/Applications/MacScope/.venv/bin/python ~/Applications/MacScope/scripts/autostart.py install --port 8766
```

Run `autostart.py install` again to change the port of an existing autostart.
Use the same port in the SSH tunnel (`-L 127.0.0.1:8766:127.0.0.1:8766`).

## Connecting from the viewer Mac

1. Install Tailscale on both Macs and sign in to the same tailnet
   (`tailscale status` lists the other device).
2. On the target Mac: System Settings → General → Sharing → enable
   **Remote Login** for the account you connect with; use an SSH key.
3. Open the tunnel on the viewer and keep the terminal open:

   ```bash
   ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
     -L 127.0.0.1:8765:127.0.0.1:8765 ACCOUNT@TARGET-MAC
   ```

4. Open `http://127.0.0.1:8765/` and enter the access token. The token stays in
   the tab's memory only (no URL, cookie or local storage); reloading asks again.

If port 8765 is taken locally, use e.g. `-L 127.0.0.1:8766:127.0.0.1:8765` and
open port 8766. Verify the SSH host key on first connect; never disable host
key checking. The tunnel uses the regular macOS SSH service, not Tailscale SSH.

**Live screen:** enable System Settings → General → Sharing → **Screen
Sharing** on the target Mac (admin). The dashboard then shows "Bereit" and a
button that opens Apple's Screen Sharing app; choose observe or control there.
Screen Sharing also works before anyone logs in, the dashboard does not.

### Hardening

The dashboard is only reachable through the tunnel, so the remaining attack
surface is the SSH and Screen Sharing services themselves and the credentials
that open them.

| Layer | Encryption | Notes |
|---|---|---|
| Tailscale | WireGuard (Curve25519, ChaCha20-Poly1305), end-to-end | Coordination and relay servers see metadata only, never content |
| SSH tunnel | SSH, inside Tailscale | Verify the host key on first connect |
| Dashboard HTTP / WebSocket | none of its own | Bound to `127.0.0.1`; plaintext never leaves the machine |
| Screen Sharing | Apple's own, inside Tailscale | Connect via the Tailscale name only |

Recommended steps:

1. **Disable SSH password login.** SSH and Screen Sharing listen on all
   interfaces, including the local network. On the target Mac:

   ```bash
   sudo tee /etc/ssh/sshd_config.d/000-tidemark.conf >/dev/null <<'EOF'
   PasswordAuthentication no
   KbdInteractiveAuthentication no
   PermitRootLogin no
   AllowUsers ADMIN
   EOF
   sudo sshd -t && sudo sshd -T | grep -Ei 'passwordauth|kbdinteractive|permitroot|allowusers'
   ```

   Keep an existing session open and test a new login before closing it;
   `ssh -o PubkeyAuthentication=no ADMIN@TARGET-MAC` must be refused.

2. **Use a tunnel-only key.** A normal key opens a full shell. Create a
   separate key on the viewer and allow it nothing but the forward to the
   dashboard port:

   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/tidemark_tunnel -C tidemark-tunnel
   ssh ADMIN@TARGET-MAC "echo 'restrict,port-forwarding,permitopen=\"127.0.0.1:8765\",command=\"/usr/bin/false\" $(cat ~/.ssh/tidemark_tunnel.pub)' >> ~/.ssh/authorized_keys"
   ```

   Then open the tunnel with `-i ~/.ssh/tidemark_tunnel -o IdentitiesOnly=yes`.
   `ssh -N` opens no session, so the forced command never runs for the tunnel
   but blocks any shell or command. Protect the remaining maintenance key with
   a passphrase (`ssh-keygen -p`, `ssh-add --apple-use-keychain`).

3. **Screen Sharing:** allow only the admin account and switch off
   "VNC viewers may control screen with password" (legacy VNC password: at
   most 8 characters, weak encryption).

4. **Tailscale:** enable two-factor authentication at the identity provider,
   restrict the tailnet with an ACL so that only the viewer may reach the
   target Macs on ports 22 and 5900, and consider
   [Tailnet Lock](https://tailscale.com/kb/1226/tailnet-lock) so new devices
   need approval from a trusted one. Example ACL (tags assigned in the admin
   console):

   ```json
   {
     "tagOwners": { "tag:viewer": ["autogroup:admin"], "tag:target": ["autogroup:admin"] },
     "acls": [
       { "action": "accept", "src": ["tag:viewer"], "dst": ["tag:target:22,5900"] }
     ]
   }
   ```

5. **Viewer Mac:** FileVault, automatic updates and screen lock. While a
   tunnel is open, any local process on the viewer can reach the forwarded
   port; the access token still protects the dashboard.

## Remote quit

The dashboard sends a normal quit request (`NSRunningApplication.terminate()`),
never a force quit. Right before the request, the agent re-checks PID, bundle
ID and launch time on the main thread, so a reused PID cannot hit the wrong
app. Queued requests expire after 10 seconds (also across sleep) and are never
replayed after a restart. The result is confirmed for up to 15 seconds; if a
save or "close tabs?" dialog keeps the app open, it is reported as
"App-Ende nicht bestätigt" instead of a success.

## Configuration (unmanaged mode)

```bash
~/Applications/MacScope/.venv/bin/macscope run \
  --retention-days 14 --allow-app com.apple.TextEdit --viewer-host TARGET-MAC \
  --idle-minutes 10
```

`--idle-minutes` sets how long without mouse, keyboard or trackpad input counts
as idle (`user.idle` / `user.active` in the timeline, "Keine Eingabe seit …" in
the dashboard). Only the time since the last input is read, never the input itself.
Time with the screen locked never counts as idle; it appears as `screen.locked` /
`screen.unlocked` instead.

`--remote-tool BUNDLE-ID` adds to the built-in list of remote access tools
(exact bundle ID, or a prefix ending in `.*`); the built-in list always applies.

`--port` changes the local port (the tunnel target must match); the bind
address is always `127.0.0.1`. In managed mode these options are ignored and
the values come from `/Library/Application Support/MacScope/managed.json`.

## Data and security

```text
~/Library/Application Support/MacScope/      (per user, mode 0700)
  access-token        access token, mode 0600 (unmanaged mode)
  timeline.sqlite3    events and action log (unmanaged mode)
  agent.lock          prevents two agents on the same data directory
  logs/               agent log (rotated at 1 MB, 3 generations)
  heartbeat           liveness file for the root watchdog (managed mode)

/Library/Application Support/MacScope-Data/  (managed mode, root only, 0700)
  access-token, timeline.sqlite3   owned by the root recorder service
```

- The database is **not encrypted at application level**. Enable FileVault on
  both Macs. The HTTP connection never leaves the machine; SSH protects the
  transport between the Macs. The viewer keeps no copy of the database.
- Expired events are deleted logically; old database pages are not securely wiped.
- In managed mode the watched user cannot read, change or delete the stored
  timeline. The agent can only append events and read them back through the
  recorder's socket, so the user can still add entries and obtain the token.
  This is not tamper-proof forensic logging; see the limits in
  [docs/VERWALTETER-MODUS.md](docs/VERWALTETER-MODUS.md).

## Demo without a real session

Runs on any OS, never touches real apps, uses a separate data directory:

```bash
python3 -m macscope run --demo
python3 -m macscope token --demo        # second terminal
```

## Uninstall

Managed mode (keeps the timeline in `/Library/Application Support/MacScope-Data`;
add `--daten-loeschen` to delete it too):

```bash
sudo bash install-managed.command remove
```

Unmanaged mode:

```bash
~/Applications/MacScope/.venv/bin/python ~/Applications/MacScope/scripts/autostart.py remove
```

Then quit the agent from the menu bar and delete `~/Applications/MacScope`.
Delete `~/Library/Application Support/MacScope` to remove the recorded data.
Tailscale and SSH settings are not changed by either uninstall.

## Development

```bash
python3 -m unittest discover -s tests -v     # unit + HTTP tests
python3 tests/browser_smoke.py               # needs playwright + chromium
```

CI (GitHub Actions) runs the tests on macOS with Python 3.11 and 3.13, installs
the package with PyObjC, builds the Swift test tool and runs the browser test.
Workflow: gitflow. Branch from `develop`, open pull requests against `develop`,
releases go to `main`.

| Path | Purpose |
|---|---|
| `macscope/` | Agent: AppKit collector, service, store, HTTP server, viewer seam, managed mode, watchdog, root recorder |
| `macscope/web/` | Dashboard (static HTML/CSS/JS, no external resources) |
| `scripts/` | Installers and LaunchAgent helpers |
| `tools/capture-probe/` | Swift test tool for phase-B risks (screen-recording permission behaviour) |
| `docs/` | Architecture, managed mode, viewer seam, code signing, test protocols (German) |

## Roadmap

| Phase | Content | State |
|---|---|---|
| 0 · Foundation | Tailscale, standard account, managed mode, root watchdog | built, hardware acceptance pending |
| A · Live screen via Apple | Viewer seam, Apple Screen Sharing over Tailscale | built, hardware acceptance pending. After this, TeamViewer can go |
| B1 · Own screen stream | Swift module (ScreenCaptureKit) behind the same seam, view only | stream relay and in-dashboard viewer built and tested with a demo source (`--demo`); Swift source open: depends on the [CaptureProbe](tools/capture-probe/README.md) results and [code signing](docs/CODE-SIGNATUR.md) |
| B2 · Own remote control | Mouse / keyboard via CGEvent | open |
| B3 · Polish | H.264, latency; decide whether Apple Screen Sharing can be switched off | open |

Known risk for phase B: since macOS 15, apps that record the screen trigger a
roughly monthly re-approval prompt that cannot be avoided without MDM. Apple's
own Screen Sharing is not affected. Details in [docs/CODE-SIGNATUR.md](docs/CODE-SIGNATUR.md).

## References

- [Apple: NSWorkspace launch notifications](https://developer.apple.com/documentation/appkit/nsworkspace/didlaunchapplicationnotification)
- [Apple: NSRunningApplication.terminate()](https://developer.apple.com/documentation/appkit/nsrunningapplication/terminate())
- [Apple: Allow a remote computer to access your Mac](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac)
- [PyObjC: installation](https://pyobjc.readthedocs.io/en/latest/install.html) and [supported platforms](https://pyobjc.readthedocs.io/en/latest/supported-platforms.html)

`pyproject.toml` allows PyObjC `>=11.1,<13`; the installers and CI install the
tested versions from [`constraints.txt`](constraints.txt) (`pyobjc-core` and
`pyobjc-framework-Cocoa` 12.2.2, universal2 wheels for Intel and Apple Silicon).
PyObjC packages must always share one version.

## License

[MIT](LICENSE)
