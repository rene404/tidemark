"""Bildschirmsperre: ``screen.locked`` / ``screen.unlocked``.

Maßgeblich ist das Sitzungs-Dictionary von CoreGraphics (``CGSessionCopyCurrentDictionary``):
Der Schlüssel ``CGSSessionScreenIsLocked`` steht dort nur, solange der Bildschirm gesperrt ist.
Es wird jede Sekunde abgefragt, so fällt keine Sperre durch eine verpasste Mitteilung aus.
Die verteilten Mitteilungen ``com.apple.screenIsLocked`` / ``com.apple.screenIsUnlocked``
lösen nur eine sofortige Abfrage aus; ihr eigener Wert zählt nur, wenn das Dictionary
nicht lesbar ist (sie kommen z. B. auch beim Bildschirmschoner ohne Passwort).

Die Logik (``LockWatcher``) ist ohne Mac testbar; die Quelle braucht nur ctypes.
"""
from __future__ import annotations

import ctypes
import logging

from .viewer import duration_text

log = logging.getLogger(__name__)

LOCKED_NOTIFICATION = "com.apple.screenIsLocked"
UNLOCKED_NOTIFICATION = "com.apple.screenIsUnlocked"
_LOCKED_KEY = b"CGSSessionScreenIsLocked"
_UTF8 = 0x08000100


class LockWatcher:
    """Zustandsmaschine: meldet nur Wechsel. Ist der Bildschirm schon bei der ersten
    Beobachtung gesperrt, entsteht ``screen.locked`` mit ``initial``; entsperrt nichts."""

    def __init__(self):
        self.locked = None
        self.locked_since = None

    def observe(self, locked: bool | None, now: float):
        """``locked`` = aktueller Zustand (``None`` = unbekannt). Liefert ``(kind, details)``-Liste."""
        if locked is None or locked == self.locked:
            return []
        first = self.locked is None
        self.locked = locked
        if locked:
            self.locked_since = now
            details = {"message": "Bildschirm gesperrt"}
            if first:
                details = {"initial": True, "message": "Bildschirm beim Start gesperrt"}
            return [("screen.locked", details)]
        if first:
            return []
        seconds = max(0, round(now - self.locked_since))
        self.locked_since = None
        return [("screen.unlocked", {"locked_seconds": seconds,
                                     "message": f"Entsperrt nach {duration_text(seconds)} Sperre"})]


class _SessionDictionarySource:
    def __init__(self):
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._copy = cg.CGSessionCopyCurrentDictionary
        self._copy.restype = ctypes.c_void_p
        self._copy.argtypes = []
        self._get = cf.CFDictionaryGetValue
        self._get.restype = ctypes.c_void_p
        self._get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._release = cf.CFRelease
        self._release.argtypes = [ctypes.c_void_p]
        self._type_of = cf.CFGetTypeID
        self._type_of.restype = ctypes.c_ulong
        self._type_of.argtypes = [ctypes.c_void_p]
        self._boolean_type = cf.CFBooleanGetTypeID
        self._boolean_type.restype = ctypes.c_ulong
        self._boolean_value = cf.CFBooleanGetValue
        self._boolean_value.restype = ctypes.c_bool
        self._boolean_value.argtypes = [ctypes.c_void_p]
        self._number_type = cf.CFNumberGetTypeID
        self._number_type.restype = ctypes.c_ulong
        self._number_value = cf.CFNumberGetValue
        self._number_value.restype = ctypes.c_bool
        self._number_value.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        create = cf.CFStringCreateWithCString
        create.restype = ctypes.c_void_p
        create.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self._key = create(None, _LOCKED_KEY, _UTF8)  # lebt so lange wie der Prozess
        if not self._key:
            raise OSError("CFString für den Sperr-Schlüssel nicht erzeugbar")

    def __call__(self) -> bool | None:
        dictionary = self._copy()
        if not dictionary:
            return None  # z. B. ohne Fenstersitzung
        try:
            value = self._get(dictionary, self._key)
            if not value:
                return False
            kind = self._type_of(value)
            if kind == self._boolean_type():
                return bool(self._boolean_value(value))
            if kind == self._number_type():
                number = ctypes.c_int64()
                return bool(self._number_value(value, 4, ctypes.byref(number)) and number.value)  # SInt64
            return True
        finally:
            self._release(dictionary)


def screen_locked_source():
    """Quelle für ``LockWatcher.observe`` oder ``None``, wenn CoreGraphics nicht verfügbar ist."""
    try:
        return _SessionDictionarySource()
    except (OSError, AttributeError) as error:
        log.warning("Sperr-Erkennung über das Sitzungs-Dictionary nicht verfügbar: %s", error)
        return None
