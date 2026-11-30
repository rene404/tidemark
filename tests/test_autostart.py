import contextlib
import importlib.util
import io
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("autostart", ROOT / "scripts" / "autostart.py")
autostart = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(autostart)


def parse_error(argv):
    with contextlib.redirect_stderr(io.StringIO()) as stderr, \
            unittest.TestCase().assertRaises(SystemExit):
        autostart.parse_args(argv)
    return stderr.getvalue()


class AutostartArgumentTests(unittest.TestCase):
    def test_default_port_keeps_plain_run_command(self):
        args = autostart.parse_args(["install"])
        self.assertEqual(args.port, 8765)
        self.assertEqual(autostart.program_arguments(pathlib.Path("/x"), args.port),
                         ["/x/.venv/bin/python", "-m", "macscope", "run"])

    def test_custom_port_is_passed_to_the_agent(self):
        args = autostart.parse_args(["install", "--port", "8766"])
        self.assertEqual(autostart.program_arguments(pathlib.Path("/x"), args.port)[-2:], ["--port", "8766"])

    def test_invalid_ports_are_rejected(self):
        for value in ["abc", "80", "65536", "-1"]:
            with self.subTest(value=value):
                self.assertIn("Port muss", parse_error(["install", "--port", value]))

    def test_port_only_for_install(self):
        self.assertIn("nur für install", parse_error(["remove", "--port", "8766"]))
        self.assertEqual(autostart.parse_args(["remove"]).command, "remove")

    def test_unknown_command_is_rejected(self):
        self.assertIn("invalid choice", parse_error(["start"]))


class InstallerArgumentTests(unittest.TestCase):
    """Only the argument check of install-macos.sh; it exits before installing anything."""

    def run_installer(self, *args):
        return subprocess.run(["/bin/bash", str(ROOT / "scripts" / "install-macos.sh"), *args],
                              capture_output=True, text=True, timeout=30)

    def test_rejects_bad_port_and_unknown_options(self):
        for args in [("--port",), ("--port", "abc"), ("--port", "80"), ("--port", "70000"), ("--foo",)]:
            with self.subTest(args=args):
                result = self.run_installer(*args)
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stdout, "Aufruf|Port muss")


if __name__ == "__main__":
    unittest.main()
