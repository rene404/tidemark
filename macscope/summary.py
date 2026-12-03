"""Nutzungs-Zusammenfassung (#34): Zeit je App und Tag aus den gespeicherten Ereignissen.

Gezählt wird die Zeit, in der eine App im Vordergrund war (``app.activated``, beim
Agent-Start ``app.observed`` mit ``details.frontmost``), solange nichts dagegen spricht:
Ruhezustand, gesperrter Bildschirm, anderes Konto in der Sitzung, Leerlauf (ab
``details.since``), pausierte Aufzeichnung oder nicht laufender Agent.

Lücken (Zeit, über die nichts bekannt ist) werden ausgewiesen statt geschätzt:

- ``stopped``: zwischen ``agent.stopped`` und dem nächsten ``agent.started``;
- ``unclean``: ``agent.started`` ohne vorheriges ``agent.stopped`` (Absturz, Stromausfall,
  Aufzeichnungsdienst nicht erreichbar). Die Lücke beginnt beim letzten Ereignis des
  vorigen Laufs; Vordergrund-Zeit danach wird nicht gezählt, weil das echte Ende unbekannt ist;
- ``paused``: zwischen ``recording.paused`` und ``recording.resumed``.

Damit der Zustand um Mitternacht bekannt ist, beginnt die Auswertung ``LOOKBACK`` Sekunden
vor dem ersten Tag. Ist die Vordergrund-App unbekannt (z. B. älter als das), zählt bis zur
nächsten Aktivierung nichts.
"""
from __future__ import annotations

LOOKBACK = 24 * 3600
MAX_DAYS = 7

KINDS = (
    "agent.started", "agent.stopped", "app.activated", "app.observed", "app.terminated",
    "system.sleep", "system.wake", "session.inactive", "session.active",
    "screen.locked", "screen.unlocked", "user.idle", "user.active",
    "recording.paused", "recording.resumed",
)
_BLOCK = {"system.sleep": "sleep", "session.inactive": "session", "screen.locked": "lock"}
_UNBLOCK = {"system.wake": "sleep", "session.active": "session", "screen.unlocked": "lock"}


def _key(event):
    return event.get("bundle_id") or event.get("app_name") or ""


class _Timeline:
    def __init__(self):
        self.intervals = []   # [key, start, end]
        self.gaps = []        # [reason, start, end]
        self.names = {}       # key -> zuletzt gesehener Name
        self.active = None
        self.blocked = set()
        self.open_since = None
        self.gap = None       # (reason, start) einer offenen Lücke
        self.last_event = None

    def close(self, at):
        if self.open_since is not None and self.active is not None and at > self.open_since:
            self.intervals.append([self.active, self.open_since, at])
        self.open_since = None

    def reopen(self, at):
        self.close(at)
        if self.active is not None and not self.blocked:
            self.open_since = at

    def trim_after(self, at):
        """Gezählte Zeit nach ``at`` zurücknehmen (Leerlauf wird rückdatiert gemeldet)."""
        if self.open_since is not None and self.open_since > at:
            self.open_since = at
        kept = []
        for key, start, end in self.intervals:
            if start < at:
                kept.append([key, start, min(end, at)])
        self.intervals = kept

    def start_gap(self, reason, at):
        if self.gap is None:
            self.gap = (reason, at)

    def end_gap(self, at):
        if self.gap is not None:
            reason, start = self.gap
            if at > start:
                self.gaps.append([reason, start, at])
            self.gap = None

    def feed(self, event):
        at, kind, details = event["timestamp"], event["kind"], event.get("details") or {}
        if kind == "agent.started":
            if self.gap is not None:
                self.end_gap(at)
            elif self.last_event is not None:  # voriger Lauf ohne agent.stopped
                self.trim_after(self.last_event)
                self.close(self.last_event)
                self.gaps.append(["unclean", self.last_event, at])
            self.close(at)
            self.active, self.blocked = None, set()
        elif kind == "agent.stopped":
            self.close(at)
            self.active, self.blocked = None, {"stopped"}
            self.start_gap("stopped", at)
        elif kind == "recording.paused":
            self.close(at)
            self.blocked.add("paused")
            self.start_gap("paused", at)
        elif kind == "recording.resumed":
            self.blocked.discard("paused")
            self.end_gap(at)
            self.reopen(at)
        elif kind in ("app.activated", "app.observed"):
            if kind == "app.observed" and not details.get("frontmost"):
                return self._seen(at)
            key = _key(event)
            self.names[key] = event.get("app_name") or key
            self.close(at)
            self.active = key
            self.reopen(at)
        elif kind == "app.terminated":
            if self.active is not None and self.active == _key(event):
                self.close(at)
                self.active = None
        elif kind in _BLOCK:
            self.close(at)
            self.blocked.add(_BLOCK[kind])
        elif kind in _UNBLOCK:
            self.blocked.discard(_UNBLOCK[kind])
            self.reopen(at)
        elif kind == "user.idle":
            since = details.get("since")
            since = at if not isinstance(since, (int, float)) or since > at else since
            self.trim_after(since)
            self.close(since)
            self.blocked.add("idle")
        elif kind == "user.active":
            self.blocked.discard("idle")
            self.reopen(at)
        self._seen(at)

    def _seen(self, at):
        self.last_event = at

    def finish(self, at):
        self.close(at)
        self.end_gap(at)


def _clip(start, end, day_start, day_end):
    return max(0.0, min(end, day_end) - max(start, day_start))


def compute(events, boundaries, now):
    """``events``: Ereignisse (``timestamp``, ``kind``, ``app_name``, ``bundle_id``, ``details``)
    aufsteigend nach Zeit; ``boundaries``: Tagesgrenzen (n + 1 Zeitpunkte, Ortszeit-Mitternacht).
    Liefert je Tag Gesamtzeit, Zeit je App, erste/letzte Aktivität und Lücken."""
    end = min(boundaries[-1], now)
    timeline = _Timeline()
    for event in events:
        if event["timestamp"] >= end:
            break
        timeline.feed(event)
    timeline.finish(end)
    days = []
    for day_start, day_end in zip(boundaries, boundaries[1:]):
        if day_start >= now:
            days.append({"start": day_start, "end": day_end, "future": True, "total_seconds": 0,
                         "apps": [], "first_activity": None, "last_activity": None, "gaps": []})
            continue
        per_app, first, last = {}, None, None
        for key, start, stop in timeline.intervals:
            seconds = _clip(start, stop, day_start, day_end)
            if seconds <= 0:
                continue
            per_app[key] = per_app.get(key, 0.0) + seconds
            first = max(start, day_start) if first is None else min(first, max(start, day_start))
            last = min(stop, day_end) if last is None else max(last, min(stop, day_end))
        gaps = [{"reason": reason, "start": max(start, day_start), "end": min(stop, day_end),
                 "seconds": round(_clip(start, stop, day_start, day_end))}
                for reason, start, stop in timeline.gaps if _clip(start, stop, day_start, day_end) > 0]
        apps = sorted(({"key": key, "name": timeline.names.get(key, key), "seconds": round(seconds)}
                       for key, seconds in per_app.items()), key=lambda app: (-app["seconds"], app["name"]))
        days.append({
            "start": day_start, "end": day_end, "future": False, "partial": day_end > now,
            "total_seconds": round(sum(per_app.values())), "apps": apps,
            "first_activity": first, "last_activity": last, "gaps": gaps,
        })
    return {"days": days, "lookback_seconds": LOOKBACK}


def validate_boundaries(boundaries):
    if (not isinstance(boundaries, list) or not 2 <= len(boundaries) <= MAX_DAYS + 1
            or any(type(value) not in (int, float) for value in boundaries)
            or any(b - a <= 0 or b - a > 26 * 3600 for a, b in zip(boundaries, boundaries[1:]))):
        raise ValueError("Ungültiger Zeitraum.")
