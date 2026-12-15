import os
import pathlib
import subprocess
import unittest
from unittest import mock

from support import TempDirCase, run

import check_world


def git_init(path: str, *config: tuple[str, str], remote: str | None = None) -> None:
    subprocess.run(["git", "init", "-q", path], check=True)
    for key, value in config:
        subprocess.run(["git", "-C", path, "config", "--local", key, value], check=True)
    if remote:
        subprocess.run(["git", "-C", path, "remote", "add", "origin", remote], check=True)


class RemoteOwnerTests(unittest.TestCase):
    def test_reads_the_owner_from_each_url_form(self) -> None:
        urls = {
            "git@github-edwire:EdGraph-Private/eg-platform-saas.git": "edgraph-private",
            "https://github.com/EdGraph-OSS/thing": "edgraph-oss",
            "ssh://git@github.com/DiracSpace/.claude.git": "diracspace",
            "https://edwire@dev.azure.com/edwire/Project/_git/repo": "edwire",
            "git@ssh.dev.azure.com:v3/edwire/Project/repo": "edwire",
            "": "",
        }
        for url, owner in urls.items():
            with self.subTest(url=url):
                self.assertEqual(check_world.remote_owner(url), owner)


class CheckWorldTests(TempDirCase):
    def repo(self, *config: tuple[str, str], remote: str | None = None) -> str:
        path = os.path.join(self.dir, "repo")
        git_init(path, *config, remote=remote)
        return path

    def test_configured_world_wins_over_a_work_remote(self) -> None:
        path = self.repo(("claude.world", "personal"), remote="git@github-edwire:EdGraph-Private/x.git")
        result = run("check_world.py", "--dir", path)
        self.assertEqual(result.returncode, 1)
        self.assertIn("claude.world is personal", result.stdout)

    def test_configured_edwire_passes(self) -> None:
        result = run("check_world.py", "--dir", self.repo(("claude.world", "edwire")))
        self.assertEqual(result.returncode, 0)
        self.assertIn("work world", result.stdout)

    def test_work_remote_owner_passes_without_config(self) -> None:
        result = run("check_world.py", "--dir", self.repo(remote="git@github-edwire:EdGraph-Private/x.git"))
        self.assertEqual(result.returncode, 0)

    def test_personal_remote_owner_is_refused(self) -> None:
        result = run("check_world.py", "--dir", self.repo(remote="git@github-diracspace:DiracSpace/x.git"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("NOT the work world", result.stdout)

    def test_no_signal_is_refused(self) -> None:
        result = run("check_world.py", "--dir", self.repo())
        self.assertEqual(result.returncode, 1)
        self.assertIn("no origin remote", result.stdout)

    def test_folder_under_documents_edwire_passes(self) -> None:
        home = os.path.join(self.dir, "home")
        path = os.path.join(home, "Documents", "edwire", "service")
        os.makedirs(path)
        with mock.patch("pathlib.Path.home", return_value=pathlib.Path(home)):
            self.assertTrue(check_world.check(pathlib.Path(path))[0])


if __name__ == "__main__":
    unittest.main()
