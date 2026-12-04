import datetime
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from macscope.recorder import handle
from macscope.server import day_boundaries, make_server
from macscope.service import Service
from macscope.store import Store
from macscope.summary import LOOKBACK, compute

DAY = 86400
H = 3600
T0 = 1_800_000_000.0  # Tagesbeginn der Tests (beliebig, UTC-unabhängig)


def ev(at, kind, app=None, **details):
    return {"timestamp": T0 + at, "kind": kind, "app_name": app, "bundle_id": f"app.{app}" if app else None,
            "details": details}


def run(events, days=1, now=None):
    boundaries = [T0 + i * DAY for i in range(days + 1)]
    return compute(sorted(events, key=lambda e: e["timestamp"]), boundaries,
                   T0 + days * DAY + 1 if now is None else T0 + now)


def apps(day):
    return {app["name"]: app["seconds"] for app in day["apps"]}


class ComputeTests(unittest.TestCase):
    def test_time_per_app_until_next_activation(self):
        day = run([ev(-10, "agent.started"), ev(8 * H, "app.activated", "Safari"),
                   ev(9 * H, "app.activated", "Mail"), ev(9.5 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H, "Mail": H / 2})
        self.assertEqual(day["total_seconds"], 1.5 * H)
        self.assertEqual(day["first_activity"], T0 + 8 * H)
        self.assertEqual(day["last_activity"], T0 + 9.5 * H)
        self.assertEqual(day["apps"][0]["name"], "Safari")
        self.assertEqual(day["gaps"], [])

    def test_split_at_midnight_with_state_from_lookback(self):
        result = run([ev(-LOOKBACK + 60, "agent.started"), ev(-H, "app.activated", "Safari"),
                      ev(DAY + H, "system.sleep")], days=2)
        first, second = result["days"]
        self.assertEqual(apps(first), {"Safari": DAY})
        self.assertEqual(apps(second), {"Safari": H})
        self.assertEqual(first["first_activity"], T0)

    def test_sleep_lock_and_other_account_do_not_count(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H, "screen.locked"), ev(3 * H, "screen.unlocked"),
                   ev(4 * H, "session.inactive"), ev(5 * H, "session.active"),
                   ev(6 * H, "system.sleep"), ev(7 * H, "system.wake"), ev(8 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": 4 * H})

    def test_lock_and_sleep_overlapping(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"), ev(2 * H, "screen.locked"),
                   ev(3 * H, "system.sleep"), ev(4 * H, "system.wake"), ev(5 * H, "screen.unlocked"),
                   ev(6 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": 2 * H})

    def test_idle_is_cut_at_since_not_at_event(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H + 300, "user.idle", since=T0 + 2 * H), ev(3 * H, "user.active"),
                   ev(4 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": 2 * H})

    def test_idle_since_before_an_activation_trims_both(self):
        # Eine App kann sich ohne Eingabe in den Vordergrund holen; zählt trotzdem nicht.
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H, "app.activated", "Mail"), ev(2 * H + 600, "user.idle", since=T0 + 2 * H - 300),
                   ev(3 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H - 300})

    def test_terminated_active_app_stops_counting(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H, "app.terminated", "Safari"), ev(3 * H, "app.activated", "Mail"),
                   ev(4 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H, "Mail": H})

    def test_terminate_of_background_app_is_ignored(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H, "app.terminated", "Mail"), ev(3 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": 2 * H})

    def test_missing_terminate_is_closed_by_next_activation(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"),
                   ev(2 * H, "app.activated", "Mail"), ev(3 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H, "Mail": H})

    def test_frontmost_observed_at_start_counts_other_observed_do_not(self):
        day = run([ev(0, "agent.started"), ev(1, "app.observed", "Finder"),
                   ev(1, "app.observed", "Safari", frontmost=True), ev(1, "app.observed", "Mail"),
                   ev(H + 1, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H})

    def test_clean_restart_is_a_stopped_gap(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"), ev(2 * H, "agent.stopped"),
                   ev(5 * H, "agent.started"), ev(6 * H, "app.activated", "Mail"),
                   ev(7 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": H, "Mail": H})
        self.assertEqual([(g["reason"], g["seconds"]) for g in day["gaps"]], [("stopped", 3 * H)])

    def test_unclean_restart_cuts_at_last_event(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"), ev(2 * H, "app.launched", "Mail"),
                   ev(5 * H, "agent.started"), ev(5 * H + 1, "app.observed", "Mail", frontmost=True),
                   ev(6 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day)["Safari"], H)
        self.assertEqual(apps(day)["Mail"], H - 1)
        self.assertEqual([(g["reason"], g["start"], g["end"]) for g in day["gaps"]],
                         [("unclean", T0 + 2 * H, T0 + 5 * H)])

    def test_agent_still_stopped_gap_runs_until_now(self):
        day = run([ev(0, "agent.started"), ev(H, "agent.stopped")], now=3 * H)["days"][0]
        self.assertEqual([(g["reason"], g["seconds"]) for g in day["gaps"]], [("stopped", 2 * H)])
        self.assertTrue(day["partial"])

    def test_pause_is_a_gap_and_not_counted(self):
        day = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari"), ev(2 * H, "recording.paused"),
                   ev(3 * H, "recording.resumed"), ev(4 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Safari": 2 * H})
        self.assertEqual([(g["reason"], g["seconds"]) for g in day["gaps"]], [("paused", H)])

    def test_gap_across_midnight_is_split(self):
        first, second = run([ev(0, "agent.started"), ev(DAY - H, "agent.stopped"),
                             ev(DAY + 2 * H, "agent.started")], days=2)["days"]
        self.assertEqual(first["gaps"][0]["seconds"], H)
        self.assertEqual(second["gaps"][0]["seconds"], 2 * H)

    def test_counting_stops_at_now_and_future_days_are_empty(self):
        result = run([ev(0, "agent.started"), ev(H, "app.activated", "Safari")], days=2, now=3 * H)
        today, tomorrow = result["days"]
        self.assertEqual(apps(today), {"Safari": 2 * H})
        self.assertTrue(tomorrow["future"])
        self.assertEqual(tomorrow["apps"], [])

    def test_unknown_state_counts_nothing_until_activation(self):
        day = run([ev(H, "system.wake"), ev(2 * H, "app.activated", "Mail"), ev(3 * H, "system.sleep")])["days"][0]
        self.assertEqual(apps(day), {"Mail": H})

    def test_no_events_means_empty_day(self):
        day = run([])["days"][0]
        self.assertEqual((day["total_seconds"], day["apps"], day["gaps"]), (0, [], []))


class StoreAndRecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "data")
        start = time.time() - 2 * H
        self.boundaries = [start - H, start + 23 * H]
        self.store.event("agent.started", timestamp=start)
        self.store.event("app.activated", {"name": "Safari", "bundle_id": "com.apple.Safari"}, timestamp=start + 60)
        self.store.event("app.launched", {"name": "Mail", "bundle_id": "com.apple.mail"}, timestamp=start + 90)
        self.store.event("system.sleep", timestamp=start + 660)

    def tearDown(self):
        self.temp.cleanup()

    def test_store_summary_uses_stored_events(self):
        day = self.store.summary(self.boundaries)["days"][0]
        self.assertEqual(apps(day), {"Safari": 600})

    def test_recorder_offers_summary_with_validated_range(self):
        response = handle(self.store, lambda: "t" * 43, {"op": "summary", "args": {"boundaries": self.boundaries}})
        self.assertTrue(response["ok"])
        self.assertEqual(apps(response["result"]["days"][0]), {"Safari": 600})
        for boundaries in ([1.0], "x", [2.0, 1.0], [0, 30 * H], [float(i) for i in range(10)], [0, "1"]):
            response = handle(self.store, lambda: "t" * 43, {"op": "summary", "args": {"boundaries": boundaries}})
            self.assertEqual(response["status"], 400, boundaries)
        response = handle(self.store, lambda: "t" * 43,
                          {"op": "summary", "args": {"boundaries": self.boundaries, "now": 0}})
        self.assertEqual(response["status"], 400)


class BoundaryTests(unittest.TestCase):
    def test_local_midnights(self):
        days = day_boundaries("2026-03-28", 3)
        self.assertEqual(len(days), 4)
        for value in days:
            moment = datetime.datetime.fromtimestamp(value)
            self.assertEqual((moment.hour, moment.minute), (0, 0))
        self.assertEqual(datetime.datetime.fromtimestamp(days[0]).date(), datetime.date(2026, 3, 28))

    def test_invalid_ranges_rejected(self):
        tomorrow = datetime.date.today() + datetime.timedelta(days=5)
        for date, days in (("2026-3-1", 1), ("2026-13-01", 1), ("2026-01-01", 0), ("2026-01-01", 8),
                           ("1999-12-31", 1), (tomorrow.isoformat(), 1), ("", 1)):
            with self.assertRaises(ValueError, msg=(date, days)):
                day_boundaries(date, days)


class SummaryHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = Service(Store(Path(self.temp.name) / "state"))
        self.server = make_server(self.service, "correct-token", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.service.close()
        self.temp.cleanup()

    def get(self, path, token="correct-token"):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            connection.request("GET", path, headers={"Authorization": "Bearer " + token})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_summary_endpoint(self):
        today = datetime.date.today().isoformat()
        status, data = self.get(f"/api/summary?date={today}")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["days"]), 1)
        status, data = self.get(f"/api/summary?date={today}&days=7")
        self.assertEqual((status, len(data["days"])), (200, 7))
        for query in ("date=heute", f"date={today}&days=x", f"date={today}&days=8", ""):
            self.assertEqual(self.get("/api/summary?" + query)[0], 400, query)
        self.assertEqual(self.get(f"/api/summary?date={today}", token="wrong")[0], 401)


if __name__ == "__main__":
    unittest.main()
