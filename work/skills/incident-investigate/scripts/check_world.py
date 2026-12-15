"""Say whether the current repository belongs to the work world (EdWire / EdGraph).

Run as: python -I check_world.py [--dir PATH]

Decides in the order of the workspaces rule, and stops at the first signal that is present:
  1. `claude.world` in the repository's local git config.
  2. The folder: PATH is inside ~/Documents/edwire.
  3. The `origin` remote owner: EdGraph-Private, EdGraph-OSS or EdWire (a GitHub owner, or the Azure DevOps organization).

Prints one line. Exit 0 when the repository is in the work world; 1 when it is not, or when no signal settles it.
"""
import argparse
import pathlib
import re
import subprocess
import sys

WORLD = "edwire"
WORK_OWNERS = {"edgraph-private", "edgraph-oss", "edwire"}
# git@host:Owner/repo.git, ssh://git@host/Owner/repo, https://github.com/Owner/repo, https://dev.azure.com/Org/..., git@ssh.dev.azure.com:v3/Org/...
OWNER = re.compile(r"^(?:[\w+.-]+://)?(?:[^@/]+@)?[^/:]+[:/](?:v3/)?([^/]+)/", re.IGNORECASE)


def git(directory: pathlib.Path, *args: str) -> str:
    try:
        result = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True, encoding="utf-8", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def remote_owner(url: str) -> str:
    match = OWNER.match(url.strip())
    return match.group(1).lower() if match else ""


def check(directory: pathlib.Path) -> tuple[bool, str]:
    configured = git(directory, "config", "--get", "claude.world").lower()
    if configured:
        return configured == WORLD, f"claude.world is {configured}"

    work_folder = (pathlib.Path.home() / "Documents" / WORLD).resolve()
    if directory.resolve().is_relative_to(work_folder):
        return True, f"folder is inside {work_folder}"

    url = git(directory, "remote", "get-url", "origin")
    owner = remote_owner(url)
    if owner:
        return owner in WORK_OWNERS, f"origin owner is {owner}"

    return False, "no claude.world, not under Documents/edwire, and no origin remote"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=pathlib.Path, default=pathlib.Path.cwd())
    args = parser.parse_args()

    in_work, reason = check(args.dir)
    if in_work:
        print(f"work world: {reason}")
        return 0
    print(f"NOT the work world: {reason}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
