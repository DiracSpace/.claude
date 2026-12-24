"""Prepare a read-only Elasticsearch API key for the remote-env skill: what to paste into Kibana, and the target.

Nothing here talks to the cluster. The user creates the key in Kibana, signed in as themselves, so the key belongs to
them, expires, and can be revoked without anyone else.
"""

import json
from collections.abc import Sequence
from typing import Any

KIND = "elasticsearch"
KEY_NAME = "claude-logs-readonly"
DOCS = (
    ("API keys in Kibana", "https://www.elastic.co/docs/deploy-manage/api-keys/elasticsearch-api-keys"),
    ("Index privileges", "https://www.elastic.co/docs/reference/elasticsearch/security-privileges"),
    ("Find the Elasticsearch endpoint", "https://www.elastic.co/docs/solutions/search/search-connection-details"),
)


def role_descriptors(streams: Sequence[str]) -> dict[str, Any]:
    """Reads the listed streams and nothing else: no cluster privilege, no write, no restricted index."""
    return {
        "claude_logs_readonly": {
            "cluster": [],
            "indices": [
                {
                    "names": list(streams),
                    "privileges": ["read", "view_index_metadata"],
                    "allow_restricted_indices": False,
                }
            ],
        }
    }


def target_entry(url: str, streams: Sequence[str]) -> dict[str, Any]:
    return {"kind": KIND, "url": url, "streams": list(streams)}


def add_target(descriptor: dict[str, Any], environment: str, tier: str, target: str, entry: dict[str, Any]) -> None:
    """Adds or replaces the target. A new environment takes the tier; an existing one keeps its own."""
    environments: dict[str, Any] = descriptor.setdefault("environments", {})
    environments.setdefault(environment, {"tier": tier}).setdefault("targets", {})[target] = entry


def describe(reference: str, tier: str, entry: dict[str, Any], key_days: int) -> str:
    return "\n".join(
        [
            f"Onboard {reference} ({tier}): read-only logs from Elasticsearch",
            f"- streams: {', '.join(entry['streams'])}; nothing else is readable, and nothing is writable",
            f"- descriptor target: {json.dumps(entry)}",
            "",
            "In that environment's Kibana, signed in as yourself:",
            "1. Open Stack Management > Security > API keys and choose Create API key.",
            f"2. Name it {KEY_NAME}, type Personal (User) API key, and set it to expire in {key_days} days"
            f"{'' if tier == 'production' else ' (optional outside production)'}.",
            "3. Turn on the restriction of privileges (Control security privileges) and paste:",
            json.dumps(role_descriptors(entry["streams"]), indent=2),
            "4. Create it, choose the Encoded format and copy it. Kibana shows it once.",
            "5. In your own terminal, store it (the prompt hides the key, then asks when it expires):",
            '   uv run --script "$HOME/.claude/skills/remote-env/scripts/remote_env.py" secret set ' + reference,
            "",
            "More:",
            *(f"- {title}: {link}" for title, link in DOCS),
        ]
    )
