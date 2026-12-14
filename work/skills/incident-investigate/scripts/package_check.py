"""List the organization's private NuGet packages a service references that have a newer version on the feed.

Run as: python -I package_check.py --code CODE --path DIR --org ORG --env ENV [--code-ref REF] [--deployed-at ISO-DATE]

CODE is a local directory or an OWNER/REPO read through `gh api` (nothing is cloned). DIR is the source directory of
the service, relative to CODE. Every *.csproj under it is read, with Directory.Packages.props when versions are
central. Only packages the organization's feed holds are checked; the feed is read with
`gh api orgs/ORG/packages/nuget/NAME/versions`, which needs a token with the read:packages scope.

The verdict depends on the environment:
  development   any newer stable version is `bump`
  qa|production --deployed-at is when the build reached the environment (branch_context.py prints it). A newer version
                released after that is `after-build`: a hotfix or later release the branch may have missed. One released
                before it is `before-build`: it existed, and the branch did not take it
A package with a floating version (`10.*`) is `floating` and never compared. Prints nothing for a package that is current.

Exit 0 when it printed; 2 when the environment does not allow a GitHub read (the message says how to fix it).
"""
import argparse
import concurrent.futures
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghcli  # noqa: E402

VERSION = re.compile(r"^(\d+(?:\.\d+)*)(?:-(.+))?$")
PAGE = 100
WORKERS = 8


def version_key(text: str) -> tuple | None:
    match = VERSION.match(text.split("+")[0])
    if not match:
        return None
    numbers = tuple(int(part) for part in match.group(1).split("."))
    numbers += (0,) * (4 - len(numbers))
    return numbers, 1 if match.group(2) is None else 0, match.group(2) or ""


def read_files(source: str, ref: str, directory: str) -> dict[str, str]:
    """Return every *.csproj under the directory, and every Directory.Packages.props from the directory up."""
    wanted: dict[str, str] = {}
    if os.path.isdir(source):
        root = os.path.abspath(source)
        start = os.path.join(root, *directory.split("/"))
        for folder, _, names in os.walk(start):
            for name in names:
                if name.endswith(".csproj"):
                    wanted[os.path.relpath(os.path.join(folder, name), root).replace("\\", "/")] = ""
        parts = directory.split("/")
        for depth in range(len(parts), -1, -1):
            candidate = "/".join(parts[:depth] + ["Directory.Packages.props"])
            if os.path.isfile(os.path.join(root, *candidate.split("/"))):
                wanted[candidate] = ""
        for path in wanted:
            with open(os.path.join(root, *path.split("/")), encoding="utf-8-sig") as handle:
                wanted[path] = handle.read()
        return wanted
    tree = ghcli.json_api(f"repos/{source}/git/trees/{ref}?recursive=1")
    prefix = directory.rstrip("/") + "/"
    for item in tree["tree"]:
        path = item["path"]
        under = path.startswith(prefix) and path.endswith(".csproj")
        central = path.endswith("Directory.Packages.props") and (prefix.startswith(path[: -len("Directory.Packages.props")]))
        if item["type"] == "blob" and (under or central):
            wanted[path] = ghcli.read_file(source, path, ref)
    return wanted


def references(files: dict[str, str]) -> dict[str, str]:
    """Map package name to version. A version in the csproj wins over the central one."""
    central: dict[str, str] = {}
    for path, text in files.items():
        if path.endswith("Directory.Packages.props"):
            for element in ET.fromstring(text).iter("PackageVersion"):
                if element.get("Include") and element.get("Version"):
                    central[element.get("Include")] = element.get("Version")
    found: dict[str, str] = {}
    for path, text in files.items():
        if not path.endswith(".csproj"):
            continue
        for element in ET.fromstring(text).iter("PackageReference"):
            name = element.get("Include")
            if name:
                found[name] = element.get("Version") or central.get(name, "")
    return found


def feed_names(org: str) -> set[str]:
    names: set[str] = set()
    page = 1
    batch = ghcli.json_api(f"orgs/{org}/packages?package_type=nuget&per_page={PAGE}&page={page}")
    names.update(item["name"] for item in batch)
    while len(batch) == PAGE:
        page += 1
        batch = ghcli.json_api(f"orgs/{org}/packages?package_type=nuget&per_page={PAGE}&page={page}")
        names.update(item["name"] for item in batch)
    return names


def feed_versions(org: str, name: str) -> list[tuple[str, str]]:
    batch = ghcli.json_api(f"orgs/{org}/packages/nuget/{name}/versions?per_page={PAGE}")
    return [(item["name"], item["created_at"]) for item in batch]


def verdict(env: str, deployed_at: str | None, released: str) -> str:
    if env == "development":
        return "bump"
    if deployed_at is None:
        return "newer (give --deployed-at to tell whether it came after the build)"
    return "after-build" if released > deployed_at else "before-build"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--code", required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("--org", required=True)
    parser.add_argument("--env", required=True, choices=("development", "qa", "production"))
    parser.add_argument("--code-ref", default="development")
    parser.add_argument("--deployed-at")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    try:
        files = read_files(args.code, args.code_ref, args.path.strip("/"))
        if not any(path.endswith(".csproj") for path in files):
            print(f"error: no .csproj under {args.path} in {args.code}@{args.code_ref}", file=sys.stderr)
            return 1
        referenced = references(files)
        on_feed = feed_names(args.org)
        checked = {name: version for name, version in referenced.items() if name in on_feed}
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            feeds = dict(zip(checked, pool.map(lambda name: feed_versions(args.org, name), checked)))
    except ghcli.Unavailable as error:
        print(f"unavailable: {error}")
        return 2
    except (ghcli.NotFound, RuntimeError, ET.ParseError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    if os.path.isdir(args.code):
        print(f"note: {args.code} is a local checkout read as it lies; {args.code_ref} was NOT read, so these versions are those of the branch checked out")
    current_count = 0
    for name, version in sorted(checked.items()):
        have = version_key(version)
        if have is None:
            print(f"floating\t{name}\t{version or '(no version)'}")
            continue
        newer = [(key, text, released) for text, released in feeds[name] if (key := version_key(text)) and key > have and (key[1] == 1 or have[1] == 0)]
        if not newer:
            current_count += 1
            continue
        _, text, released = max(newer)
        print(f"{verdict(args.env, args.deployed_at, released)}\t{name}\t{version}\t{text}\t{released}")
    print(f"summary: {len(referenced)} packages referenced, {len(checked)} on the {args.org} feed, {current_count} current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
