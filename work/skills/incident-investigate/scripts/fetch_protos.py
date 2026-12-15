"""Fetch .proto files, and every .proto they import, into one include directory.

Run as: python -I fetch_protos.py --out DIR [--root PATH] SOURCE...

SOURCE is a GitHub blob URL (one file), a GitHub tree URL (every .proto under it) or a local file or directory.
GitHub is read through `gh api`, so nothing is cloned and no long checkout path is created. Run `gh auth login` first.

Each file is saved under DIR at the path its importers use, so DIR works as a protoc include directory and as the
protos/ directory beside a rendered repro script. The root is where those import paths start. By default it is found
from the first import that resolves; a directory SOURCE uses itself. Give --root (a repository path for a URL, a
directory for a local file) when that guesses wrong. google/protobuf/ imports are left out: grpc_tools ships them.

A file already in DIR is overwritten. An import that cannot be found is reported and the
run exits 1 after writing everything else.
"""
import argparse
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import urllib.parse
from collections.abc import Iterator
from typing import NoReturn

IMPORT = re.compile(r'^\s*import\s+(?:public\s+|weak\s+)?"([^"]+)"\s*;', re.MULTILINE)
WELL_KNOWN = "google/protobuf/"
NAME = re.compile(r"^[A-Za-z0-9._-]+$")
TIMEOUT_SECONDS = 60


def fail(message: str) -> NoReturn:
    sys.exit(f"error: {message}")


def join(base: str, name: str) -> str:
    return base.rstrip("/") + "/" + name if base else name


def parents(directory: str) -> Iterator[str]:
    while True:
        yield directory
        parent = posixpath.dirname(directory)
        if parent == directory:
            return
        directory = parent


def safe_relative(name: str) -> bool:
    return not name.startswith("/") and ":" not in name and "\\" not in name and ".." not in name.split("/")


def gh_call(gh: str, endpoint: str, *extra: str) -> bytes | None:
    try:
        result = subprocess.run([gh, "api", endpoint, *extra], capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        fail(f"`gh api {endpoint}` did not answer within {TIMEOUT_SECONDS} seconds.")
    return result.stdout if result.returncode == 0 else None


class GitHub:
    def __init__(self, gh: str, owner: str, repo: str, ref: str, blobs: set[str]) -> None:
        self.gh, self.owner, self.repo, self.ref, self.blobs = gh, owner, repo, ref, blobs

    def exists(self, path: str) -> bool:
        return path in self.blobs

    def read(self, path: str) -> bytes:
        endpoint = f"repos/{self.owner}/{self.repo}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(self.ref, safe='')}"
        data = gh_call(self.gh, endpoint, "-H", "Accept: application/vnd.github.raw")
        if data is None:
            fail(f"could not read {path} from {self.owner}/{self.repo}@{self.ref}")
        return data


class Local:
    def exists(self, path: str) -> bool:
        return os.path.isabs(path) and os.path.isfile(path)

    def read(self, path: str) -> bytes:
        with open(path, "rb") as handle:
            data = handle.read()
        return data


Source = GitHub | Local


def open_github(gh: str, url: str) -> tuple["Source", list[str], str | None]:
    parts = urllib.parse.urlparse(url)
    segments = [urllib.parse.unquote(part) for part in parts.path.strip("/").split("/")]
    if parts.scheme != "https" or parts.netloc != "github.com" or len(segments) < 5 or segments[2] not in ("blob", "tree"):
        fail(f"not a GitHub blob or tree URL: {url}")
    owner, repo, kind, rest = segments[0], segments[1], segments[2], segments[3:]
    if not NAME.match(owner) or not NAME.match(repo):
        fail(f"unexpected owner or repository in {url}")
    # A branch name may hold slashes, so try each split of ref/path until the ref exists and holds the path.
    for cut in range(1, len(rest) + 1):
        ref, path = "/".join(rest[:cut]), "/".join(rest[cut:])
        raw = gh_call(gh, f"repos/{owner}/{repo}/git/trees/{urllib.parse.quote(ref, safe='')}?recursive=1")
        if raw is None:
            continue
        tree = json.loads(raw)
        blobs = {item["path"] for item in tree["tree"] if item["type"] == "blob"}
        if tree.get("truncated"):
            print(f"warning: the file list of {owner}/{repo}@{ref} was truncated; an import may be reported as missing", file=sys.stderr)
        source = GitHub(gh, owner, repo, ref, blobs)
        if kind == "blob" and path in blobs:
            return source, [path], None
        prefix = path + "/" if path else ""
        found = sorted(blob for blob in blobs if blob.startswith(prefix) and blob.endswith(".proto"))
        if kind == "tree" and found:
            return source, found, path
    raise SystemExit(f"error: nothing found at {url}. Check the URL and `gh auth status`.")


def open_local(path: str) -> tuple["Source", list[str], str | None]:
    path = os.path.abspath(path).replace("\\", "/")
    if os.path.isfile(path):
        return Local(), [path], None
    if os.path.isdir(path):
        found = sorted(
            os.path.join(folder, name).replace("\\", "/")
            for folder, _, names in os.walk(path)
            for name in names
            if name.endswith(".proto")
        )
        if not found:
            fail(f"no .proto file under {path}")
        return Local(), found, path
    raise SystemExit(f"error: not found: {path}")


def resolve(source: "Source", importer: str, name: str, root: str | None) -> tuple[str | None, str | None]:
    bases = [root] if root is not None else parents(posixpath.dirname(importer))
    for base in bases:
        candidate = join(base, name)
        if source.exists(candidate):
            return candidate, base
    return None, None


def collect(source: "Source", entries: list[str], root: str | None) -> tuple[dict[str, bytes], str, list[tuple[str, str]]]:
    files, unresolved, queue = {}, [], list(entries)
    while queue:
        path = queue.pop()
        if path in files:
            continue
        data = source.read(path)
        files[path] = data
        for name in IMPORT.findall(data.decode("utf-8", "replace")):
            if name.startswith(WELL_KNOWN):
                continue
            found, base = resolve(source, path, name, root) if safe_relative(name) else (None, None)
            if found is None:
                unresolved.append((path, name))
                continue
            if root is None:
                root = base
            queue.append(found)
    return files, (posixpath.dirname(entries[0]) if root is None else root), unresolved


def relative(path: str, root: str) -> str:
    if root and not path.startswith(root.rstrip("/") + "/"):
        fail(f"{path} is not under the root {root}. Pass --root.")
    return path[len(root.rstrip("/")) + 1:] if root else path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sources", nargs="+", metavar="SOURCE")
    parser.add_argument("--out", required=True)
    parser.add_argument("--root", help="where import paths start: a repository path for a URL, a directory for a local file")
    args = parser.parse_args()

    gh = shutil.which("gh")
    out_dir = os.path.abspath(args.out)
    written = 0
    unresolved: list[tuple[str, str]] = []
    for text in args.sources:
        if text.startswith("https://"):
            if not gh:
                fail("the GitHub CLI is not installed. Install it and run `gh auth login`, then run this again.")
            source, entries, default_root = open_github(gh, text)
            root = args.root.strip("/") if args.root is not None else default_root
        else:
            source, entries, default_root = open_local(text)
            root = os.path.abspath(args.root).replace("\\", "/") if args.root else default_root
        files, root, missing = collect(source, entries, root)
        unresolved += missing
        for path, data in files.items():
            rel = relative(path, root)
            target = os.path.abspath(os.path.join(out_dir, *rel.split("/")))
            if os.path.commonpath([out_dir, target]) != out_dir:
                fail(f"{rel} would be written outside {out_dir}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(data)
            written += 1
            print(f"wrote {rel}")
    print(f"{written} file(s) in {args.out}")
    for importer, name in unresolved:
        print(f'unresolved import "{name}" in {importer}', file=sys.stderr)
    if unresolved:
        sys.exit(1)


if __name__ == "__main__":
    main()
