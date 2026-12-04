import sys
import tempfile
import unittest
from pathlib import Path

from macscope.screenlock import LockWatcher, screen_locked_source
from macscope.service import Service
from macscope.store import Store

T0 = 1_800_000_000.0


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.watcher = LockWatcher()

    def test_unlocked_at_start_is_silent(self):
        self.assertEqual(self.watcher.observe(False, T0), [])
        self.assertIs(self.watcher.locked, False)

    def test_locked_at_start_is_marked_initial(self):
        [(kind, details)] = self.watcher.observe(True, T0)
        self.assertEqual(kind, "screen.locked")
        self.assertTrue(details["initial"])
        self.assertEqual(self.watcher.locked_since, T0)

    def test_lock_and_unlock_with_duration(self):
        self.watcher.observe(False, T0)
        [(kind, details)] = self.watcher.observe(True, T0 + 10)
        self.assertEqual(kind, "screen.locked")
        self.assertNotIn("initial", details)
        [(kind, details)] = self.watcher.observe(False, T0 + 610)
        self.assertEqual(kind, "screen.unlocked")
        self.assertEqual(details["locked_seconds"], 600)
        self.assertIn("10 min", details["message"])
        self.assertIsNone(self.watcher.locked_since)

    def test_repeated_and_unknown_observations_are_ignored(self):
        # Mitteilung und Abfrage melden dieselbe Sperre: nur ein Ereignis.
        self.watcher.observe(False, T0)
        self.assertEqual(len(self.watcher.observe(True, T0 + 1)), 1)
        self.assertEqual(self.watcher.observe(True, T0 + 2), [])
        self.assertEqual(self.watcher.observe(None, T0 + 3), [])
        self.assertTrue(self.watcher.locked)
        self.assertEqual(self.watcher.locked_since, T0 + 1)


class FakeAdapter:
    def __init__(self):
        self.locked = False
        self.seconds = 0.0

    def screen_locked(self):
        return self.locked

    def idle_seconds(self):
        return self.seconds

    def is_running(self, target):
        return False


class ServiceLockTests(unittest.TestCase):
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
                if event["kind"].split(".")[0] in ("screen", "user")]

    def test_tick_records_lock_unlock_and_status(self):
        self.service.tick(self.adapter)
        self.adapter.locked = True
        self.service.tick(self.adapter)
        self.service.tick(self.adapter)
        self.assertIsNotNone(self.service.status()["screen_locked_since"])
        self.adapter.locked = False
        self.service.tick(self.adapter)
        self.assertIsNone(self.service.status()["screen_locked_since"])
        self.assertEqual(self.kinds(), ["screen.locked", "screen.unlocked"])

    def test_locked_time_is_not_idle(self):
        self.adapter.locked = True
        self.adapter.seconds = 10_000
        self.service.tick(self.adapter)
        self.assertEqual(self.kinds(), ["screen.locked"])
        self.adapter.locked = False
        self.service.tick(self.adapter)
        self.assertEqual(self.kinds(), ["screen.locked", "screen.unlocked"],
                         "time while locked does not count after unlocking")

    def test_lock_ends_running_idle_period(self):
        self.service.watch_idle(400)
        self.service.watch_lock(True)
        self.assertIsNone(self.service.status()["idle_since"])

    def test_wake_while_still_locked_keeps_idle_suspended(self):
        self.service.watch_lock(False)
        self.service.watch_lock(True)
        self.service.record("system.sleep")
        self.service.record("system.wake")
        self.service.watch_idle(10_000)
        self.assertEqual(self.kinds(), ["screen.locked"])

    def test_failing_lock_source_does_not_break_tick(self):
        self.adapter.screen_locked = lambda: 1 / 0
        with self.assertLogs("macscope.service", "ERROR"):
            self.service.tick(self.adapter)

    def test_paused_records_no_lock_events(self):
        self.service.watch_lock(False)
        self.service.toggle_pause()
        self.service.watch_lock(True)
        self.service.toggle_pause()
        self.service.watch_lock(True)
        self.assertEqual(self.kinds(), [])


@unittest.skipUnless(sys.platform == "darwin", "CoreGraphics nur auf macOS")
class SourceTests(unittest.TestCase):
    def test_source_answers_with_bool_or_none(self):
        source = screen_locked_source()
        self.assertIsNotNone(source)
        self.assertIn(source(), (True, False, None))


if __name__ == "__main__":
    unittest.main()
