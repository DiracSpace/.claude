# /// script
# requires-python = ">=3.10"
# dependencies = ["grpcio>=1.60", "grpcio-tools>=1.60"]
# ///
r"""Reproduction: {incidentTitle}

Calls one unary gRPC method on a Development environment and prints the response. The request body is
REQUEST_JSON below; edit it to the values that trigger the problem before running.

Expected outcome when the problem is present:
{expectedOutcome}

The .proto files are read from the protos/ directory beside this script, or from --proto-dir. Fetch them with the
incident-investigate skill's fetch_protos.py, or copy them there.

The Production guard only checks the target's host name for "prod". Confirm the target is Development yourself.

Run:
  uv run <this-file> --target <host:port> --token-env <ENV_VAR> [--proto-dir <dir>] [--metadata name=value ...] [--dry-run]
"""
import argparse
import importlib.resources
import os
import re
import sys
import tempfile

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory
from grpc_tools import protoc

PROTO_FILE = {protoFile}
DEFAULT_PROTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "protos")
GRPC_SERVICE = {grpcService}
GRPC_METHOD = {grpcMethod}
REQUEST_JSON = r'''{requestJson}'''
# EdGraph services return the full problem-details JSON (stack traces) in grpc-message, well over the 8 KB default.
GRPC_OPTIONS = [("grpc.max_metadata_size", 65536)]
PRODUCTION_HOST = re.compile(r"prod", re.IGNORECASE)


def load_pool(proto_dir: str) -> descriptor_pool.DescriptorPool:
    if not os.path.isfile(os.path.join(proto_dir, PROTO_FILE)):
        sys.exit("missing " + PROTO_FILE + " in " + proto_dir + ". Put the .proto files there or pass --proto-dir.")
    well_known = str(importlib.resources.files("grpc_tools") / "_proto")
    with tempfile.TemporaryDirectory() as tmp:
        compiled = os.path.join(tmp, "descriptors.pb")
        arguments = ["protoc"] + ["-I" + path for path in [proto_dir, well_known]]
        arguments += ["--include_imports", "--descriptor_set_out=" + compiled, PROTO_FILE]
        if protoc.main(arguments) != 0:
            sys.exit("protoc could not compile " + PROTO_FILE)
        descriptors = descriptor_pb2.FileDescriptorSet()
        with open(compiled, "rb") as handle:
            descriptors.ParseFromString(handle.read())
    pool = descriptor_pool.DescriptorPool()
    for file_proto in descriptors.file:
        pool.AddSerializedFile(file_proto.SerializeToString())
    return pool


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, help="host:port of the Development gateway or service")
    parser.add_argument("--token-env", help="name of the environment variable that holds the bearer token")
    parser.add_argument("--metadata", action="append", default=[], metavar="NAME=VALUE", help="extra call metadata, repeatable")
    parser.add_argument("--proto-dir", default=DEFAULT_PROTO_DIR, help="include directory holding the .proto files (default: protos/ beside this script)")
    parser.add_argument("--insecure", action="store_true", help="plaintext channel, for a local port-forward; refused with --token-env unless the target is localhost")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--dry-run", action="store_true", help="print the request and stop")
    args = parser.parse_args()

    if args.insecure and args.token_env and args.target.rpartition(":")[0] not in ("localhost", "127.0.0.1"):
        sys.exit("refusing to run: --insecure with --token-env would send the token unencrypted. Use it for a local port-forward only.")
    if PRODUCTION_HOST.search(args.target):
        sys.exit("refusing to run: the target looks like Production. This script is for Development.")

    pool = load_pool(args.proto_dir)
    method = pool.FindServiceByName(GRPC_SERVICE).FindMethodByName(GRPC_METHOD)
    if method.client_streaming or method.server_streaming:
        sys.exit(GRPC_SERVICE + "/" + GRPC_METHOD + " is a streaming method; this script handles unary calls only.")
    request_type = message_factory.GetMessageClass(method.input_type)
    response_type = message_factory.GetMessageClass(method.output_type)
    request = json_format.Parse(REQUEST_JSON, request_type())

    print("request:")
    print(json_format.MessageToJson(request))
    if args.dry_run:
        return

    metadata = []
    if args.token_env:
        token = os.environ.get(args.token_env)
        if not token:
            sys.exit("environment variable " + args.token_env + " is empty")
        metadata.append(("authorization", "Bearer " + token))
    for pair in args.metadata:
        name, _, value = pair.partition("=")
        metadata.append((name.strip().lower(), value))

    if args.insecure:
        channel = grpc.insecure_channel(args.target, options=GRPC_OPTIONS)
    else:
        channel = grpc.secure_channel(args.target, grpc.ssl_channel_credentials(), options=GRPC_OPTIONS)
    call = channel.unary_unary(
        "/" + GRPC_SERVICE + "/" + GRPC_METHOD,
        request_serializer=request_type.SerializeToString,
        response_deserializer=response_type.FromString,
    )
    try:
        response = call(request, metadata=metadata, timeout=args.timeout)
    except grpc.RpcError as error:
        print("status: " + str(error.code()) + " - " + str(error.details()))
        for key, value in error.trailing_metadata() or []:
            print("trailer " + key + ": " + str(value))
        sys.exit(1)
    print("status: OK")
    print(json_format.MessageToJson(response))


if __name__ == "__main__":
    main()
