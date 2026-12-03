"""Fernwartungs-Werkzeuge erkennen (z. B. nach einem betrügerischen „Support“-Anruf).

Abgleich über die Bundle-ID (exakt oder Präfix mit ``.*``) und zusätzlich über Namensteile,
weil manche Werkzeuge (etwa ScreenConnect-Clients) je Installation eigene Bundle-IDs tragen.
Die eingebaute Liste lässt sich nur erweitern, nie verkleinern.
"""
from __future__ import annotations

import re

# Quellen: Homebrew-Casks (uninstall/quit-Einträge) bzw. Herstellerpräfixe reiner Fernwartungsanbieter.
BUILTIN_BUNDLES = (
    "com.philandro.anydesk*",       # AnyDesk
    "com.teamviewer.*",             # TeamViewer, QuickSupport, Host
    "com.carriez.rustdesk*",        # RustDesk
    "com.splashtop.*",              # Splashtop Business / Personal / Streamer / SOS
    "com.logmein.*",                # LogMeIn, GoTo Resolve / Rescue
    "com.zoho.assist*",             # Zoho Assist
    "com.screenconnect.*",          # ConnectWise ScreenConnect
    "com.connectwise.*",
    "com.google.chromeremotedesktop*",  # Chrome Remote Desktop Host
    "org.chromium.chromoting*",
    "com.realvnc.*",                # RealVNC Connect / Server
    "com.nomachine.*",              # NoMachine
    "com.bomgar.*",                 # BeyondTrust (Bomgar)
    "com.beyondtrust.*",
)
BUILTIN_NAMES = ("anydesk", "teamviewer", "rustdesk", "screenconnect", "splashtop",
                 "zoho assist", "chrome remote desktop", "logmein", "realvnc", "nomachine")

_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-_]*(\.\*|\*)?")


def valid_pattern(value) -> bool:
    return isinstance(value, str) and len(value) <= 200 and bool(_PATTERN.fullmatch(value))


class RemoteTools:
    def __init__(self, extra=()):
        patterns = [*BUILTIN_BUNDLES, *extra]
        invalid = [value for value in extra if not valid_pattern(value)]
        if invalid:
            raise ValueError(f"Ungültige Bundle-ID: {invalid[0]!r}")
        self.exact = {value.casefold() for value in patterns if not value.endswith("*")}
        self.prefixes = tuple(value[:-1].casefold() for value in patterns if value.endswith("*"))
        self.extra = tuple(extra)

    def matches(self, bundle_id=None, name=None) -> bool:
        bundle = (bundle_id or "").casefold()
        if bundle and (bundle in self.exact or bundle.startswith(self.prefixes)):
            return True
        label = (name or "").casefold()
        return bool(label) and any(part in label for part in BUILTIN_NAMES)
