import errno
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from macscope.__main__ import startup_error_message

ROOT = Path(__file__).resolve().parent.parent


class StartupErrorTests(unittest.TestCase):
    def test_busy_port_message_names_port_and_option(self):
        message = startup_error_message(OSError(errno.EADDRINUSE, "Address already in use"), 9999)
        self.assertIn("Port 9999 ist schon belegt", message)
        self.assertIn("--port", message)

    def test_other_errors_keep_original_text(self):
        message = startup_error_message(OSError(errno.EACCES, "Permission denied"), 9999)
        self.assertIn("Permission denied", message)

    def test_busy_port_is_reported_on_stderr_without_terminal(self):
        with socket.socket() as blocker, tempfile.TemporaryDirectory() as data:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            port = blocker.getsockname()[1]
            result = subprocess.run(
                [sys.executable, "-m", "macscope", "run", "--demo", "--port", str(port), "--data-dir", data],
                cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"Port {port} ist schon belegt", result.stderr)


if __name__ == "__main__":
    unittest.main()
