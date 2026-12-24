# How to investigate

Follow these steps in order whenever a task asks how something works, why it behaves a certain way, where to change it, or how to build it. Plans included: plan mode and planning skills start at step 1 too.

## 1. Find the world

The SessionStart hook prints a **World bootstrap** block: the world, the absolute paths of its public docs and private Vault notes, and the repository's own `CONTEXT.md` and ADRs. Read the files it names before your first plan, investigation or question to the user. Without the block, apply `workspaces.md` and suggest `/setup`.

Then read the Vault notes that match the task's topic, such as identity, infrastructure or a product. The Vault is the authority. The public docs are its sanitized summary.

## 2. Name the component

Every file belongs to exactly one architectural component: in EdWire, an Application, an HttpAggregator, a gRPC Service, a Package, a Job or Infra (see `edwire/components.md`). In the Startup world, it is a Product Frontend, a Proxy, a Backend API, Jobs, a Website, a Relay, a Platform Service, an SDK or Infra (see `startup/components.md`). Say which one, by name, before explaining behavior.

- **One operation, several components.** A logical operation such as "get a connection" is usually implemented once per component: a controller in the HttpAggregator and an RPC handler in the gRPC Service. These are different code, with different responsibilities and often different behavior. Check each one separately. Never let a finding in one stand in for the other.
- **Label your answers.** Write "the **Tenant HttpAggregator** masks it before responding", not "the API masks it".
- **Follow the hop.** When behavior crosses a boundary (HTTP → gRPC → database, or service → Kafka → consumer), trace the hop and cite a file on each side.

## 3. Establish current behavior, in this order

1. **Code on the current branch.** Read the actual code path: entry point, handler, mapping, persistence. Cite files.
2. **Configuration.** In the Startup world, the effective value comes from the infrastructure-as-code (`iac`) and the deployment platform (`deploy`) in the `infra` repository, not from `appsettings*.json` defaults. For EdWire, the effective value for an environment comes from the devops repository (see `docs/edwire/architecture/environments.md`), not from `appsettings*.json` defaults.
3. **Runtime data.** Only read-only, and only under the user's existing rules for environment access. When the World bootstrap lists `logs` for the environment, read them with the `remote-env` skill.
4. **Git history, last.** Use it to explain *why* or *since when*, never to establish *what* the code does. See `git-investigation.md`.

## 4. Before asking the user to act

Before asking the user to do anything by hand, such as registering a redirect, creating a user, setting a secret or provisioning an environment, look for where it is already provisioned:

- **Startup:** the `infra` repository (its `iac` and `server-config` code and runbooks; the folders are in the Vault role map, `Constelutions/Architecture/infrastructure.md`), and the Vault notes on identity and infrastructure.
- **EdWire:** `eg-platform-devops` and `eg-terraform-*`, and the Vault notes.

Propose the code change or script that provisions it there first. Ask for a manual step only when no such path exists, and say what you searched.

## 5. Report

- Separate what you verified (with file paths) from what you inferred.
- If the docs and the code disagree, trust the code, tell the user, and propose a fix to the doc.
