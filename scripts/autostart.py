"""Opt-in LaunchAgent for the current Aqua session. No privileged service is installed."""
import argparse
import os
import pathlib
import plistlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
LABEL = "local.macscope.agent"
DEFAULT_PORT = 8765


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Port muss eine Zahl sein.") from None
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port muss zwischen 1024 und 65535 liegen.")
    return port


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="autostart.py", description="MacScope-Autostart (LaunchAgent)")
    parser.add_argument("command", choices=["install", "remove"])
    parser.add_argument("--port", type=port_number, default=DEFAULT_PORT,
                        help=f"Port des Dashboards (Standard {DEFAULT_PORT})")
    args = parser.parse_args(argv)
    if args.command == "remove" and args.port != DEFAULT_PORT:
        parser.error("--port gilt nur für install.")
    return args


def program_arguments(root: pathlib.Path, port: int) -> list[str]:
    arguments = [str(root / ".venv" / "bin" / "python"), "-m", "macscope", "run"]
    if port != DEFAULT_PORT:
        arguments += ["--port", str(port)]
    return arguments


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SystemExit("Auf macOS im angemeldeten Benutzerkonto ausführen, ohne sudo.")
    directory = pathlib.Path.home() / "Library" / "LaunchAgents"
    plist = directory / (LABEL + ".plist")
    domain = f"gui/{os.getuid()}"
    result = subprocess.run(["/bin/launchctl", "bootout", domain + "/" + LABEL], capture_output=True)
    if result.returncode not in (0, 3, 113):
        # A missing service is expected on first install; bootstrap reports actionable errors below.
        print("Bisherigen LaunchAgent geprüft; bei einem Fehler erscheint gleich die launchctl-Meldung.")
    if args.command == "remove":
        plist.unlink(missing_ok=True)
        print("Autostart entfernt. Daten und Programm bleiben erhalten.")
        return
    logs = pathlib.Path.home() / "Library" / "Application Support" / "MacScope" / "logs"
    logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    logs.chmod(0o700)
    paths = [logs / "stdout.log", logs / "stderr.log"]
    for path in paths:
        if path.is_symlink():
            raise SystemExit("Protokolldateien dürfen keine Symlinks sein.")
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
    directory.mkdir(parents=True, exist_ok=True)
    specification = {
        "Label": LABEL,
        "ProgramArguments": program_arguments(ROOT, args.port),
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": str(paths[0]), "StandardErrorPath": str(paths[1]),
        "Umask": 0o077,
    }
    with plist.open("wb") as stream:
        plistlib.dump(specification, stream)
    plist.chmod(0o600)
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True)
    print("Autostart installiert. MacScope läuft jetzt und bei der nächsten Anmeldung.")
    print(f"Dashboard: http://127.0.0.1:{args.port}/")


if __name__ == "__main__":
    main()
