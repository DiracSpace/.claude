"""Fill templates/repro-grpc.py into a standalone repro script. Writes one file; calls no service.

Run as: python -I render_repro.py --out FILE --title TEXT --expected TEXT --proto-dir DIR --proto RELATIVE.proto
        --service FULL.SERVICE.NAME --method NAME --request-json FILE

--proto is the .proto path as importers write it, relative to --proto-dir (the include directory that
fetch_protos.py filled). The script reads protos/ beside itself at run time, so that directory should be
<out dir>/protos; a note says so when it is not.

Every placeholder of the template must be supplied. The result must compile as Python, or nothing is written.
"""
import argparse
import json
import os
import re
import sys

PLACEHOLDER = re.compile(r"\{([a-z][A-Za-z0-9]*)\}")
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "repro-grpc.py")


def posix(path: str) -> str:
    return os.path.abspath(path).replace("\\", "/")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--proto-dir", required=True)
    parser.add_argument("--proto", required=True, help="path of the .proto relative to --proto-dir")
    parser.add_argument("--service", required=True)
    parser.add_argument("--method", required=True)
    parser.add_argument("--request-json", required=True, help="file holding the request body as JSON")
    args = parser.parse_args()

    if os.path.exists(args.out):
        sys.exit(f"{args.out} already exists; not overwriting")
    if not os.path.isfile(os.path.join(args.proto_dir, args.proto)):
        sys.exit(f"proto file not found: {os.path.join(args.proto_dir, args.proto)}")
    with open(args.request_json, encoding="utf-8") as handle:
        body = json.dumps(json.load(handle), indent=2, ensure_ascii=False)
    if "'''" in body:
        sys.exit("the request body contains ''' and cannot be embedded")

    values = {
        "incidentTitle": " ".join(args.title.split()).replace('"""', "'''"),
        "expectedOutcome": args.expected.replace('"""', "'''"),
        "protoFile": json.dumps(args.proto.replace("\\", "/")),
        "grpcService": json.dumps(args.service),
        "grpcMethod": json.dumps(args.method),
        "requestJson": body,
    }
    with open(TEMPLATE, encoding="utf-8") as handle:
        source = handle.read()
    wanted = set(PLACEHOLDER.findall(source))
    if wanted != set(values):
        sys.exit(f"template placeholders {sorted(wanted)} do not match the supplied values {sorted(values)}")
    source = PLACEHOLDER.sub(lambda match: values[match.group(1)], source)
    compile(source, args.out, "exec")

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(source)
    print(f"wrote {args.out}")
    beside = os.path.join(os.path.dirname(os.path.abspath(args.out)), "protos")
    if posix(args.proto_dir) != posix(beside):
        print(f"note: the script reads {beside} unless run with --proto-dir {posix(args.proto_dir)}")


if __name__ == "__main__":
    main()
