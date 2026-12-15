"""Read GitHub through `gh api`, and say plainly why a call could not be made.

Used by branch_context.py, config_diff.py and package_check.py. A call that cannot be made because of the
investigator's environment (no gh, not signed in, a token without a scope) raises Unavailable, whose text says how
to fix it. The scripts print it and exit 2, so the skill can relay it and carry on without that check.
"""
import json
import shutil
import subprocess
import urllib.parse

TIMEOUT_SECONDS = 60


class Unavailable(Exception):
    """The environment does not allow this call. The message tells the investigator how to resolve it."""


class NotFound(Exception):
    """GitHub answered 404."""


def gh_path() -> str:
    path = shutil.which("gh")
    if not path:
        raise Unavailable("the GitHub CLI is not installed. Install it from https://cli.github.com, run `gh auth login`, then run this again.")
    return path


def explain(stderr: str) -> Exception:
    text = stderr.strip()
    low = text.lower()
    if "gh auth login" in low or "not logged in" in low or "http 401" in low or "bad credentials" in low:
        return Unavailable("the GitHub CLI is not signed in, or its token has expired. Run `gh auth login`, then run this again.")
    if "read:packages" in low or "required scopes" in low or "http 403" in low:
        return Unavailable(
            "GitHub refused the call (HTTP 403): the active account has no access, or the rate limit is spent. "
            "For the package feed, the token needs the read:packages scope: "
            "run `gh auth refresh -s read:packages`, or `gh auth switch` to an account that has it (see `gh auth status`). "
            "For a repository, the account needs access to its organization, and SSO may need authorizing."
        )
    if "http 404" in low or "not found" in low:
        return NotFound(text.splitlines()[0] if text else "not found")
    return RuntimeError(text.splitlines()[0] if text else "gh api failed")


def api(endpoint: str, *extra: str, raw: bool = False) -> bytes:
    """Call `gh api` and return the body. The endpoint has no leading slash: Git Bash rewrites one as a file path."""
    gh = gh_path()
    args = [gh, "api", endpoint.lstrip("/"), *extra]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw"]
    try:
        result = subprocess.run(args, capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise Unavailable(f"`gh api {endpoint}` did not answer within {TIMEOUT_SECONDS} seconds.") from None
    if result.returncode != 0:
        raise explain(result.stderr.decode("utf-8", "replace") + result.stdout.decode("utf-8", "replace"))
    return result.stdout


def json_api(endpoint: str, *extra: str) -> object:
    return json.loads(api(endpoint, *extra))


def read_file(repo: str, path: str, ref: str) -> str:
    quoted = "/".join(urllib.parse.quote(part) for part in path.split("/"))
    return api(f"repos/{repo}/contents/{quoted}?ref={urllib.parse.quote(ref, safe='')}", raw=True).decode("utf-8", "replace")
