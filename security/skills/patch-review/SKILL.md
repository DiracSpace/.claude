---
name: patch-review
description: Reviews a patch script before it is applied. A deterministic scan flags destructive commands, restarts and reboots, firewall and kernel-setting changes, system-file writes, code fetched at run time, and anything touching Tailscale or SSH, and lists commands it has no rule for. Then the model weighs the whole script against the host's architecture for downtime and irreversible changes, and writes a review file recording the script's hash and a verdict (Safe, Needs attention, Blocked). Use after patch-prepare, before patch-apply, or when asked to "review this script" or "is this safe to run on the VPS".
argument-hint: "<path to apply.sh | rollback.sh>"
allowed-tools: Bash(uv run --script *script_review.py scan *) Bash(uv run --script *remote_env.py list*) Bash(uv run --script *remote_env.py inspect *)
---

The review is the gate `patch-apply` relies on. [`script_review.py`](../../scripts/script_review.py) is a floor: it finds what it has rules for and reports every other command as **unrecognised**, so no list has to cover every command. The model reads the whole script, including the unrecognised lines, against how the machine is built. The runner refuses a script whose hash differs from the review's, so an edit after the review sends it back here.

`script_review` is `uv run --script $HOME/.claude/security/scripts/script_review.py`; `remote_env` is `uv run --script $HOME/.claude/skills/remote-env/scripts/remote_env.py`.

End state: `<script>.review.md` sits beside the script with its sha256, a verdict, a downtime estimate and the reasoning. Nothing was changed on any host.

## Parameters

- **`<path>`**: the script to review. Review `apply.sh` and `rollback.sh` separately: each gets its own file.

## Ground rules

1. **Read-only.** The review runs the scan and read-only probes. It never runs the script, not even with a dry-run flag the script offers.
2. **The scan sets the floor.** `write` refuses a verdict below it: a protected hit or run-time code is **Blocked**; any medium or high finding is at least **Needs attention**. The model may raise a verdict, never lower it.
3. **Every unrecognised line is read.** Say what each does in the assessment.
4. **Judge against this machine,** not in general: what runs on it, what restarts, what the patch removes.
5. **Production probes ask once per session,** as in `cve-audit`.

## Execution Steps

### Step 1 — Scan

Get the environment's `host.protected` from `remote_env list`, then:

```bash
script_review scan <script> --protected <services, ports and interfaces from host.protected>
```

Read the JSON: each finding has a line, category (destructive, downtime, network, system-write, remote-exec, package-change, protected, unrecognised), severity and reason.

### Step 2 — Read the script

Read the whole file. For each finding and each unrecognised line, decide what it really does. Check that `set -euo pipefail` is on, that steps are idempotent, and that nothing runs that the spec did not describe.

### Step 3 — Weigh it against the architecture

Use the Vault architecture notes and, when a fact is missing, a read-only probe (`listeners`, `docker-ports`, `service`, `reboot-required`). Answer:

- **Downtime:** which services or containers stop or restart, for how long, and who notices (the reverse proxy, the identity provider, the databases, the contact relay).
- **Irreversible:** what cannot be undone by `rollback.sh` (removed packages, deleted data, a kernel that replaced the old one).
- **Reachability:** whether any step can cut the Tailscale path or the public SSH path, directly or by a firewall or network change; whether the script keeps a way back in.
- **Reboot:** whether the change needs one, and that the script leaves it to the user.
- **Rollback:** whether `rollback.sh` really reverses each step, in reverse order.

### Step 4 — Write the review

Put the assessment in a notes file in the scratchpad, then:

```bash
script_review write <script> --verdict "Safe|Needs attention|Blocked" --downtime "<estimate, or none>" \
  --protected <terms> --notes <notes file>
```

- **Safe**: no finding above low, nothing unrecognised that matters, no downtime.
- **Needs attention**: something restarts, changes configuration, or removes something, and the assessment says why it is acceptable and what to watch.
- **Blocked**: it touches what must stay, runs code it does not show, or a step cannot be undone with no way back. Say what to change.

### Step 5 — Report

Give the verdict, the downtime estimate, the three most important findings and the review path. For **Blocked**, say what to change in the script and offer to hand it back to `patch-prepare`.
