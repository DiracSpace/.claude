"""Compare a service's appsettings with the Helm values that configure it in one environment.

Run as: python -I config_diff.py --code CODE --appsettings PATH... --devops DEVOPS --env ENV --service NAME
                                  [--code-ref REF] [--devops-ref REF] [--region usc] [--max-rows 40]

CODE and DEVOPS are each a local directory or an OWNER/REPO read through `gh api` (nothing is cloned). A local
directory is read as it lies, so its refs are ignored. --appsettings is repeated for appsettings.json and then any
appsettings.{Environment}.json, later files winning. The Helm values are environments/ENV/_base/NAME/values.yaml and,
when present, environments/ENV/region/REGION/NAME/values.yaml.

Helm `env:` entries are `Section__Key` names, the same keys .NET reads from appsettings. The output is only what
differs, in four kinds:
  list      a setting holding a list (`Topics__0`, `Topics__1`...). Shown as appsettings, helm and the merged list: .NET
            merges arrays by index, so a shorter helm list leaves the tail of the appsettings list in place
  unset     appsettings holds an empty, localhost or placeholder value and Helm never sets it
  helm-only Helm sets a key the appsettings do not have: a new key, or one the code no longer reads
  override  Helm changes a value the appsettings define (counted; listed with --show-overrides)
Secret values are never printed. The appsettings are a stand-in for the keys the code reads: a key the code reads
only from an environment variable shows as helm-only.

Exit 0 when it printed; 2 when the environment does not allow a GitHub read (the message says how to fix it).
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghcli  # noqa: E402

SECRET = re.compile(r"password|secret|token|api_?key|connectionstring|credential|private_?key|access_?key|signing|salt|pem|sas|key$", re.IGNORECASE)
PLACEHOLDER = re.compile(r"^$|localhost|127\.0\.0\.1|change.?me|todo|<.*>|your[-_ ]", re.IGNORECASE)
ENTRY = re.compile(r"^(\s*)-\s+name:\s*['\"]?([^'\"#\s]+)['\"]?\s*(?:#.*)?$")
ENV_KEY = re.compile(r"^\s*env:\s*(?:#.*)?$")
VALUE = re.compile(r"^\s+value:\s*(.*?)\s*$")
INDEX = re.compile(r"^(.*)__(\d+)$")
HIDDEN = "<hidden>"
FROM_SECRET = "<from secret>"


def source_label(source: str, ref: str) -> str:
    """Name where the files came from. A local directory is read as checked out, so the ref says nothing about it."""
    if os.path.isdir(source):
        return f"{source} (local checkout as it lies; {ref} was NOT read)"
    return f"{source}@{ref}"


def read_text(source: str, ref: str, path: str) -> str | None:
    if os.path.isdir(source):
        full = os.path.join(source, *path.split("/"))
        if not os.path.isfile(full):
            return None
        with open(full, encoding="utf-8-sig") as handle:
            return handle.read()
    try:
        text = ghcli.read_file(source, path, ref)
    except ghcli.NotFound:
        text = None
    return text


def flatten(node: object, prefix: str, out: dict[str, str]) -> None:
    if isinstance(node, dict):
        for key, child in node.items():
            flatten(child, f"{prefix}__{key}" if prefix else key, out)
    elif isinstance(node, list):
        for index, child in enumerate(node):
            flatten(child, f"{prefix}__{index}", out)
    else:
        out[prefix] = "" if node is None else str(node).lower() if isinstance(node, bool) else str(node)


def strip_comments(text: str) -> str:
    """Drop // and /* */ comments, and trailing commas, which .NET allows in appsettings, without touching a string."""
    out, index, size, in_string = [], 0, len(text), False
    while index < size:
        char = text[index]
        pair = text[index:index + 2]
        if in_string:
            out.append(char)
            if char == "\\" and index + 1 < size:
                out.append(text[index + 1])
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            out.append(char)
        elif pair == "//":
            while index < size and text[index] != "\n":
                index += 1
            continue
        elif pair == "/*":
            end = text.find("*/", index + 2)
            index = size if end == -1 else end + 1
        else:
            out.append(char)
        index += 1
    return drop_trailing_commas("".join(out))


def drop_trailing_commas(text: str) -> str:
    out, in_string, index = [], False, 0
    for index, char in enumerate(text):
        if in_string:
            out.append(char)
            in_string = not (char == '"' and text[index - 1] != "\\")
        elif char == '"':
            in_string = True
            out.append(char)
        elif char == "," and text[index + 1:].lstrip()[:1] in ("}", "]"):
            continue
        else:
            out.append(char)
    return "".join(out)


def parse_appsettings(text: str) -> dict[str, str]:
    flat: dict[str, str] = {}
    flatten(json.loads(strip_comments(text)), "", flat)
    return flat


def unquote(raw: str) -> str:
    raw = re.sub(r"\s+#.*$", "", raw)
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    return raw


def parse_values(text: str) -> dict[str, str]:
    """Read the `- name:` / `value:` pairs of a Helm values file. An entry with no value is a secret reference."""
    env: dict[str, str] = {}
    lines = text.splitlines()
    env_indent: int | None = None
    for number, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent_now = len(line) - len(line.lstrip())
        if ENV_KEY.match(line):
            env_indent = indent_now
            continue
        if env_indent is not None and indent_now <= env_indent and not stripped.startswith("-"):
            env_indent = None
        match = ENTRY.match(line)
        if env_indent is None or not match:
            continue
        indent, name = len(match.group(1)), match.group(2)
        value = FROM_SECRET
        for follower in lines[number + 1:]:
            stripped = follower.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if len(follower) - len(follower.lstrip()) <= indent:
                break
            found = VALUE.match(follower)
            if found:
                value = unquote(found.group(1))
                break
        env[name] = value
    return env


def shown(key: str, value: str) -> str:
    return value if value in (HIDDEN, FROM_SECRET) else (HIDDEN if SECRET.search(key) and value else value)


def as_lists(flat: dict[str, str]) -> tuple[dict[str, dict[int, str]], dict[str, str]]:
    lists: dict[str, dict[int, str]] = {}
    names: dict[str, str] = {}
    for key, value in flat.items():
        match = INDEX.match(key)
        if match:
            lower = match.group(1).lower()
            lists.setdefault(lower, {})[int(match.group(2))] = value
            names.setdefault(lower, match.group(1))
    return lists, names


def ordered(items: dict[int, str]) -> list[str]:
    return [items[index] for index in sorted(items)]


def compare(app: dict[str, str], helm: dict[str, str]) -> tuple[list[str], list[str], list[str], list[str]]:
    app_lower = {key.lower(): (key, value) for key, value in app.items()}
    helm_lower = {key.lower(): (key, value) for key, value in helm.items()}
    (app_lists, _), (helm_lists, helm_names) = as_lists(app), as_lists(helm)

    lists = []
    for name in sorted(helm_lists):
        merged = {**app_lists.get(name, {}), **helm_lists[name]}
        base = ordered(app_lists.get(name, {}))
        lists.append(f"list\t{helm_names[name]}\tappsettings={base}\thelm={ordered(helm_lists[name])}\tmerged={ordered(merged)}")
    unset = [
        f"unset\t{original}\t{shown(original, value) or '(empty)'}"
        for lower, (original, value) in sorted(app_lower.items())
        if lower not in helm_lower and not INDEX.match(lower) and PLACEHOLDER.search(value)
    ]
    helm_only = [
        f"helm-only\t{original}\t{shown(original, value)}"
        for lower, (original, value) in sorted(helm_lower.items())
        if lower not in app_lower and not INDEX.match(lower)
    ]
    overrides = [
        f"override\t{original}\tappsettings={shown(original, app_lower[lower][1])}\thelm={shown(original, value)}"
        for lower, (original, value) in sorted(helm_lower.items())
        if lower in app_lower and not INDEX.match(lower) and app_lower[lower][1] != value
    ]
    return lists, unset, helm_only, overrides


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--code", required=True)
    parser.add_argument("--appsettings", action="append", required=True)
    parser.add_argument("--code-ref", default="development")
    parser.add_argument("--devops", required=True)
    parser.add_argument("--devops-ref", default="main")
    parser.add_argument("--env", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--region", default="usc")
    parser.add_argument("--max-rows", type=int, default=40)
    parser.add_argument("--show-overrides", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    try:
        app: dict[str, str] = {}
        for path in args.appsettings:
            text = read_text(args.code, args.code_ref, path)
            if text is None:
                print(f"error: {path} not found in {args.code}@{args.code_ref}", file=sys.stderr)
                return 1
            app.update(parse_appsettings(text))
        helm: dict[str, str] = {}
        sources = []
        for path in (
            f"environments/{args.env}/_base/{args.service}/values.yaml",
            f"environments/{args.env}/region/{args.region}/{args.service}/values.yaml",
        ):
            text = read_text(args.devops, args.devops_ref, path)
            if text is not None:
                sources.append(path)
                helm.update(parse_values(text))
        if not sources:
            print(f"error: no values file for {args.service} in {args.devops}@{args.devops_ref} under environments/{args.env}", file=sys.stderr)
            return 1
    except ghcli.Unavailable as error:
        print(f"unavailable: {error}")
        return 2
    except (ghcli.NotFound, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    lists, unset, helm_only, overrides = compare(app, helm)
    print(f"appsettings: {source_label(args.code, args.code_ref)} {', '.join(args.appsettings)} ({len(app)} keys)")
    print(f"helm: {source_label(args.devops, args.devops_ref)} {', '.join(sources)} ({len(helm)} env entries)")
    rows = lists + unset + helm_only + (overrides if args.show_overrides else [])
    for row in rows[: args.max_rows]:
        print(row)
    if len(rows) > args.max_rows:
        print(f"# {len(rows) - args.max_rows} more rows hidden by --max-rows", file=sys.stderr)
    print(f"summary: {len(lists)} list, {len(unset)} unset, {len(helm_only)} helm-only, {len(overrides)} override" + ("" if args.show_overrides else " (not listed)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
