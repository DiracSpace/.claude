# Sensitive architecture stays in the Vault

Every repository in this config is public. Its documents, commit messages, pull requests and issues are public too. Treat architecture detail as a map for an attacker.

## Never write in a public place

- how the server, network or hosting is built, hardened, patched or monitored;
- security controls, their limits and thresholds, or how to get around them;
- known gaps, weaknesses, incidents or vulnerability fixes;
- hostnames, addresses, accounts, keys, secret names or values, and customer names;
- internals of a security product, such as detection logic, defaults or maturity gaps.

A public document names the component, the folder and where to look. It stops there.

## Where the detail goes

Write it in `Personal-Vault/<World>/Architecture/`. The Vault is the private repository that sits next to the world folders, for example `~/Proyectos/Personal-Vault/` on this machine. `<World>` is `EdWire` or `Constelutions`. Read the Vault first when a task needs the detail. Never copy its contents into a public repository, a commit message, a pull request or an issue.

## When unsure

Treat the detail as sensitive. Write it in the Vault, and put a one-line pointer in the public document. Ask the user when the line is unclear.

## If it leaks

Do not try to hide it. Tell the user at once. Removing a commit from GitHub is not enough: the commit can stay reachable by its hash, so the user may need GitHub Support to purge it.
