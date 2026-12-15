"""Say which branch and which date the code and the config of one environment come from.

Run as: python -I branch_context.py --env development|qa|production [--code-repo OWNER/REPO] [--devops-repo OWNER/REPO --service NAME]

Prints one `key: value` line per fact:
  code_branch   development for Development, the newest rel/YYMM.N.P for QA and Production
  argo_tracks   the revision the environment's ApplicationSet gives the values repository (read from main)
  values_commit the newest commit that touched the service's values file on that revision: when the build reached the environment
  today         the current UTC date

Exit 0 when it printed; 2 when the environment does not allow the call (the message says how to fix it).
"""
import argparse
import datetime
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghcli  # noqa: E402

ENVIRONMENTS = ("development", "qa", "production")
REL = re.compile(r"^rel/(\d{4})\.(\d+)(?:\.(\d+))?$")
PAGE = 100
REVISION = re.compile(r"^\s*revision:\s*(\S+)", re.MULTILINE)


def newest_release(repo: str) -> str | None:
    found = []
    page = 1
    refs = ghcli.json_api(f"repos/{repo}/git/matching-refs/heads/rel/?per_page={PAGE}&page={page}")
    while True:
        for ref in refs:
            name = ref["ref"].removeprefix("refs/heads/")
            match = REL.match(name)
            if match:
                found.append((tuple(int(part or 0) for part in match.groups()), name))
        if len(refs) < PAGE:
            break
        page += 1
        refs = ghcli.json_api(f"repos/{repo}/git/matching-refs/heads/rel/?per_page={PAGE}&page={page}")
    return max(found)[1] if found else None


def code_branch(env: str, repo: str | None) -> str:
    if env == "development":
        return "development"
    if repo is None:
        return "(give --code-repo to find the newest rel/* branch)"
    return newest_release(repo) or "(no rel/* branch found)"


def argo_revision(devops_repo: str, env: str) -> str:
    text = ghcli.read_file(devops_repo, f"lifecycles/{env}/applicationset.yaml", "main")
    match = REVISION.search(text)
    return match.group(1) if match else "(no revision line found)"


def values_commit(devops_repo: str, env: str, service: str, revision: str) -> str:
    path = f"environments/{env}/_base/{service}/values.yaml"
    query = f"path={urllib.parse.quote(path, safe='/')}&sha={urllib.parse.quote(revision, safe='')}&per_page=1"
    commits = ghcli.json_api(f"repos/{devops_repo}/commits?{query}")
    if not commits:
        return f"(no commit touched {path} on {revision})"
    commit = commits[0]
    first_line = commit["commit"]["message"].splitlines()[0]
    return f'{commit["commit"]["committer"]["date"]} {commit["sha"][:9]} {first_line[:100]}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--code-repo")
    parser.add_argument("--devops-repo")
    parser.add_argument("--service")
    args = parser.parse_args()
    if bool(args.devops_repo) != bool(args.service):
        parser.error("--devops-repo and --service go together")
    try:
        print(f"environment: {args.env}")
        print(f"code_branch: {code_branch(args.env, args.code_repo)}")
        if args.devops_repo:
            revision = argo_revision(args.devops_repo, args.env)
            print(f"argo_tracks: {revision}  (what lifecycles/{args.env}/applicationset.yaml on main says; the live Argo app may track another branch)")
            print(f"values_commit: {values_commit(args.devops_repo, args.env, args.service, revision)}")
        print(f"today: {datetime.datetime.now(datetime.timezone.utc).date().isoformat()}")
    except ghcli.Unavailable as error:
        print(f"unavailable: {error}")
        return 2
    except (ghcli.NotFound, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
