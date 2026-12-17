---
name: patch-apply
description: Applies a reviewed patch script to a world's remote Linux host over Tailscale SSH after the user's explicit approval. Checks the spec approval and the review hash, copies the script (scp), runs it with passwordless sudo, whole or step by step, confirms Tailscale and SSH stayed up, re-checks the CVE and writes a result file. Use after patch-review, when the user says "apply the patch", "run the fix on the VPS" or approves a reviewed script.
argument-hint: "<path to apply.sh> [<world>/<env>] [--step]"
allowed-tools: Bash(uv run --script *remote_env.py list*) Bash(uv run --script *remote_env.py inspect *) Bash(uv run --script *spec.py check *)
---

This is the only skill that changes a host. It runs one reviewed file, on the environment the user approved, and proves the result. [`remote_env.py push`](../../../skills/remote-env/scripts/remote_env.py) copies the script and `run-script` runs it with `sudo -n`; both refuse a script whose hash differs from its `.review.md` or whose verdict is Blocked.

`remote_env` is `uv run --script $HOME/.claude/skills/remote-env/scripts/remote_env.py`; `spec` is `uv run --script $HOME/.claude/security/scripts/spec.py`.

End state: the script ran on the host the user named, the tailnet and SSH paths are still up, a probe shows the CVE's condition fixed (or says why not), and `result.md` records it. A pending reboot is reported, not done.

## Parameters

- **`<path to apply.sh>`**: the reviewed script, beside its spec and `<script>.review.md`.
- **`<world>/<env>`**: the target. Leave it out and the skill uses the spec's environment, and confirms it.
- **`--step`**: run the script's `# --- step: <name> ---` sections one at a time, with a check between them.

## Ground rules

1. **The user's own message asks for it.** Applying to production needs the user's current message to ask for it and to name the environment; a yes to a question that names it as production also counts. An earlier read approval from `cve-audit` never covers this. Pass `--approved` only on these calls.
2. **Three gates, in order:** `spec check --approved <spec>` passes, the review hash matches, the verdict is not Blocked. The runner enforces the last two; run `spec check` first.
3. **Show before sending.** Print the script and the review's verdict, downtime and findings, then ask, in a paragraph of its own, naming the environment and its tier.
4. **Only `push` and `run-script`.** No `ssh`, `scp` or `sudo` by hand. A refusal (exit 4) is final: report its reason.
5. **Never reboot.** A pending reboot goes in the report; the user chooses when.
6. **Stop on trouble.** A non-zero exit, a failed canary or a lost tailnet path ends the run; offer `rollback.sh` (reviewed the same way) and never run it unasked.
7. **Never print a secret.** A production result goes to `result.md` as minimal facts only: versions, package names, port numbers, pass or fail.

## Execution Steps

### Step 1 — Check the gates

Run `spec check --approved <spec>`. Confirm `<script>.review.md` exists and note its verdict. When the review is missing or stale, stop and send the user to `patch-review`.

### Step 2 — Baseline

Run `inspect` for `tailscale`, and the probes that show the state the patch changes (the same ones `cve-audit` used). Record them for the result.

### Step 3 — Ask

Show the script and the review summary, then ask:

> Apply `<script>` on `<world>/<env>` (production)? It <downtime estimate>. The review verdict is <verdict>.

Wait for the yes. A changed script is a new question.

### Step 4 — Copy

```bash
remote_env push <world>/<env> --file <script> --dest <CVE>/<name>.sh --approved
```

It prints the path on the host and the sha256, and checks the copy is identical.

### Step 5 — Run

Whole script:

```bash
remote_env run-script <world>/<env> --file <script> --dest <CVE>/<name>.sh --approved
```

With `--step`, run each marked section in turn: show the section, run it, then `inspect --probe tailscale` and `inspect --probe service --arg ssh`, and continue only when both still answer. Running a section alone needs a script split at its markers; write each section to a scratch file, review it the same way, and push it as its own script.

### Step 6 — Prove it

Re-run the audit probes from Step 2 and compare. Say plainly: fixed, mitigated (what remains), or not fixed (why). Run `reboot-required` and report it.

### Step 7 — Record

Write `<spec folder>/result.md`: date, environment, script hash, exit status, the before and after facts, whether a reboot is pending, and what stays open (a temporary role to remove, a reboot to schedule, the pull request to merge).
