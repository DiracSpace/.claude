"""Shared helpers for the tests: run a script the way the skill does, and read its output."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the skill directory unchanged

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
TEMPLATES = os.path.join(os.path.dirname(SCRIPTS), "templates")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


def run(script: str, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    """Run `python -I scripts/<script> ...` and capture text output. A hang fails the test instead of the run."""
    return subprocess.run([sys.executable, "-I", "-B", os.path.join(SCRIPTS, script), *args], capture_output=True, text=True, encoding="utf-8", timeout=timeout)


class TempDirCase(unittest.TestCase):
    """A test case with a fresh directory, removed afterwards."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = self._temp.name

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)

    def write(self, name: str, text: str) -> str:
        path = self.path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return path
