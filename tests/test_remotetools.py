import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from macscope import managed
from macscope.installs import READ_GRACE, InstallWatcher, find_apps, read_bundle
from macscope.remotetools import RemoteTools, valid_pattern
from macscope.service import Service
from macscope.store import Store

T0 = 1_800_000_000.0


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.tools = RemoteTools()

    def test_builtin_bundles(self):
        for bundle in ("com.philandro.anydesk", "com.teamviewer.TeamViewer", "com.teamviewer.TeamViewerQS",
                       "com.carriez.rustdesk", "com.splashtop.stb.macosx", "org.chromium.chromoting",
                       "COM.CARRIEZ.RUSTDESK"):
            with self.subTest(bundle=bundle):
                self.assertTrue(self.tools.matches(bundle))

    def test_prefix_needs_the_dot(self):
        self.assertFalse(self.tools.matches("com.teamviewerish.app"))
        self.assertFalse(self.tools.matches("org.mozilla.firefox", "Firefox"))
        self.assertFalse(self.tools.matches(None, None))

    def test_name_catches_custom_bundle_ids(self):
        self.assertTrue(self.tools.matches("connectwisecontrol-1a2b3c", "ScreenConnect Client"))

    def test_additions(self):
        tools = RemoteTools(["com.example.helpdesk", "net.remote.*"])
        self.assertTrue(tools.matches("com.example.helpdesk"))
        self.assertFalse(tools.matches("com.example.helpdesk2"))
        self.assertTrue(tools.matches("net.remote.viewer"))
        self.assertTrue(tools.matches("com.teamviewer.TeamViewer"), "built-in list stays")

    def test_invalid_patterns(self):
        for value in ("", "*", "com.x.*.y", "com x", 5, None, "a" * 201):
            self.assertFalse(valid_pattern(value), value)
        with self.assertRaises(ValueError):
            RemoteTools(["com x"])


def make_app(directory: Path, name, bundle_id, wrapped=False):
    app = directory / f"{name}.app"
    info = (app / "Wrapper" / f"{name}.app") if wrapped else (app / "Contents")
    info.mkdir(parents=True)
    (info / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle_id, "CFBundleName": name}))
    return str(app)


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_find_apps_one_level_deep_but_not_inside_bundles(self):
        top = make_app(self.root, "Top", "com.example.top")
        (self.root / "Vendor").mkdir()
        nested = make_app(self.root / "Vendor", "Nested", "com.example.nested")
        make_app(Path(top) / "Contents", "Helper", "com.example.helper")
        self.assertEqual(find_apps([self.root, self.root / "missing"]), {top, nested})

    def test_read_bundle_mac_and_wrapped_ios(self):
        self.assertEqual(read_bundle(make_app(self.root, "Mac", "com.example.mac")),
                         {"name": "Mac", "bundle_id": "com.example.mac"})
        self.assertEqual(read_bundle(make_app(self.root, "Phone", "com.example.phone", wrapped=True)),
                         {"name": "Phone", "bundle_id": "com.example.phone"})
        (self.root / "Broken.app").mkdir()
        self.assertIsNone(read_bundle(str(self.root / "Broken.app")))


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.paths = {"/Applications/Safari.app"}
        self.bundles = {"/Applications/Safari.app": {"name": "Safari", "bundle_id": "com.apple.Safari"}}
        self.added = {}
        self.watcher = InstallWatcher(roots=[], reader=self.bundles.get,
                                      added_at=self.added.get, lister=lambda roots: set(self.paths))

    def add(self, path, name, bundle_id, readable=True):
        self.paths.add(path)
        if readable:
            self.bundles[path] = {"name": name, "bundle_id": bundle_id}

    def test_first_scan_learns_without_reporting(self):
        self.assertEqual(self.watcher.scan(T0), [])
        self.assertEqual(self.watcher.scan(T0 + 5), [])

    def test_new_app_reported_once(self):
        self.watcher.scan(T0)
        self.add("/Applications/Notes2.app", "Notes2", "com.example.notes")
        [app] = self.watcher.scan(T0 + 5)
        self.assertEqual(app, {"name": "Notes2", "bundle_id": "com.example.notes",
                               "path": "/Applications/Notes2.app", "while_offline": False})
        self.assertEqual(self.watcher.scan(T0 + 10), [])

    def test_removed_and_readded_path_is_not_reported_again(self):
        # Updates tauschen das Bundle kurz aus.
        self.watcher.scan(T0)
        self.paths.discard("/Applications/Safari.app")
        self.watcher.scan(T0 + 5)
        self.paths.add("/Applications/Safari.app")
        self.assertEqual(self.watcher.scan(T0 + 10), [])

    def test_waits_for_readable_bundle_then_falls_back(self):
        self.watcher.scan(T0)
        self.add("/Applications/Copying.app", "Copying", "com.example.copy", readable=False)
        self.assertEqual(self.watcher.scan(T0 + 5), [])
        [app] = self.watcher.scan(T0 + 5 + READ_GRACE)
        self.assertEqual((app["name"], app["bundle_id"]), ("Copying", ""))

    def test_becomes_readable_within_grace(self):
        self.watcher.scan(T0)
        self.add("/Applications/Copying.app", "Copying", "com.example.copy", readable=False)
        self.watcher.scan(T0 + 5)
        self.bundles["/Applications/Copying.app"] = {"name": "Copying", "bundle_id": "com.example.copy"}
        [app] = self.watcher.scan(T0 + 10)
        self.assertEqual(app["bundle_id"], "com.example.copy")

    def test_apps_added_while_agent_was_down(self):
        self.add("/Applications/New.app", "New", "com.example.new")
        self.added.update({"/Applications/New.app": T0 - 100, "/Applications/Safari.app": T0 - 10_000})
        [app] = self.watcher.scan(T0, since=T0 - 1000)
        self.assertEqual((app["name"], app["while_offline"]), ("New", True))

    def test_first_ever_start_reports_nothing(self):
        self.added["/Applications/Safari.app"] = T0 - 10
        self.assertEqual(self.watcher.scan(T0, since=None), [])


class FakeWatcher:
    def __init__(self):
        self.next = []

    def scan(self, now, since=None):
        found, self.next = self.next, []
        return found


class FakeAdapter:
    def __init__(self):
        self.install_watcher = FakeWatcher()

    def is_running(self, target):
        return False


ANYDESK = {"name": "AnyDesk", "bundle_id": "com.philandro.anydesk", "pid": 900, "launched_at": "1"}
NOTES = {"name": "Notizen", "bundle_id": "com.apple.Notes", "pid": 901, "launched_at": "2"}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "state")
        self.service = Service(self.store)
        self.service.update([], None)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def events(self, *kinds):
        return [(e["kind"], e["app_name"], e["details"].get("reason"))
                for e in reversed(self.store.events(limit=100)["events"]) if e["kind"] in kinds]

    def test_launch_and_running_at_start_are_flagged(self):
        self.service.record("app.launched", ANYDESK)
        self.service.record("app.observed", ANYDESK)
        self.service.record("app.activated", ANYDESK)
        self.service.record("app.launched", NOTES)
        self.assertEqual(self.events("app.launched", "security.remote_tool"), [
            ("app.launched", "AnyDesk", None), ("security.remote_tool", "AnyDesk", "launched"),
            ("security.remote_tool", "AnyDesk", "running"), ("app.launched", "Notizen", None)])

    def test_installs(self):
        adapter = FakeAdapter()
        adapter.install_watcher.next = [
            {"name": "RustDesk", "bundle_id": "com.carriez.rustdesk", "path": "/Applications/RustDesk.app"},
            {"name": "Pages", "bundle_id": "com.apple.iWork.Pages", "path": "/Applications/Pages.app",
             "while_offline": True}]
        self.service.tick(adapter)
        self.service.tick(adapter)
        self.assertEqual(self.events("app.installed", "security.remote_tool"), [
            ("security.remote_tool", "RustDesk", "installed"), ("app.installed", "Pages", None)])
        [pages] = self.store.events(kind="app.installed")["events"]
        self.assertTrue(pages["details"]["while_offline"])
        self.assertIn("Update", pages["details"]["message"])
        [rustdesk] = self.store.events(kind="security.remote_tool")["events"]
        self.assertEqual(rustdesk["details"]["path"], "/Applications/RustDesk.app")

    def test_failing_watcher_does_not_break_tick(self):
        adapter = FakeAdapter()
        adapter.install_watcher.scan = lambda now, since=None: 1 / 0
        with self.assertLogs("macscope.service", "ERROR"):
            self.service.tick(adapter)

    def test_status_lists_running_remote_tools(self):
        self.assertEqual(self.service.status()["remote_tools_running"], [])
        self.service.update([ANYDESK, NOTES], NOTES)
        self.assertEqual(self.service.status()["remote_tools_running"], ["AnyDesk"])

    def test_previous_event_time_is_taken_before_agent_start(self):
        self.store.event("app.launched", NOTES, timestamp=T0)
        service = Service(self.store)
        self.assertEqual(service.previous_event_at, T0)
        service.close()

    def test_paused_flags_nothing(self):
        self.service.toggle_pause()
        self.service.record("app.launched", ANYDESK)
        self.assertEqual(self.events("security.remote_tool"), [])


class ConfigTests(unittest.TestCase):
    BASE = {"target_user": "testuser"}

    def test_managed(self):
        self.assertEqual(managed.parse(self.BASE).remote_tools, ())
        self.assertEqual(managed.parse({**self.BASE, "remote_tools": ["com.example.*"]}).remote_tools,
                         ("com.example.*",))
        for value in ("com.example", ["com x"], [3]):
            with self.subTest(value=value), self.assertRaises(managed.ManagedConfigError):
                managed.parse({**self.BASE, "remote_tools": value})

    def test_cli_rejects_invalid(self):
        from macscope import __main__ as cli
        with tempfile.TemporaryDirectory() as data, \
                patch.object(sys, "argv", ["macscope", "run", "--demo", "--remote-tool", "com x", "--data-dir", data]), \
                patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
