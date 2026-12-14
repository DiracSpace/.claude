"""Create an Azure DevOps Bug (or User Story) and its child Task from a JSON spec.

Run as: python -I create_work_items.py <spec.json> [--apply] [--org URL] [--project NAME]

Without --apply this prints what it would send and exits; it needs no sign-in and sends nothing.
With --apply it signs in through `az account get-access-token` and writes to Azure DevOps over REST.

Spec:
  {
    "kind": "bug" | "user-story",
    "title": "...", "body": "<html>", "tags": "a; b", "area": "EW.Educate", "iteration": "EW.Educate\\\\2026\\\\Sprint 141",
    "task": {"title": "...", "body": "<html>", "estimate": 5},
    "attachments": ["path", ...]
  }
`tags`, `area`, `iteration`, `estimate` and `attachments` are optional. The task body may use {parentType} and
{parentId}; the script fills them once the parent exists. A <!-- guidance --> comment left in a body stops the run.
Other braces, such as a log message template quoted in a body, are sent as written.

A partial failure is not rolled back. The script prints every id it created so the developer can delete them.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, NoReturn

ORG = "https://dev.azure.com/edwire"
PROJECT = "EW.Educate"
AZDO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API = "api-version=7.1"
PARENTS = {
    "bug": ("Bug", "Microsoft.VSTS.TCM.ReproSteps"),
    "user-story": ("User Story", "System.Description"),
}
TITLE_LIMIT = 255
PREVIEW = 160
TIMEOUT_SECONDS = 60
ORG_PREFIX = "https://dev.azure.com/"


def fail(message: str) -> NoReturn:
    sys.exit(f"error: {message}")


def validate(spec: dict[str, Any]) -> None:
    if spec.get("kind") not in PARENTS:
        fail(f"kind must be one of {sorted(PARENTS)}")
    task = spec.get("task")
    if not isinstance(task, dict):
        fail("task is required")
    for label, item in (("parent", spec), ("task", task)):
        title, body = str(item.get("title") or "").strip(), str(item.get("body") or "").strip()
        if not title or len(title) > TITLE_LIMIT:
            fail(f"{label} title must be 1 to {TITLE_LIMIT} characters")
        if not body:
            fail(f"{label} body is empty")
        if "<!--" in body:
            fail(f"{label} body still holds a <!-- guidance --> comment")
    for path in spec.get("attachments", []):
        if not os.path.isfile(path):
            fail(f"attachment not found: {path}")


def fields_for(item: dict[str, Any], body_field: str, spec: dict[str, Any], with_estimate: bool = False) -> dict[str, Any]:
    fields = {"System.Title": item["title"].strip(), body_field: item["body"]}
    fields["System.AreaPath"] = spec.get("area")
    fields["System.IterationPath"] = spec.get("iteration")
    if with_estimate:
        fields["Microsoft.VSTS.Scheduling.OriginalEstimate"] = item.get("estimate")
    else:
        fields["System.Tags"] = spec.get("tags")
    return {key: value for key, value in fields.items() if value not in (None, "")}


def patch_of(fields: dict[str, Any], relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    operations = [{"op": "add", "path": "/fields/" + key, "value": value} for key, value in fields.items()]
    operations += [{"op": "add", "path": "/relations/-", "value": relation} for relation in relations]
    return operations


def describe(label: str, type_name: str, fields: dict[str, Any], relations: list[dict[str, Any]]) -> None:
    print(f"{label}: {type_name}")
    for key, value in fields.items():
        text = str(value)
        print(f"  {key} = {text[:PREVIEW] + '…' if len(text) > PREVIEW else text}" + (f"  ({len(text)} chars)" if len(text) > PREVIEW else ""))
    for relation in relations:
        print(f"  relation {relation['rel']} -> {relation['url']}")


def mint_token() -> str:
    az = shutil.which("az")
    if not az:
        fail("the Azure CLI is not installed. Install it, run `az login`, then run this again.")
    try:
        result = subprocess.run([az, "account", "get-access-token", "--resource", AZDO_RESOURCE, "--query", "accessToken", "-o", "tsv"], capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        fail(f"`az account get-access-token` did not answer within {TIMEOUT_SECONDS} seconds.")
    token = result.stdout.strip()
    if result.returncode != 0 or not token:
        fail("no Azure DevOps token. Run `az login` on the EdWire tenant, then run this again.\n" + result.stderr.strip())
    return token


def request(token: str, method: str, url: str, body: Any, content_type: str) -> dict[str, Any]:
    data = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": "Bearer " + token, "Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as response:
            payload = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        fail(f"{method} {url} -> HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:600]}")
    except (urllib.error.URLError, TimeoutError) as error:
        fail(f"{method} {url} -> {error}")
    return json.loads(payload)


def create(token: str, base: str, type_name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    url = f"{base}/_apis/wit/workitems/${urllib.parse.quote(type_name)}?{API}"
    return request(token, "POST", url, operations, "application/json-patch+json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec")
    parser.add_argument("--apply", action="store_true", help="create the work items; without it nothing is sent")
    parser.add_argument("--org", default=ORG)
    parser.add_argument("--project", default=PROJECT)
    args = parser.parse_args()
    if not args.org.startswith(ORG_PREFIX):
        fail(f"--org must start with {ORG_PREFIX}: the Azure DevOps token is sent to it")

    with open(args.spec, encoding="utf-8") as handle:
        spec = json.load(handle)
    validate(spec)
    parent_type, body_field = PARENTS[spec["kind"]]
    task = spec["task"]
    parent_fields = fields_for(spec, body_field, spec)
    task_fields = fields_for(task, "System.Description", spec, with_estimate=True)
    attachments = spec.get("attachments", [])

    if not args.apply:
        describe("parent", parent_type, parent_fields, [{"rel": "AttachedFile", "url": os.path.basename(p)} for p in attachments])
        describe("child", "Task", task_fields, [{"rel": "System.LinkTypes.Hierarchy-Reverse", "url": "(the parent, once created)"}])
        print("dry run: nothing was sent. Re-run with --apply to create these.")
        return

    token = mint_token()
    base = f"{args.org}/{urllib.parse.quote(args.project)}"
    relations = []
    for path in attachments:
        with open(path, "rb") as handle:
            uploaded = request(token, "POST", f"{base}/_apis/wit/attachments?fileName={urllib.parse.quote(os.path.basename(path))}&{API}", handle.read(), "application/octet-stream")
        relations.append({"rel": "AttachedFile", "url": uploaded["url"], "attributes": {"comment": "incident-investigate artifact"}})
        print(f"attached {os.path.basename(path)}")

    parent = create(token, base, parent_type, patch_of(parent_fields, relations))
    print(f"{parent_type} {parent['id']} {base}/_workitems/edit/{parent['id']}")

    task_fields["System.Description"] = task["body"].replace("{parentType}", parent_type).replace("{parentId}", str(parent["id"]))
    child = create(token, base, "Task", patch_of(task_fields, [{"rel": "System.LinkTypes.Hierarchy-Reverse", "url": parent["url"]}]))
    print(f"Task {child['id']} {base}/_workitems/edit/{child['id']}")


if __name__ == "__main__":
    main()
