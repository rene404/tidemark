import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from macscope import idle, managed
from macscope.idle import IdleWatcher
from macscope.service import Service
from macscope.store import Store

T0 = 1_800_000_000.0
THRESHOLD = 300


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.watcher = IdleWatcher(THRESHOLD)

    def test_no_event_below_threshold(self):
        self.assertEqual(self.watcher.poll(299, T0), [])
        self.assertIsNone(self.watcher.idle_since)

    def test_idle_is_backdated_to_last_input(self):
        [(kind, details)] = self.watcher.poll(300, T0)
        self.assertEqual(kind, "user.idle")
        self.assertEqual(details["since"], T0 - 300)
        self.assertIn("5 min", details["message"])
        self.assertEqual(self.watcher.poll(900, T0 + 600), [], "only one idle event per period")

    def test_active_reports_duration_until_the_new_input(self):
        self.watcher.poll(300, T0)
        # Eingabe 2 s vor der Abfrage: Leerlauf dauerte von T0-300 bis T0+598.
        [(kind, details)] = self.watcher.poll(2, T0 + 600)
        self.assertEqual(kind, "user.active")
        self.assertEqual(details["idle_seconds"], 898)
        self.assertIsNone(self.watcher.idle_since)

    def test_next_period_after_active(self):
        self.watcher.poll(300, T0)
        self.watcher.poll(0, T0 + 10)
        self.assertEqual(self.watcher.poll(299, T0 + 309), [])
        self.assertEqual(self.watcher.poll(300, T0 + 310)[0][0], "user.idle")

    def test_reset_ignores_time_before_it(self):
        # Eingabezähler läuft über den Ruhezustand weiter: kein sofortiger Leerlauf nach dem Aufwachen.
        self.watcher.reset(T0)
        self.assertEqual(self.watcher.poll(5000, T0 + 10), [])
        [(kind, details)] = self.watcher.poll(5300, T0 + 300)
        self.assertEqual((kind, details["since"]), ("user.idle", T0))

    def test_reset_ends_running_period_without_event(self):
        self.watcher.poll(300, T0)
        self.watcher.reset(T0 + 100)
        self.assertIsNone(self.watcher.idle_since)
        self.assertEqual(self.watcher.poll(0, T0 + 101), [])

    def test_unknown_or_invalid_seconds_are_ignored(self):
        self.assertEqual(self.watcher.poll(None, T0), [])
        self.assertEqual(self.watcher.poll(-1, T0), [])

    def test_valid_minutes(self):
        for value in (1, 5, 240):
            self.assertTrue(idle.valid_minutes(value))
        for value in (0, 241, "5", 5.0, True, None):
            self.assertFalse(idle.valid_minutes(value))


class FakeAdapter:
    def __init__(self):
        self.seconds = 0.0

    def idle_seconds(self):
        return self.seconds

    def is_running(self, target):
        return False


class ServiceIdleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "state")
        self.service = Service(self.store, idle_minutes=5)
        self.service.update([], None)
        self.adapter = FakeAdapter()

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def kinds(self):
        return [event["kind"] for event in reversed(self.store.events(limit=100)["events"])
                if event["kind"].startswith("user.")]

    def test_tick_records_idle_and_active_and_status(self):
        self.adapter.seconds = 400
        self.service.tick(self.adapter)
        self.assertIsNotNone(self.service.status()["idle_since"])
        self.assertEqual(self.service.status()["idle_minutes"], 5)
        self.adapter.seconds = 1
        self.service.tick(self.adapter)
        self.assertIsNone(self.service.status()["idle_since"])
        self.assertEqual(self.kinds(), ["user.idle", "user.active"])

    def test_adapter_without_idle_source_is_fine(self):
        self.service.tick(_NoIdleAdapter())
        self.assertEqual(self.kinds(), [])

    def test_failing_idle_source_does_not_break_tick(self):
        adapter = FakeAdapter()
        adapter.idle_seconds = lambda: 1 / 0
        with self.assertLogs("macscope.service", "ERROR"):
            self.service.tick(adapter)

    def test_no_idle_while_asleep_or_switched_away(self):
        for suspend, resume in (("system.sleep", "system.wake"), ("session.inactive", "session.active")):
            with self.subTest(suspend=suspend):
                self.service.record(suspend)
                self.service.watch_idle(10_000)
                self.assertEqual(self.kinds(), [])
                self.service.record(resume)
                self.service.watch_idle(10_000)
                self.assertEqual(self.kinds(), [], "time before resuming does not count")

    def test_sleep_ends_running_idle_period(self):
        self.service.watch_idle(400)
        self.service.record("system.sleep")
        self.assertIsNone(self.service.status()["idle_since"])

    def test_paused_records_nothing_and_resume_starts_fresh(self):
        self.service.toggle_pause()
        self.service.watch_idle(400)
        self.assertEqual(self.kinds(), [])
        self.service.toggle_pause()
        self.service.watch_idle(10_000)
        self.assertEqual(self.kinds(), [])


class _NoIdleAdapter:
    def is_running(self, target):
        return False


class ConfigTests(unittest.TestCase):
    BASE = {"target_user": "testuser"}

    def test_managed_default_and_custom(self):
        self.assertEqual(managed.parse(self.BASE).idle_minutes, 5)
        self.assertEqual(managed.parse({**self.BASE, "idle_minutes": 15}).idle_minutes, 15)

    def test_managed_rejects_invalid(self):
        for value in (0, 241, "10", 2.5):
            with self.subTest(value=value), self.assertRaises(managed.ManagedConfigError):
                managed.parse({**self.BASE, "idle_minutes": value})

    def test_cli_rejects_invalid(self):
        from macscope import __main__ as cli
        with tempfile.TemporaryDirectory() as data, \
                patch.object(sys, "argv", ["macscope", "run", "--demo", "--idle-minutes", "0", "--data-dir", data]), \
                patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
