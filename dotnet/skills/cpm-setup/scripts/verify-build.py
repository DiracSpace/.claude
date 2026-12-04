#!/usr/bin/env python3
"""
Verifies a service still restores/builds/containerizes after apply-cpm.py runs:
  1. `dotnet restore` + `dotnet build` against --root.
  2. `docker build` against every Dockerfile found under --root, using the same
     build context (--root itself) and FEED_ACCESS_TOKEN build-arg that CI uses
     (see .github/workflows/backend-services-*.yml — context: "{service}/src",
     build-args: FEED_ACCESS_TOKEN=${{ github.token }}).

Either stage can be skipped via --skip-dotnet/--skip-docker. Within the Docker stage, a
missing/stopped Docker daemon (or zero Dockerfiles under --root) is reported as SKIPPED — that's
an environment/topology gap unrelated to CPM. A missing GitHub Packages token is different: the
script prompts for one interactively (hidden input) if --feed-access-token wasn't passed and
`gh auth token` didn't resolve one. Only if no terminal is available (e.g. CI) or the prompt is
left blank does this stage report FAILED (exit code 1), rather than silently skipping the one
stage that actually proves the Dockerfile patch works.
"""

import argparse
import getpass
import shutil
import subprocess
import sys
from pathlib import Path

from _cpm_common import find_dockerfiles


def run_streamed(cmd: list[str]) -> bool:
    """Run a command with output streamed straight to the console. Returns True on exit code 0."""
    print(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, check=False)
    return result.returncode == 0


def dotnet_available() -> bool:
    """Return True if the dotnet CLI is on PATH."""
    return shutil.which("dotnet") is not None


def run_dotnet_stage(root: Path) -> bool:
    """Run `dotnet restore` then `dotnet build --no-restore` against root. Returns True if both pass."""
    if not dotnet_available():
        print(
            "\nFAILED dotnet build verification: dotnet CLI not found on PATH. Install the "
            ".NET SDK, or ensure it's on PATH, then re-run.",
            file=sys.stderr,
        )
        return False

    print("\n--- dotnet restore ---")
    if not run_streamed(["dotnet", "restore", str(root)]):
        print("dotnet restore FAILED.", file=sys.stderr)
        return False

    print("\n--- dotnet build ---")
    if not run_streamed(["dotnet", "build", str(root), "--no-restore"]):
        print("dotnet build FAILED.", file=sys.stderr)
        return False

    return True


def docker_available() -> bool:
    """Return True if the docker CLI is on PATH and a daemon is reachable."""
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


def prompt_for_feed_access_token() -> str | None:
    """Interactively prompt for a GitHub Packages token with hidden input. Returns None if no
    terminal is available or the prompt is left blank."""
    if not sys.stdin.isatty():
        return None

    try:
        token = getpass.getpass("GitHub Packages token for Docker build verification (FEED_ACCESS_TOKEN): ")
    except (EOFError, KeyboardInterrupt):
        return None

    return token.strip() or None


def resolve_feed_access_token(explicit_token: str | None) -> str | None:
    """Resolve the GitHub Packages token: --feed-access-token, then `gh auth token`, then an
    interactive prompt (hidden input) if a terminal is available."""
    if explicit_token:
        return explicit_token

    if shutil.which("gh") is not None:
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=False)
        if result.returncode == 0:
            token = result.stdout.strip()
            if token:
                return token

    return prompt_for_feed_access_token()


def docker_tag_for(dockerfile: Path, root: Path) -> str:
    """Derive a lowercase, Docker-legal image tag from a Dockerfile's parent directory."""
    project_dir = dockerfile.relative_to(root).parent.as_posix()
    slug = project_dir.lower().replace("/", "-")
    return f"cpm-verify-{slug}:latest"


def build_dockerfile(
    dockerfile: Path, root: Path, feed_access_token: str, platform: str | None, keep_image: bool
) -> bool:
    """Run `docker build` for a single Dockerfile against the root build context. Returns True on success."""
    tag = docker_tag_for(dockerfile, root)
    rel_dockerfile = dockerfile.relative_to(root).as_posix()

    cmd = [
        "docker",
        "build",
        "-f",
        str(dockerfile),
        "--build-arg",
        f"FEED_ACCESS_TOKEN={feed_access_token}",
        "-t",
        tag,
    ]
    if platform:
        cmd += ["--platform", platform]
    cmd.append(str(root))

    masked_cmd = [
        arg if not arg.startswith("FEED_ACCESS_TOKEN=") else "FEED_ACCESS_TOKEN=***" for arg in cmd
    ]
    print(f"\n--- docker build: {rel_dockerfile} ---")
    print(f"$ {' '.join(masked_cmd)}")
    try:
        result = subprocess.run(cmd, check=False)
        success = result.returncode == 0

        if not success:
            print(f"docker build FAILED for {rel_dockerfile}.", file=sys.stderr)

        return success
    finally:
        # Remove the image on both success and failure — the FEED_ACCESS_TOKEN build-arg is
        # baked into this image's layer history, so a failed build must not leave a tagged
        # image with the token sitting on disk any more than a successful one would.
        if not keep_image:
            subprocess.run(["docker", "rmi", "-f", tag], capture_output=True, check=False)


def run_docker_stage(
    root: Path, explicit_token: str | None, platform: str | None, keep_images: bool
) -> tuple[bool, bool]:
    """Run docker build for every Dockerfile under root. Returns (all_passed, was_skipped)."""
    dockerfiles = find_dockerfiles(root)
    if not dockerfiles:
        print(f"\nNo Dockerfiles found under {root} - skipping Docker build verification.")
        return True, True

    if not docker_available():
        print(
            "\nSKIPPED Docker build verification: docker CLI not found or daemon not running. "
            "Start Docker Desktop (or the docker daemon) and re-run to include this stage.",
            file=sys.stderr,
        )
        return True, True

    feed_access_token = resolve_feed_access_token(explicit_token)
    if not feed_access_token:
        print(
            "\nFAILED Docker build verification: no GitHub Packages token available, so the "
            "in-container `dotnet nuget add source`/restore would 401. This is not an environment "
            "gap like a stopped daemon - pass --feed-access-token, run `gh auth login` so `gh auth "
            "token` resolves one, or re-run interactively and enter a token when prompted.",
            file=sys.stderr,
        )
        return False, False

    all_passed = True
    for dockerfile in dockerfiles:
        if not build_dockerfile(dockerfile, root, feed_access_token, platform, keep_images):
            all_passed = False

    return all_passed, False


def print_summary(dotnet_result: bool | None, docker_result: bool | None, docker_skipped: bool) -> None:
    def label(result: bool | None, skipped: bool = False) -> str:
        if skipped:
            return "SKIPPED"
        if result is None:
            return "SKIPPED (not requested)"
        return "PASSED" if result else "FAILED"

    print("\n" + "=" * 50)
    print(f"dotnet restore/build:  {label(dotnet_result)}")
    print(f"docker build:          {label(docker_result, docker_skipped)}")
    print("=" * 50)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify a service still restores/builds/containerizes after CPM conversion."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Service root directory to verify (default: current directory)",
    )
    parser.add_argument("--skip-dotnet", action="store_true", help="Skip the dotnet restore/build stage")
    parser.add_argument("--skip-docker", action="store_true", help="Skip the docker build stage")
    parser.add_argument(
        "--feed-access-token",
        default=None,
        help="GitHub Packages token for the Docker build-arg (default: `gh auth token`, then an "
        "interactive prompt)",
    )
    parser.add_argument(
        "--platform",
        default=None,
        help="Passed through to `docker build --platform` (default: host platform)",
    )
    parser.add_argument(
        "--keep-images",
        action="store_true",
        help="Don't `docker rmi` images built for verification (default: removed after each build)",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    if not root.is_dir():
        print(f"ERROR: --root {root} is not a directory", file=sys.stderr)
        return 1

    if args.skip_dotnet and args.skip_docker:
        print("ERROR: --skip-dotnet and --skip-docker together leave nothing to verify", file=sys.stderr)
        return 1

    dotnet_result = None
    if not args.skip_dotnet:
        dotnet_result = run_dotnet_stage(root)

    docker_result = None
    docker_skipped = False
    if not args.skip_docker:
        docker_result, docker_skipped = run_docker_stage(
            root, args.feed_access_token, args.platform, args.keep_images
        )

    print_summary(dotnet_result, docker_result, docker_skipped)

    failed = (dotnet_result is False) or (docker_result is False)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
