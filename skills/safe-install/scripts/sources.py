"""Ask the advisory databases and the package registries about exact package versions.

Advisories. cve.now is asked first, with the package list only: never the lockfile, its
path or anything else about the project. It does not cover Pub, and a package it cannot
confirm is listed as `unconfirmed`; those packages go to OSV. When cve.now fails outright
(unreachable, 5xx, 429 after the retries, or an answer this script cannot read) the whole
set goes to OSV. When OSV fails too, `scan` raises `SourceError`, and the caller must
treat the install as blocked. No advisory database covers the PowerShell Gallery, so its
packages are returned as unscanned.

Publish dates come from each registry and never change once set, so the caller keeps them
in a cache. Registry lookups run in parallel, eight at a time.
"""

import gzip
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime

from lockfiles import NPM, NUGET, PSGALLERY, PUB, PUBLIC_NUGET_FEED, PYPI, Package, feed_url

USER_AGENT = "package-guard-script"
TIMEOUT_SECONDS = 25
RETRIES = 2
MAX_RETRY_WAIT_SECONDS = 60
REGISTRY_WORKERS = 8

CVENOW_CHECK_URL = "https://cve.now/api/v1/check"
CVENOW_BATCH = 10_000
CVENOW_ECOSYSTEMS = {NPM: "npm", PYPI: "pypi", NUGET: "nuget"}
CVENOW_CONFIRMED = {"has_advisories", "no_known_advisories"}

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns/{id}"
OSV_BATCH = 1_000
OSV_ECOSYSTEMS = {NPM: "npm", PYPI: "PyPI", PUB: "Pub", NUGET: "NuGet"}

SEVERITIES = ("unknown", "low", "medium", "high", "critical")
SEVERITY_ALIASES = {"moderate": "medium", "unrated": "unknown"}

PSGALLERY_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
PSGALLERY_PUBLISHED = re.compile(r"<d:Published[^>]*>([^<]+)</d:Published>")

type Opener = Callable[..., object]
type Sleep = Callable[[float], None]


class SourceError(RuntimeError):
    pass


class AuthRequiredError(SourceError):
    """The host answered 401 or 403. No credential is ever sent, so the answer is a property of the feed."""


class NotFoundError(SourceError):
    pass


@dataclass(frozen=True)
class Finding:
    package: Package
    id: str
    kind: str
    severity: str
    title: str = ""
    source: str = ""

    def to_json(self) -> dict:
        return {
            "package": self.package.key,
            "id": self.id,
            "kind": self.kind,
            "severity": self.severity,
            "title": self.title,
            "source": self.source,
        }


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    unscanned: list[Package] = field(default_factory=list)
    recent: dict[str, bool] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def normalize_severity(value: object) -> str:
    text = str(value or "").strip().lower()
    text = SEVERITY_ALIASES.get(text, text)
    return text if text in SEVERITIES else "unknown"


def retry_after_seconds(error: urllib.error.HTTPError, attempt: int) -> float:
    header = error.headers.get("Retry-After") if error.headers else None
    wait = float(header) if header and header.isdigit() else 5.0 * (attempt + 1)
    return min(wait, MAX_RETRY_WAIT_SECONDS)


def http_text(
    url: str,
    body: object = None,
    *,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    accept: str = "application/json",
) -> str:
    """Send a GET, or a POST when there is a body, and return the answer as text.

    A 429 or a 5xx is retried up to `RETRIES` times, waiting as long as Retry-After asks.
    A 404 raises `NotFoundError`; every other failure raises `SourceError`.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    host = urllib.parse.urlsplit(url).netloc
    for attempt in range(RETRIES + 1):
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with opener(request, timeout=TIMEOUT_SECONDS) as response:  # ty: ignore[invalid-context-manager]
                raw = response.read()
                if raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise NotFoundError(f"{host} has no such package (HTTP 404)") from None
            if error.code in (401, 403):
                raise AuthRequiredError(f"{host} requires authentication (HTTP {error.code})") from None
            if (error.code == 429 or error.code >= 500) and attempt < RETRIES:
                sleep(retry_after_seconds(error, attempt))
                continue
            raise SourceError(f"{host} answered HTTP {error.code}") from None
        except urllib.error.URLError, TimeoutError, OSError:
            if attempt < RETRIES:
                sleep(2.0 * (attempt + 1))
                continue
            raise SourceError(f"{host} could not be reached") from None
    raise SourceError(f"{host} could not be reached")


def http_json(url: str, body: object = None, **kwargs) -> object:
    text = http_text(url, body, **kwargs)
    try:
        return json.loads(text)
    except ValueError:
        raise SourceError(f"{urllib.parse.urlsplit(url).netloc} answered something that is not JSON") from None


def chunks[T](items: list[T], size: int) -> Iterable[list[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# ---- cve.now ----


def identity(row: dict) -> tuple[str, str, str]:
    return str(row.get("ecosystem", "")).lower(), str(row.get("name", "")).lower(), str(row.get("version", ""))


def cvenow_identity(package: Package) -> tuple[str, str, str]:
    return CVENOW_ECOSYSTEMS[package.ecosystem], package.name.lower(), package.version


def scan_cvenow(packages: list[Package], *, opener: Opener, sleep: Sleep) -> tuple[list[Finding], set[str], dict]:
    """Return the findings, the keys of the packages cve.now confirmed, and its recentRelease flags.

    When the answer lists a row per package, only rows whose advisoryState is confirmed count;
    without rows, every package sent counts except those listed as unsupported.
    """
    by_identity = {cvenow_identity(p): p for p in packages}
    findings: list[Finding] = []
    confirmed: set[str] = set()
    recent: dict[str, bool] = {}
    for batch in chunks(packages, CVENOW_BATCH):
        body = {
            "packages": [
                {"ecosystem": CVENOW_ECOSYSTEMS[p.ecosystem], "name": p.name, "version": p.version} for p in batch
            ]
        }
        answer = http_json(CVENOW_CHECK_URL, body, opener=opener, sleep=sleep)
        if not isinstance(answer, dict) or not isinstance(answer.get("affected"), list):
            raise SourceError("cve.now answered in a shape this script does not know")
        rows = answer.get("packages")
        if isinstance(rows, list):
            for row in rows:
                package = by_identity.get(identity(row))
                if package is None:
                    continue
                if row.get("advisoryState") in CVENOW_CONFIRMED:
                    confirmed.add(package.key)
                if "recentRelease" in row:
                    recent[package.key] = bool(row["recentRelease"])
        else:
            unsupported = {identity(row) for row in answer.get("unsupported", [])}
            confirmed |= {p.key for p in batch if cvenow_identity(p) not in unsupported}
        for item in answer["affected"]:
            package = by_identity.get(identity(item.get("package", {})))
            if package is None:
                continue
            advisories = [str(a) for a in item.get("advisories", [])]
            malicious = bool(item.get("malicious")) or any(a.upper().startswith("MAL-") for a in advisories)
            findings.append(
                Finding(
                    package,
                    str(item.get("id", "")),
                    "malware" if malicious else "vulnerability",
                    "critical" if malicious else normalize_severity(item.get("rating")),
                    str(item.get("title", "")),
                    "cve.now",
                )
            )
    return findings, confirmed, recent


# ---- OSV ----


def osv_severity(vuln_id: str, modified: str, *, opener: Opener, sleep: Sleep, cache: dict) -> tuple[str, str]:
    cache_key = f"{vuln_id}@{modified}"
    if cache_key in cache:
        cached = cache[cache_key]
        return cached["severity"], cached["title"]
    record = http_json(OSV_VULN_URL.format(id=urllib.parse.quote(vuln_id)), opener=opener, sleep=sleep)
    if not isinstance(record, dict):
        raise SourceError("osv.dev answered in a shape this script does not know")
    severity = normalize_severity(record.get("database_specific", {}).get("severity"))
    title = str(record.get("summary", ""))
    cache[cache_key] = {"severity": severity, "title": title}
    return severity, title


def scan_osv(packages: list[Package], *, opener: Opener, sleep: Sleep, vuln_cache: dict) -> list[Finding]:
    hits: list[tuple[Package, str, str]] = []
    for batch in chunks(packages, OSV_BATCH):
        pending = {index: None for index in range(len(batch))}
        while pending:
            queries = []
            for index, token in pending.items():
                package = batch[index]
                query: dict = {
                    "package": {"ecosystem": OSV_ECOSYSTEMS[package.ecosystem], "name": package.name},
                    "version": package.version,
                }
                if token:
                    query["page_token"] = token
                queries.append(query)
            answer = http_json(OSV_BATCH_URL, {"queries": queries}, opener=opener, sleep=sleep)
            results = answer.get("results") if isinstance(answer, dict) else None
            if not isinstance(results, list) or len(results) != len(queries):
                raise SourceError("osv.dev answered in a shape this script does not know")
            next_pending = {}
            for index, result in zip(pending, results, strict=True):
                for vuln in result.get("vulns", []):
                    hits.append((batch[index], str(vuln["id"]), str(vuln.get("modified", ""))))
                if result.get("next_page_token"):
                    next_pending[index] = result["next_page_token"]
            pending = next_pending
    findings = []
    for package, vuln_id, modified in hits:
        if vuln_id.upper().startswith("MAL-"):
            findings.append(Finding(package, vuln_id, "malware", "critical", "Malicious package", "osv.dev"))
            continue
        severity, title = osv_severity(vuln_id, modified, opener=opener, sleep=sleep, cache=vuln_cache)
        findings.append(Finding(package, vuln_id, "vulnerability", severity, title, "osv.dev"))
    return findings


# ---- both ----


def scan(
    packages: list[Package], *, opener: Opener = urllib.request.urlopen, sleep: Sleep = time.sleep, vuln_cache: dict
) -> ScanResult:
    result = ScanResult()
    result.unscanned = [p for p in packages if p.ecosystem not in OSV_ECOSYSTEMS]
    for_cvenow = [p for p in packages if p.ecosystem in CVENOW_ECOSYSTEMS]
    for_osv = [p for p in packages if p.ecosystem in OSV_ECOSYSTEMS and p.ecosystem not in CVENOW_ECOSYSTEMS]
    if for_cvenow:
        try:
            findings, confirmed, result.recent = scan_cvenow(for_cvenow, opener=opener, sleep=sleep)
            result.findings += findings
            result.sources.append("cve.now")
            for_osv += [p for p in for_cvenow if p.key not in confirmed]
        except SourceError as error:
            result.notes.append(f"cve.now failed ({error}); osv.dev checked every package instead")
            for_osv += for_cvenow
    if for_osv:
        try:
            result.findings += scan_osv(for_osv, opener=opener, sleep=sleep, vuln_cache=vuln_cache)
        except SourceError as error:
            raise SourceError(f"no advisory database could be read: osv.dev failed ({error})") from None
        result.sources.append("osv.dev")
    if result.unscanned:
        result.notes.append("no advisory database covers the PowerShell Gallery; only the release age was checked")
    return result


# ---- publish dates ----


def parse_moment(text: str) -> datetime | None:
    """Read an ISO 8601 time; a time with no offset is UTC. The 0001 and 1900 placeholders are None."""
    text = text.strip().replace("Z", "+00:00")
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment if moment.year > 1900 else None


def published_npm(package: Package, **kwargs) -> datetime | None:
    document = http_json(f"https://registry.npmjs.org/{urllib.parse.quote(package.name, safe='@')}", **kwargs)
    value = document.get("time", {}).get(package.version) if isinstance(document, dict) else None
    return parse_moment(value) if value else None


def published_pypi(package: Package, **kwargs) -> datetime | None:
    name, version = urllib.parse.quote(package.name), urllib.parse.quote(package.version)
    document = http_json(f"https://pypi.org/pypi/{name}/{version}/json", **kwargs)
    files = document.get("urls", []) if isinstance(document, dict) else []
    moments = [parse_moment(f["upload_time_iso_8601"]) for f in files if f.get("upload_time_iso_8601")]
    moments = [m for m in moments if m]
    return min(moments) if moments else None


def published_pub(package: Package, **kwargs) -> datetime | None:
    document = http_json(f"https://pub.dev/api/packages/{urllib.parse.quote(package.name)}", **kwargs)
    for entry in document.get("versions", []) if isinstance(document, dict) else []:
        if entry.get("version") == package.version and entry.get("published"):
            return parse_moment(entry["published"])
    return None


REGISTRATION_RESOURCES = ("RegistrationsBaseUrl/3.6.0", "RegistrationsBaseUrl/3.4.0", "RegistrationsBaseUrl")


def registration_index_url(feed: str, package: Package, **kwargs) -> str:
    """The registration index of one package on a v3 feed. The public feed's address is known without asking.

    A registration service is followed only at an address `feed_url` accepts: the feed's own answer, which a
    repository's nuget.config controls, never sends the gate to a plain-http host.
    """
    name = urllib.parse.quote(package.name.lower())
    if feed == PUBLIC_NUGET_FEED:
        return f"https://api.nuget.org/v3/registration5-gz-semver2/{name}/index.json"
    service = http_json(feed, **kwargs)
    resources = service.get("resources", []) if isinstance(service, dict) else []
    for wanted in REGISTRATION_RESOURCES:
        for resource in resources:
            address = resource.get("@id")
            if resource.get("@type") == wanted and address and feed_url(address):
                return f"{address.rstrip('/')}/{name}/index.json"
    raise SourceError(f"{urllib.parse.urlsplit(feed).netloc} lists no registration service")


def fetch_index(url: str, index_cache: dict | None, **kwargs) -> object:
    """Read a registration index, once per run when a cache is given."""
    if index_cache is not None and url in index_cache:
        return index_cache[url]
    index = http_json(url, **kwargs)
    if index_cache is not None:
        index_cache[url] = index
    return index


def published_on_feed(feed: str, package: Package, index_cache: dict | None = None, **kwargs) -> datetime | None:
    index = fetch_index(registration_index_url(feed, package, **kwargs), index_cache, **kwargs)
    wanted = package.version.lower()
    for page in index.get("items", []) if isinstance(index, dict) else []:
        entries = page.get("items")
        if entries is None:
            loaded = http_json(page["@id"], **kwargs)
            entries = loaded.get("items", []) if isinstance(loaded, dict) else []
        for entry in entries:
            catalog = entry.get("catalogEntry", {})
            if str(catalog.get("version", "")).lower() == wanted and catalog.get("published"):
                return parse_moment(catalog["published"])
    return None


@dataclass(frozen=True)
class FeedOutcome:
    """What one feed said about a package: not found, needs authentication, failed, or lists no date."""

    kind: str
    message: str


NOT_FOUND, NEEDS_AUTH, FAILED, NO_DATE = "not_found", "needs_auth", "failed", "no_date"


def published_nuget(
    package: Package,
    *,
    feeds: Sequence[str] = (PUBLIC_NUGET_FEED,),
    served_by: dict[str, str] | None = None,
    index_cache: dict | None = None,
    **kwargs,
) -> datetime | None:
    """Ask each feed in order and return the publish time from the first one that has the version.

    A feed that fails does not stop the next one. When none serves it, the failures are raised together, with
    authentication problems first because they are the ones the user can act on. A package every feed answered 404
    for is reported once, naming the feeds asked.
    """
    outcomes: list[FeedOutcome] = []
    for feed in feeds:
        host = urllib.parse.urlsplit(feed).netloc
        try:
            moment = published_on_feed(feed, package, index_cache, **kwargs)
        except NotFoundError as error:
            outcomes.append(FeedOutcome(NOT_FOUND, str(error)))
            continue
        except AuthRequiredError as error:
            outcomes.append(FeedOutcome(NEEDS_AUTH, str(error)))
            continue
        except SourceError as error:
            outcomes.append(FeedOutcome(FAILED, str(error)))
            continue
        if moment is not None:
            if served_by is not None:
                served_by[package.key] = host
            return moment
        outcomes.append(FeedOutcome(NO_DATE, f"{host} lists no publish time for this version"))
    kinds = {outcome.kind for outcome in outcomes}
    if kinds == {NOT_FOUND}:
        asked = ", ".join(urllib.parse.urlsplit(feed).netloc for feed in feeds)
        raise NotFoundError(f"no such package on any feed (asked: {asked})")
    if not outcomes or kinds == {NO_DATE}:
        return None
    order = {NEEDS_AUTH: 0, FAILED: 1, NOT_FOUND: 2, NO_DATE: 3}
    raise SourceError("; ".join(outcome.message for outcome in sorted(outcomes, key=lambda o: order[o.kind])))


def public_nuget_names(
    packages: list[Package], *, opener: Opener, sleep: Sleep, index_cache: dict | None = None
) -> set[str]:
    """Return the keys of the NuGet packages whose name the public registry knows.

    A name the registry answers 404 for is private. Any other failure counts as known, so the advisory scan still runs.
    The indexes read are kept in `index_cache`, so the age lookup that follows does not ask again.
    """

    def knows(package: Package) -> bool:
        try:
            fetch_index(registration_index_url(PUBLIC_NUGET_FEED, package), index_cache, opener=opener, sleep=sleep)
        except NotFoundError:
            return False
        except SourceError:
            return True
        return True

    with ThreadPoolExecutor(max_workers=REGISTRY_WORKERS) as pool:
        return {package.key for package, known in zip(packages, pool.map(knows, packages), strict=True) if known}


def published_psgallery(package: Package, **kwargs) -> datetime | None:
    if not PSGALLERY_NAME.match(package.name) or not PSGALLERY_NAME.match(package.version):
        raise SourceError(f"{package.name} {package.version} is not a valid PowerShell Gallery name and version")
    url = f"https://www.powershellgallery.com/api/v2/Packages(Id='{package.name}',Version='{package.version}')"
    match = PSGALLERY_PUBLISHED.search(http_text(url, accept="application/atom+xml", **kwargs))
    return parse_moment(match[1]) if match else None


PUBLISHED_LOOKUPS = {
    NPM: published_npm,
    PYPI: published_pypi,
    PUB: published_pub,
    NUGET: published_nuget,
    PSGALLERY: published_psgallery,
}


def published_dates(
    packages: list[Package],
    *,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    cache: dict,
    feeds: Sequence[str] = (PUBLIC_NUGET_FEED,),
    served_by: dict[str, str] | None = None,
    index_cache: dict | None = None,
) -> tuple[dict[str, datetime | None], dict[str, str]]:
    """Return each package's publish time (None when the registry has none) and the lookups that failed.

    `cache` maps a package key to an ISO time and is updated in place; failures are not cached.
    """
    dates: dict[str, datetime | None] = {}
    errors: dict[str, str] = {}
    missing = []
    for package in packages:
        cached = cache.get(package.key)
        if cached:
            dates[package.key] = parse_moment(cached)
        else:
            missing.append(package)

    def lookup(package: Package) -> tuple[Package, datetime | None, str | None]:
        try:
            if package.ecosystem == NUGET:
                moment = published_nuget(
                    package, opener=opener, sleep=sleep, feeds=feeds, served_by=served_by, index_cache=index_cache
                )
            else:
                moment = PUBLISHED_LOOKUPS[package.ecosystem](package, opener=opener, sleep=sleep)
            return package, moment, None
        except SourceError as error:
            return package, None, str(error)

    with ThreadPoolExecutor(max_workers=REGISTRY_WORKERS) as pool:
        for package, moment, error in pool.map(lookup, missing):
            dates[package.key] = moment
            if error:
                errors[package.key] = error
            elif moment:
                cache[package.key] = moment.isoformat()
    return dates, errors
