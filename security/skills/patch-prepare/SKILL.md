---
name: patch-prepare
description: Turns an approved cve-audit spec into the patch, without touching any host. For the Constelutions VPS it opens a ready-for-review pull request on the infra repository (worktree on the latest main, a temporary Ansible role when needed, a runbook, the explanation in the body) and writes the bash script that fixes the live machine under the patches folder. Use after the user approved a spec, when they ask to "prepare the patch", "write the fix" or "open the PR for this CVE".
argument-hint: "<path to spec.md>"
allowed-tools: Bash(uv run --script *spec.py check *)
---

This skill writes files and a pull request. It never contacts a host: `patch-review` checks the script it writes and `patch-apply` is the only skill that runs it. The spec is the contract; the patch does what the spec's "What we will change" says, no more.

`spec` is `uv run --script $HOME/.claude/security/scripts/spec.py`.

End state: the spec's route is on disk: a script and its rollback beside the spec, and for a repository route a ready-for-review pull request. Nothing has run on a host.

## Parameters

- **`<path to spec.md>`**: the spec `cve-audit` printed, under `<root>/patches/<world>/<CVE>/`.

## Ground rules

1. **No approval line, no patch.** Run `spec check --approved <spec>` first. A failure ends the skill with its reason.
2. **Specs are never committed.** The spec, the scripts and the review stay in `patches/`. The pull request carries the explanation in its body and the runbook.
3. **Linux only.** A host whose `host.os` is not `linux` is out of scope.
4. **Nothing that touches `host.protected`.** The change must not edit, restart or reconfigure Tailscale or SSH. If the spec's plan needs that, stop and tell the user.
5. **Opening the pull request is an outward action.** Show the diff and the title and body first. The user's request to prepare the patch covers opening one pull request for this change, ready for review, against `main`. It never covers merging.
6. **Never print a secret**, and keep hostnames and addresses out of the pull request body and the runbook.

## Execution Steps

### Step 1 — Read the spec and pick the route

Read the spec. Read the environment's `host.patch_route` (`remote_env list`): `infra-pr` means a repository change plus a script; `manual` means the script only. Most patches need the script, because Ansible may not have run on the host for a long time: the script is what changes the live machine now and the pull request brings the repository in line.

### Step 2 — Repository route (`infra-pr`)

In the repository named by `host.repo`:

1. `git fetch origin`, then a worktree on the latest `origin/main`, under `.claude/worktrees/` and named after the branch:

   ```bash
   git worktree add .claude/worktrees/ops-vps-<cve-lowercase> -b ops/vps-<cve-lowercase> origin/main
   ```

2. Change Ansible only when the spec says a configuration must persist. Follow `vps/ansible/roles/noisytcp_mitigation`: its own role, a header comment saying what it mitigates and when to remove it, a drop-in file named to sort after the hardening files, an entry in `vps/ansible/site.yml` marked `Temporary`. A fixed package needs no role: the existing patching role installs it.
3. Write the runbook in `docs/runbooks/<issue>/README.md` from `docs/runbooks/_template/TEMPLATE.md`, the way the earlier CVE runbooks read: symptom, root cause, evidence, fix, how to undo, when to remove it. Evidence is the minimal facts of the spec.
4. Commit with the repository's style (`ops(vps): …`, `docs(runbooks): …`), one logical commit per concern, ending with the attribution line the session requires. Push the branch.
5. Open the pull request against `main`, ready for review, with the explanation in the body: what the CVE is, whether the VPS is affected, what the change does, what it cannot fix, how to undo it, and that the live host is patched by a script that is not part of this repository. Link the tracker pages, not the spec.

### Step 3 — The script

Write `<spec folder>/apply.sh` and `<spec folder>/rollback.sh`:

- `#!/usr/bin/env bash`, `set -euo pipefail`, a log line before each action, and `# --- step: <name> ---` marker lines between sections so `patch-apply` can run it step by step.
- Idempotent: running it twice leaves the same state. Check before changing.
- Every change it makes, `rollback.sh` reverses, and says what it cannot reverse.
- Ends by printing `tailscale status` (a read-only look) and, for a kernel change, whether a reboot is pending. It never reboots by itself.
- The commands the spec describes and nothing else. No cleanup, no upgrades "while we are here".

### Step 4 — Report

List the files written and the pull request link, and say: run `patch-review` on each script next. Say what would still be open after the patch (a reboot, a removal date for the temporary role).
