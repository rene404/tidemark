"""Leerlauf-Erkennung: Zeit seit der letzten Eingabe (Maus, Tastatur, Trackpad).

Die Logik (``IdleWatcher``) ist reine Zustandsmaschine und ohne Mac testbar. Die Quelle
(``seconds_since_input``) fragt CoreGraphics per ctypes ab; dafür ist keine zusätzliche
PyObjC-Abhängigkeit und nach bisherigem Stand keine Berechtigung nötig.
"""
from __future__ import annotations

import ctypes
import logging

from .viewer import duration_text

log = logging.getLogger(__name__)

DEFAULT_MINUTES = 5
# kCGEventSourceStateHIDSystemState: Eingaben aller Geräte, unabhängig von der Quelle.
_HID_SYSTEM_STATE = 1
# kCGAnyInputEventType
_ANY_INPUT = 0xFFFFFFFF


def valid_minutes(value) -> bool:
    return type(value) is int and 1 <= value <= 240


class IdleWatcher:
    """Meldet ``user.idle``, sobald ``threshold`` Sekunden keine Eingabe kam, und ``user.active``
    bei der nächsten Eingabe. Der Beginn des Leerlaufs wird rückdatiert (letzte Eingabe).

    ``reset(now)`` nach Ruhezustand, Aufwachen oder Fortsetzen: Ein laufender Leerlauf endet
    ohne Ereignis, und ein neuer kann frühestens ab ``now`` beginnen. So zählt die Zeit im
    Ruhezustand nie als Leerlauf, gleich ob macOS den Eingabezähler beim Aufwachen zurücksetzt.
    """

    def __init__(self, threshold: float):
        self.threshold = threshold
        self.idle_since = None
        self.not_before = None

    def reset(self, now: float):
        self.idle_since = None
        self.not_before = now

    def poll(self, seconds: float | None, now: float):
        """``seconds`` seit der letzten Eingabe (``None`` = unbekannt). Liefert Ereignisse
        als Liste von ``(kind, details)``."""
        if seconds is None or seconds < 0:
            return []
        last_input = now - seconds
        if self.idle_since is None:
            since = last_input if self.not_before is None else max(last_input, self.not_before)
            if now - since < self.threshold:
                return []
            self.idle_since = since
            return [("user.idle", {"since": round(since, 3),
                                   "message": f"Seit {duration_text(now - since)} keine Eingabe"})]
        if seconds < self.threshold:
            # Neue Eingabe: Der Leerlauf endete mit ihr, nicht erst bei dieser Abfrage.
            ended = max(last_input, self.idle_since)
            idle = max(0, round(ended - self.idle_since))
            self.idle_since = None
            return [("user.active", {"idle_seconds": idle,
                                     "message": f"Wieder aktiv nach {duration_text(idle)} ohne Eingabe"})]
        return []


class _CoreGraphicsSource:
    def __init__(self):
        library = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        self._function = library.CGEventSourceSecondsSinceLastEventType
        self._function.restype = ctypes.c_double
        self._function.argtypes = [ctypes.c_int32, ctypes.c_uint32]

    def __call__(self) -> float:
        return float(self._function(_HID_SYSTEM_STATE, _ANY_INPUT))


def seconds_since_input_source():
    """Quelle für ``IdleWatcher.poll`` oder ``None``, wenn CoreGraphics nicht verfügbar ist."""
    try:
        return _CoreGraphicsSource()
    except (OSError, AttributeError) as error:
        log.warning("Leerlauf-Erkennung nicht verfügbar: %s", error)
        return None
