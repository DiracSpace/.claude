# This repository is public: nothing about how the worlds are built

`DiracSpace/.claude` is a **public** repository. This is a fact, not something to check: never run `gh` to confirm it. Everything committed, pushed or posted in a pull request, issue or commit message is world-readable, and history keeps it for good. The aim is that a stranger reading it learns nothing that helps them map or enter the user's networks.

## What never goes in

Examples, test fixtures, `EXAMPLE.md` files, skill text, docs, comments, commit messages and pull request bodies all count.

- **How a world is built or connected:** diagrams of any kind (Mermaid, ASCII, images), component maps, request or access flows, deployment chains, network layout.
- **What runs there, by name and version:** services, products, databases, identity, proxy, deployment and admin tools, kernel, distro release, packages.
- **Where things are:** hostnames, addresses, domains, ports, regions, the map from a stage or region to a real environment.
- **How access and secrets work:** the admin path, where secrets are stored, which product signs users in.
- **The state of a host:** CVE status, mitigations, firewall posture, what is or is not installed, probe or command output.
- **Secret values.** Environment variable *names* are fine; their values never are.

## What goes instead

- A role word: "the identity provider", "the server", "the proxy".
- A placeholder: `<world>/<env>`, `CVE-2026-0001`, `6.1.100`, `example.com`, `192.0.2.1`. Invent values; never copy a real one into a fixture.
- A pointer: `details: Personal-Vault/<World>/Architecture/<note>.md`.

The detail goes in `Personal-Vault/<World>/Architecture/` (`<root>/Personal-Vault/`, see `workspaces.md`). The World bootstrap names those notes at session start; read them for debugging. Never copy their contents into a public place.

## Before every commit, push or pull request text

1. Read the whole diff, and the message you are about to write, against the list above. A line that fits any category moves to the Vault and leaves a pointer.
2. When unsure, treat it as sensitive and ask the user.
3. Say in the reply that you checked, and what you moved or removed.

The public docs under `docs/<world>/architecture/` stay at their current level of detail. Do not add to them beyond it.

## If it leaks

Do not try to hide it. Tell the user at once, naming the commit. Removing a commit from GitHub is not enough: it can stay reachable by its hash, and a rewrite needs a force-push, which is the user's decision. They may need GitHub Support to purge it.
