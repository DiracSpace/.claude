"""Shared test helpers. The import puts the skill's scripts folder on sys.path."""

import gzip
import io
import json
import shutil
import sys
import urllib.error
from collections.abc import Callable
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

from lockfiles import NUGET, PUBLIC_NUGET_FEED, Package  # noqa: E402


def fixture_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def place_lockfile(folder: Path, fixture: str, name: str) -> Path:
    """Copy a fixture into the folder under the lockfile name the parser expects."""
    target = folder / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / fixture, target)
    return target


def http_error(code: int, headers: dict | None = None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.test", code, "x", headers or {}, io.BytesIO(b""))  # ty: ignore[invalid-argument-type]


class InOrder:
    """Several answers for one route, served one per request; the last one repeats."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)

    def next(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


type Answer = bytes | dict | Exception | InOrder | Callable[[object], bytes | dict]


class Router:
    """Stands in for urlopen: answers by the first URL fragment that matches, and records every request.

    An answer is raw bytes, a dict sent as JSON, an exception to raise, an InOrder of those,
    or a callable that takes the request and returns bytes or a dict.
    """

    def __init__(self, routes: dict[str, Answer]) -> None:
        self.routes = routes
        self.requests: list = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        for fragment, answer in self.routes.items():
            if fragment not in request.full_url:
                continue
            if isinstance(answer, InOrder):
                answer = answer.next()
            if isinstance(answer, Exception):
                raise answer
            if callable(answer):
                answer = answer(request)
            if isinstance(answer, bytes):
                return io.BytesIO(answer)
            return io.BytesIO(json.dumps(answer).encode("utf-8"))
        raise AssertionError(f"unexpected request to {request.full_url}")

    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]

    def bodies(self, fragment: str) -> list[dict]:
        return [json.loads(r.data) for r in self.requests if fragment in r.full_url and r.data]


def gzipped(data: dict) -> bytes:
    return gzip.compress(json.dumps(data).encode("utf-8"))


def no_sleep(seconds: float) -> None:
    return None


CONTOSO = Package(NUGET, "Contoso.Example.Models", "10.0.0")
PRIVATE_FEED = "https://feed.example.com/nuget/v3/index.json"
FEEDS = [PUBLIC_NUGET_FEED, PRIVATE_FEED]
PUBLIC_CONTOSO = "registration5-gz-semver2/contoso.example.models/index.json"


def registration(published: str) -> dict:
    return {"items": [{"items": [{"catalogEntry": {"version": "10.0.0", "published": published}}]}]}


def feed_routes(published: str, **extra) -> dict:
    return {
        "feed.example.com/nuget/v3/index.json": {
            "resources": [{"@id": "https://feed.example.com/nuget/reg/", "@type": "RegistrationsBaseUrl/3.6.0"}]
        },
        "feed.example.com/nuget/reg/contoso.example.models/index.json": registration(published),
        **extra,
    }
