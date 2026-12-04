---
name: finance-connect-broker
description: Checks whether the saved GBM+ session works, renews it from its refresh token when it can, and otherwise tells the user to run the interactive login in their own terminal, where the password and the authenticator code are typed and never reach the chat. Writes only the session file.
argument-hint: "[--status]"
disable-model-invocation: true
allowed-tools: Read Bash(uv run --script *gbm_session.py:*)
---

This skill gets the user a working GBM+ session for the skills that read the account. [`gbm_session.py`](../../scripts/gbm_session.py) checks and renews the session. [`gbm_login.py`](../../scripts/gbm_login.py) makes it, and only the user runs it.

End state: `{store}/.credentials/gbm-session.json` holds a session the broker accepts, or the user knows the one command to run to make it. No password, code or token has appeared in the chat.

`{store}` is defined in [`store.md`](../../guidelines/store.md). The endpoints and their evidence are in [`gbm-api.md`](../../guidelines/gbm-api.md).

## Parameters

- **`[--status]`** — report the session's state and stop. Never renews and never writes.

## Ground rules

1. **Never ask for, print or store a password, an authenticator code or a token in the chat.** The user types them into `gbm_login.py` in their own terminal.
2. **Never run `gbm_login.py`.** It prompts for secrets. Only the user runs it, and no `allowed-tools` entry names it.
3. **Never place an order or change the account.** The skill reads the session and writes only the session file.
4. **Never retry a refused login or refresh.** A second attempt can lock the account. Relay the refusal and stop.
5. **Say the service is unofficial.** The API is reverse-engineered from the web app, GBM does not document it, and its terms may forbid automated access. Say so at the first use in a conversation.

## Execution Steps

### Step 1 — Check the session

```bash
uv run --script "{path-to-skill}/../../scripts/gbm_session.py" status
```

It prints JSON with `state`, `minutes_left`, `store` and `secret_tool`, and never a token.

- **`secret_tool` is `missing`:** the system keyring tool is not installed. Give the user the install command from the "Session storage" section of [`gbm-api.md`](../../guidelines/gbm-api.md) for their system and stop. Never run it. When they have installed it, run Step 1 again.
- **`secret_tool` is `no_service`:** no keyring service is running. Say so, and say that the login can keep the session in a file that is not encrypted, but only when the user types `yes` to it. Stop.
- **`valid`:** report the minutes left and the `store`, and stop.
- **Any state, with `[--status]`:** report the state and stop.
- **`expired` with a refresh token:** continue to Step 2.
- **`missing`, or `expired` without a refresh token:** continue to Step 3.

### Step 2 — Renew

```bash
uv run --script "{path-to-skill}/../../scripts/gbm_session.py" refresh
```

The script replaces the session file in one step, so a failed write leaves the old file whole.

- **Exit 0:** report the new minutes left and stop.
- **Exit 2, a wrong argument:** relay the message and stop.
- **Exit 3, refused:** the refresh token is revoked. Continue to Step 3.
- **Exit 5, the service failed:** relay the message and stop.

### Step 3 — Hand the login to the user

Tell the user to run this in their own terminal, with the `!` prefix in a Claude Code session so the prompts reach them:

```bash
! uv run --script "{path-to-skill}/../../scripts/gbm_login.py"
```

Say what it asks for: the password and the six-digit code from the authenticator app, always, and the account email and the approximate latitude and longitude of the device unless `GBM_EMAIL`, `GBM_DEVICE_LATITUDE` and `GBM_DEVICE_LONGITUDE` are set in the environment or in `~/.finance/.env`. Say that nothing it asks for is saved except the tokens. Stop. When the user says it finished, run Step 1 again.
