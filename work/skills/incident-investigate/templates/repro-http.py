#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp"]
# ///

"""
Repro for an HTTP entry point: gets a client-credentials token, then runs each step in order and logs
the status and body. Copy it to the artifact directory and fill in CONFIG and STEPS by hand.

    uv run <this-file>

A step is (method, path, body). A path is relative to resource_url. A body is a dict, or None for a GET.
Never put a credential in a file that is committed. The investigator decides where it lives.
"""

import asyncio
import json
import logging
from base64 import b64encode
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientSession

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S%z",
    level=logging.DEBUG,
)
logger = logging.getLogger("repro-http")


@dataclass
class Connection:
    auth_url: str
    resource_url: str
    client_id: str
    client_secret: str


CONFIG = Connection(
    auth_url="",  # {base}/oauth/token
    resource_url="",  # {base}/data/v3
    client_id="",
    client_secret="",
)

# What the output should show when the problem is present: {expected}
STEPS: list[tuple[str, str, dict[str, Any] | None]] = [
    # ("GET", "ed-fi/programs?educationOrganizationId=...", None),
    # ("POST", "ed-fi/{resource}", {"...": "..."}),
]


async def fetch_token(session: ClientSession) -> str:
    credentials = b64encode(f"{CONFIG.client_id}:{CONFIG.client_secret}".encode()).decode()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": f"Basic {credentials}",
    }
    async with session.post(CONFIG.auth_url, data={"grant_type": "client_credentials"}, headers=headers) as response:
        response.raise_for_status()
        return (await response.json())["access_token"]


async def main() -> None:
    async with ClientSession() as session:
        headers = {"Authorization": f"Bearer {await fetch_token(session)}", "Content-Type": "application/json"}

        for method, path, body in STEPS:
            url = f"{CONFIG.resource_url.rstrip('/')}/{path}"
            logger.info("%s %s\n%s", method, url, json.dumps(body, indent=2) if body is not None else "")
            async with session.request(method, url, json=body, headers=headers) as response:
                logger.info("<- %d %s  Location=%s\n%s", response.status, response.reason,
                            response.headers.get("Location"), await response.text())


if __name__ == "__main__":
    asyncio.run(main())
