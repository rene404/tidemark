from __future__ import annotations

import argparse
import errno
import fcntl
import json
import logging
import logging.handlers
import os
import platform
import pwd
import shlex
import sys
import threading
from pathlib import Path

from . import idle, remotetools
from . import managed as managed_config
from . import viewer
from .service import Service
from .recorder import RecorderUnavailable, RemoteStore
from .server import make_server
from .store import Store, load_token, private_directory


def configure_logging(directory: Path):
    """Protokoll ins Datenverzeichnis mit Rotation (1 MB, 3 Generationen).
    Auf die Konsole nur bei interaktivem Start; unter launchd wächst stderr.log so nicht mit."""
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    private_directory(directory / "logs")
    handler = logging.handlers.RotatingFileHandler(directory / "logs" / "agent.log",
                                                   maxBytes=1_000_000, backupCount=3)
    handler.setFormatter(formatter)
    root.addHandler(handler)
    if sys.stderr.isatty():
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)


def startup_error_message(error: OSError, port: int) -> str:
    if error.errno == errno.EADDRINUSE:
        return (f"MacScope konnte nicht starten: Port {port} ist schon belegt "
                "(läuft MacScope bereits?). Anderen Port mit --port wählen.")
    return f"MacScope konnte nicht starten: {error}"


def report_startup_error(message: str):
    """Ins Protokoll und immer sichtbar auf stderr; ohne Terminal hängt kein Konsolen-Handler am Logging."""
    logging.error("%s", message)
    if not sys.stderr.isatty():
        print(message, file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description="MacScope · lokale macOS-Zeitleiste")
    parser.add_argument("command", nargs="?", choices=["run", "token", "diagnose"], default="run")
    parser.add_argument("--demo", action="store_true", help="Simulation ohne Zugriff auf echte Apps")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--retention-days", type=int, default=30)
    parser.add_argument("--allow-app", action="append", default=[], help="Zusätzlich lokal freigegebene Bundle-ID")
    parser.add_argument("--viewer-host", help="Tailscale-Name dieses Macs für das Live-Bild (vnc://)")
    parser.add_argument("--remote-tool", action="append", default=[],
                        help="Zusätzliche Bundle-ID eines Fernwartungs-Werkzeugs (Präfix mit .*)")
    parser.add_argument("--idle-minutes", type=int, default=idle.DEFAULT_MINUTES,
                        help="Minuten ohne Eingabe, ab denen Leerlauf protokolliert wird (1–240)")
    args = parser.parse_args()
    if args.command == "diagnose":
        try:
            config = managed_config.load()
            mode = f"verwaltet für {config.target_user}" if config else "unverwaltet"
            recorder = None
            if config:
                try:
                    RemoteStore(timeout=2).wait(0)
                    recorder = "erreichbar"
                except RecorderUnavailable:
                    recorder = "NICHT erreichbar"
        except managed_config.ManagedConfigError as error:
            mode, recorder = f"FEHLER: {error}", None
        print(json.dumps({"system": platform.system(), "macos": platform.mac_ver()[0],
                          "architecture": platform.machine(), "python": platform.python_version(),
                          "mode": mode, **({"recorder": recorder} if recorder else {})},
                         indent=2, ensure_ascii=False))
        return
    if not 1024 <= args.port <= 65535 or not 1 <= args.retention_days <= 3650:
        parser.error("Port muss 1024–65535, Aufbewahrung muss 1–3650 Tage sein.")
    if os.geteuid() == 0:
        if args.command == "token" and not args.demo:
            # Verwaltet: Der Schlüssel gehört dem Aufzeichnungsdienst (root).
            try:
                config = managed_config.load()
            except managed_config.ManagedConfigError as error:
                parser.error(f"Verwaltete Konfiguration unsicher oder fehlerhaft: {error}")
            if config:
                print(load_token(managed_config.DATA_DIRECTORY))
                return
        parser.error("MacScope im angemeldeten Benutzerkonto starten, ohne sudo.")
    if args.command == "run" and not args.demo:
        if sys.platform != "darwin":
            parser.error("Die echte Ereignissammlung benötigt macOS. Vorschau: --demo")
        try:
            from .platform_macos import run
        except ImportError:
            parser.error("PyObjC fehlt. Bitte install.command auf dem iMac ausführen.")
    else:
        from .demo import run
    managed = None
    if not args.demo:
        try:
            managed = managed_config.load()
        except managed_config.ManagedConfigError as error:
            parser.error(f"Verwaltete Konfiguration unsicher oder fehlerhaft: {error}")
    if managed:
        user = pwd.getpwuid(os.getuid()).pw_name
        if user != managed.target_user:
            # Exit 0: launchd startet den Agenten für fremde Konten nicht neu.
            print(f"Verwalteter Modus gilt für {managed.target_user}, nicht für {user}. Kein Start.")
            return
        if (args.allow_app or args.port != 8765 or args.retention_days != 30 or args.viewer_host
                or args.idle_minutes != idle.DEFAULT_MINUTES or args.remote_tool):
            print("Verwalteter Modus: Einstellungen kommen aus managed.json, Startoptionen werden ignoriert.")
        args.port, args.retention_days, args.viewer_host = managed.port, managed.retention_days, managed.viewer_host
        args.idle_minutes = managed.idle_minutes
        args.remote_tool = list(managed.remote_tools)
    if not idle.valid_minutes(args.idle_minutes):
        parser.error("--idle-minutes: 1–240.")
    if not all(remotetools.valid_pattern(tool) for tool in args.remote_tool):
        parser.error("--remote-tool: Bundle-ID, Präfix mit .* (z. B. com.example.*).")
    if args.viewer_host is not None and not viewer.valid_host(args.viewer_host):
        parser.error("--viewer-host: nur Hostname oder IP (Tailscale-Name).")
    directory = args.data_dir or Path.home() / "Library" / "Application Support" / ("MacScope-Demo" if args.demo else "MacScope")
    private_directory(directory)
    # SQLite sidecars and future local files inherit private permissions.
    os.umask(0o077)
    if args.command == "token":
        if managed:
            try:
                print(RemoteStore(timeout=2).token())
            except RecorderUnavailable as error:
                parser.error(str(error))
        else:
            print(load_token(directory))
        return
    lock_fd = os.open(directory / "agent.lock", os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        parser.error("In diesem Datenverzeichnis läuft bereits ein MacScope-Agent.")
    configure_logging(directory)
    if managed:
        # Verlauf und Schlüssel liegen beim root-Aufzeichnungsdienst (#22).
        store = RemoteStore(retention_days=args.retention_days)
        try:
            store.wait(30)
            token = store.token()
        except RecorderUnavailable as error:
            logging.error("%s Neustart durch launchd.", error)
            os.close(lock_fd)
            raise SystemExit(managed_config.EXIT_RESTART) from error
    else:
        store = Store(directory, args.retention_days)
        token = load_token(directory)
    allowed = set(managed.allow_apps) if managed else {"org.mozilla.firefox", *args.allow_app}
    backend = viewer.DemoBackend() if args.demo else viewer.AppleBackend(args.viewer_host)
    heartbeat = directory / managed_config.HEARTBEAT_NAME if managed else None
    service = Service(store, allowed_bundles=allowed, demo=args.demo, managed=bool(managed), viewer=backend,
                      heartbeat_path=heartbeat, heartbeat_interval=managed_config.HEARTBEAT_INTERVAL,
                      idle_minutes=args.idle_minutes, remote_tools=remotetools.RemoteTools(args.remote_tool))
    server = None
    try:
        server = make_server(service, token, args.port)
        thread = threading.Thread(target=server.serve_forever, name="macscope-http", daemon=True)
        thread.start()
        print(f"MacScope {'DEMO' if args.demo else 'aktiv'}: http://127.0.0.1:{args.port}/", flush=True)
        print("Zugriffsschlüssel in einem zweiten Terminal: macscope token --data-dir " + shlex.quote(str(directory)), flush=True)
        run(service, args.port, managed=bool(managed))
    except OSError as error:
        report_startup_error(startup_error_message(error, args.port))
        raise SystemExit(1) from error
    finally:
        if server:
            server.shutdown()
            server.server_close()
        service.close()
        os.close(lock_fd)
    if managed:
        # Jedes Ende im verwalteten Modus gilt als unerwartet: launchd startet neu.
        raise SystemExit(managed_config.EXIT_RESTART)


if __name__ == "__main__":
    main()
