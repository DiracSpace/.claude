"""HTTP layer for the GBM+ live reads: an allowlist of read requests, a request ledger, pacing and redaction.

Every script that talks to GBM+ goes through `GbmClient`. It owns four guarantees, so no entry script has to:

- Only the requests in `gbm-api.md` can be sent. Any other method or URL raises `UnsafeRequestError` before a byte
  leaves.
- A ledger file of request times keeps the budgets across runs (10 a minute and 200 a day by default). GBM publishes
  no limits, so the budgets are ours, small, and a variable can only lower them.
- Requests are spaced by a random pause, so the load is small and uneven. The clock, the sleep and the random source
  are passed in, so tests never sleep.
- Tokens and the account email are wrapped in `Secret`, and every logged or raised text passes through `redact`.

A refusal is never retried: a 401, 403 or 429 ends the run. Only a 5xx answer or a dropped connection gets one more try,
and only on the read requests the allowlist holds, which are safe to repeat.

Exit codes shared by the entry scripts: 0 done, 2 a wrong argument or no session, 3 the session was refused,
4 a request budget was reached, 5 the service failed.
"""

import json
import logging
import os
import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

logger: logging.Logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_CAP = 4
EXIT_SERVICE = 5

CLIENT_ID = "7c464570619a417080b300076e163289"  # the web app's public client id, not a secret
USER_AGENT = "finance-skills/0.1"

AUTH_HOST = "https://auth.gbm.com"
API_HOST = "https://api.gbm.com"
HOMEBROKER_HOST = "https://homebroker-api.gbm.com"
LOGIN_URL = f"{AUTH_HOST}/api/v1/session/user"
CHALLENGE_URL = f"{AUTH_HOST}/api/v1/session/user/challenge"
REFRESH_URL = f"{AUTH_HOST}/api/v1/session/user/refresh"
CONTRACTS_URL = f"{API_HOST}/v1/contracts"
POSITIONS_URL = f"{HOMEBROKER_HOST}/GBMP/api/Portfolio/GetPositionSummary"
ORDERS_URL = f"{HOMEBROKER_HOST}/GBMP/api/Operation/GetBlotterOrders"

_ACCOUNTS_URL = re.compile(rf"{re.escape(API_HOST)}/v2/contracts/[0-9a-fA-F-]{{8,64}}/accounts")
_READ_REQUESTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(re.escape(CONTRACTS_URL))),
    ("GET", _ACCOUNTS_URL),
    ("POST", re.compile(re.escape(POSITIONS_URL))),
    ("POST", re.compile(re.escape(ORDERS_URL))),
)
_AUTH_REQUESTS: frozenset[str] = frozenset({LOGIN_URL, CHALLENGE_URL, REFRESH_URL})

TIMEOUT = httpx.Timeout(15.0, connect=10.0)
_ATTEMPTS = 2
_BLOCK_DEFAULT = timedelta(minutes=15)
_BLOCK_MAX = timedelta(hours=24)
_LEDGER_KEEP = timedelta(hours=26)
_DAMAGED_LEDGER_SCALE = 0.25
_BODY_LIMIT = 300


class GbmError(Exception):
    """Base of every error the live reads raise on purpose. `exit_code` is what an entry script returns."""

    exit_code: int = EXIT_SERVICE


class UsageError(GbmError):
    """A wrong argument, a bad setting, or a state the user must fix first."""

    exit_code = EXIT_USAGE


class SessionMissingError(UsageError):
    """There is no saved session. The user runs the login."""


class SessionRefusedError(GbmError):
    """GBM refused the login, the renewal or the token. Never retried."""

    exit_code = EXIT_REFUSED


class RequestCapError(GbmError):
    """A request budget would be passed, or the service asked us to wait. `retry_after` is when to try again."""

    exit_code = EXIT_CAP

    def __init__(self, message: str, retry_after: datetime | None = None, *, waitable: bool = False) -> None:
        super().__init__(message)
        self.retry_after: datetime | None = retry_after
        self.waitable: bool = waitable  # a minute budget only needs a short wait; a day budget or a block stops the run


class ServiceError(GbmError):
    """The service failed, or answered something this code does not understand."""

    exit_code = EXIT_SERVICE


class UnsafeRequestError(GbmError):
    """A request outside the allowlist. A bug in the caller, never a user error."""

    exit_code = EXIT_SERVICE


class Secret:
    """Holds a value that must never reach a log, a traceback or a JSON dump by accident.

    `repr` and `str` give `***`. The value leaves only through `reveal()`, called where it is used. This masks
    accidents;
    it does not protect memory.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value: str = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(***)"

    def __str__(self) -> str:
        return "***"

    def __bool__(self) -> bool:
        return bool(self._value)

    def __reduce__(self) -> Any:
        raise TypeError("a Secret is never pickled")


_SECRET_JSON = re.compile(
    r'("[^"]*(?:token|password|secret|session|code|authorization|user|email|clientid|contractid|accountid|request)[^"]*"'
    r'\s*:\s*)"[^"]*"',
    re.IGNORECASE,
)
_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")


def redact(text: str, known: tuple[str, ...] = ()) -> str:
    """Masks tokens, emails, secret-looking JSON values and every literal in `known` (such as a contract id)."""
    cleaned: str = _SECRET_JSON.sub(r'\1"***"', text)
    cleaned = _JWT.sub("***", _BEARER.sub("Bearer ***", cleaned))
    cleaned = _EMAIL.sub("***", cleaned)
    for literal in known:
        if literal and len(literal) >= 4:
            cleaned = cleaned.replace(literal, "***")
    return cleaned


def _clip(text: str, limit: int = _BODY_LIMIT) -> str:
    return text if len(text) <= limit else f"{text[:limit]}... [{len(text) - limit} more characters]"


def utc_now() -> datetime:
    return datetime.now(UTC)


def write_json_atomic(path: Path, payload: Any, *, mode: int | None = None) -> None:
    """Writes a file in one step, so a failed write leaves the old file whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path = path.with_name(f".{path.name}.tmp")
    flags: int = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor: int = os.open(temporary, flags, mode if mode is not None else 0o666)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    os.replace(temporary, path)


@dataclass(frozen=True)
class Budget:
    """The request budgets. A setting can only lower a default, so a typo never opens the tap."""

    per_minute: int = 10
    per_day: int = 200
    days_per_run: int = 31
    first_pause: tuple[float, float] = (1.0, 3.0)
    pause: tuple[float, float] = (3.0, 9.0)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Budget:
        defaults = cls()
        return cls(
            per_minute=_lowered(environ, "GBM_MAX_PER_MINUTE", defaults.per_minute),
            per_day=_lowered(environ, "GBM_MAX_PER_DAY", defaults.per_day),
            days_per_run=_lowered(environ, "GBM_MAX_DAYS_PER_RUN", defaults.days_per_run),
        )


def _lowered(environ: Mapping[str, str], name: str, default: int) -> int:
    raw: str | None = environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value: int = int(raw)
    except ValueError as error:
        raise UsageError(f"{name} must be a whole number, got '{raw}'.") from error
    if value < 1:
        raise UsageError(f"{name} must be 1 or more, got {value}.")
    return min(value, default)


@dataclass
class Ledger:
    """The time of every request, so the budgets hold across runs. A damaged file cuts the budgets to a quarter."""

    path: Path | None = None
    requests: list[datetime] = field(default_factory=list)
    blocked_until: datetime | None = None
    damaged: bool = False

    @classmethod
    def load(cls, path: Path, now: datetime) -> Ledger:
        if not path.exists():
            return cls(path=path)
        try:
            raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            stamps: list[datetime] = [datetime.fromisoformat(item) for item in raw["requests"]]
            blocked: str | None = raw.get("blocked_until")
            until: datetime | None = datetime.fromisoformat(blocked) if blocked else None
            kept: list[datetime] = [stamp for stamp in stamps if now - stamp < _LEDGER_KEEP]
        except OSError, ValueError, KeyError, TypeError:
            logger.warning("The request ledger is damaged, so past usage is unknown.")
            return cls(path=path, damaged=True)
        return cls(path=path, requests=kept, blocked_until=until)

    def refusal(self, now: datetime, budget: Budget) -> RequestCapError | None:
        """The error for a request that would pass a budget or arrive while the service asked us to wait."""
        if self.blocked_until is not None and now < self.blocked_until:
            return RequestCapError(
                f"the service asked us to wait until {self.blocked_until.isoformat()}", self.blocked_until
            )
        scale: float = _DAMAGED_LEDGER_SCALE if self.damaged else 1.0
        per_minute: int = max(1, int(budget.per_minute * scale))
        per_day: int = max(1, int(budget.per_day * scale))
        last_minute: list[datetime] = [stamp for stamp in self.requests if now - stamp < timedelta(minutes=1)]
        if len(last_minute) >= per_minute:
            return RequestCapError(
                f"{per_minute} requests a minute reached", min(last_minute) + timedelta(minutes=1), waitable=True
            )
        last_day: list[datetime] = [stamp for stamp in self.requests if now - stamp < timedelta(hours=24)]
        if len(last_day) >= per_day:
            return RequestCapError(f"{per_day} requests a day reached", min(last_day) + timedelta(hours=24))
        return None

    def record(self, now: datetime) -> None:
        self.requests.append(now)
        self.save()

    def block(self, until: datetime) -> None:
        self.blocked_until = until
        self.save()

    def save(self) -> None:
        if self.path is None:
            return
        payload: dict[str, Any] = {
            "requests": [stamp.isoformat() for stamp in self.requests],
            "blocked_until": self.blocked_until.isoformat() if self.blocked_until else None,
        }
        write_json_atomic(self.path, payload)


@dataclass
class Pacer:
    """Sleeps a random time between two requests. The sleep and the random source are passed in for tests."""

    budget: Budget
    sleep: Callable[[float], None] = time.sleep
    rng: random.Random = field(default_factory=random.Random)
    _sent: int = 0

    def wait(self) -> None:
        low, high = self.budget.first_pause if self._sent == 0 else self.budget.pause
        self._sent += 1
        self.sleep(self.rng.uniform(low, high))


@dataclass(frozen=True)
class Credentials:
    """What a request needs from the session: the token and the device's place."""

    access_token: Secret
    latitude: float
    longitude: float


def _device_headers(latitude: float, longitude: float) -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "device-latitude": str(latitude),
        "device-longitude": str(longitude),
    }


def _parse(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as error:
        raise ServiceError(f"the service answered something that is not JSON (HTTP {response.status_code})") from error


def _failure(response: httpx.Response, known: tuple[str, ...]) -> GbmError | None:
    """Maps a status to the error it means, or None when the answer is a success."""
    status: int = response.status_code
    if status < 400:
        return None
    detail: str = _clip(redact(response.text, known))
    if status in (401, 403, 422):
        return SessionRefusedError(f"GBM refused the request (HTTP {status}): {detail}")
    if status == 429:
        wait: str | None = response.headers.get("Retry-After")
        seconds: float = float(wait) if wait and wait.replace(".", "", 1).isdigit() else _BLOCK_DEFAULT.total_seconds()
        seconds = min(seconds, _BLOCK_MAX.total_seconds())  # a huge Retry-After must not block the ledger for years
        return RequestCapError("GBM answered HTTP 429, too many requests", utc_now() + timedelta(seconds=seconds))
    return ServiceError(f"the service failed (HTTP {status}): {detail}")


def post_auth(
    url: str,
    body: dict[str, Any],
    *,
    latitude: float,
    longitude: float,
    transport: httpx.BaseTransport | None = None,
    known: tuple[str, ...] = (),
) -> dict[str, Any]:
    """A login, an answer or a renewal. Never retried: a second attempt after a refusal can lock the account."""
    if url not in _AUTH_REQUESTS:
        raise UnsafeRequestError("not a GBM sign-in request")
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False) as client:
            response: httpx.Response = client.post(url, json=body, headers=_device_headers(latitude, longitude))
    except httpx.HTTPError as error:
        raise ServiceError(f"could not reach GBM: {type(error).__name__}") from error
    problem: GbmError | None = _failure(response, known)
    if problem is not None:
        raise problem
    parsed: Any = _parse(response)
    if not isinstance(parsed, dict):
        raise ServiceError("the sign-in answer is not an object")
    return parsed


class GbmClient:
    """Sends the allowlisted read requests, within the ledger's budgets and the pacer's pauses."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        ledger: Ledger,
        budget: Budget,
        pacer: Pacer,
        transport: httpx.BaseTransport | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._credentials: Credentials = credentials
        self._ledger: Ledger = ledger
        self._budget: Budget = budget
        self._pacer: Pacer = pacer
        self._now: Callable[[], datetime] = now
        self._known: list[str] = []
        self._http = httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False)

    def __enter__(self) -> GbmClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def remember(self, value: str) -> None:
        """Masks a value (a contract id, an account id) in every message from now on."""
        self._known.append(value)

    def get(self, url: str) -> Any:
        return self._send("GET", url, None)

    def post(self, url: str, body: dict[str, Any]) -> Any:
        return self._send("POST", url, body)

    def _send(self, method: str, url: str, body: dict[str, Any] | None) -> Any:
        if not any(method == allowed and pattern.fullmatch(url) for allowed, pattern in _READ_REQUESTS):
            raise UnsafeRequestError(f"{method} request outside the allowlist")
        headers: dict[str, str] = _device_headers(self._credentials.latitude, self._credentials.longitude)
        headers["Authorization"] = f"Bearer {self._credentials.access_token.reveal()}"
        known: tuple[str, ...] = tuple(self._known)
        for attempt in range(1, _ATTEMPTS + 1):
            refusal: RequestCapError | None = self._ledger.refusal(self._now(), self._budget)
            if refusal is not None and refusal.waitable and refusal.retry_after is not None:
                self._pacer.sleep(max(0.0, (refusal.retry_after - self._now()).total_seconds()) + 1.0)
                refusal = self._ledger.refusal(self._now(), self._budget)
            if refusal is not None:
                raise refusal
            self._pacer.wait()
            self._ledger.record(self._now())
            try:
                response: httpx.Response = self._http.request(method, url, json=body, headers=headers)
            except httpx.HTTPError as error:
                if attempt == _ATTEMPTS:
                    raise ServiceError(f"could not reach GBM: {type(error).__name__}") from error
                logger.warning("A request to GBM failed (%s); trying once more.", type(error).__name__)
                continue
            problem: GbmError | None = _failure(response, known)
            if isinstance(problem, RequestCapError) and problem.retry_after is not None:
                self._ledger.block(problem.retry_after)
            if isinstance(problem, ServiceError) and attempt < _ATTEMPTS:
                logger.warning("GBM answered HTTP %d; trying once more.", response.status_code)
                continue
            if problem is not None:
                raise problem
            return _parse(response)
        raise ServiceError("the request did not complete")
