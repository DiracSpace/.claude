# GBM+ web API

What the live-read scripts (`finance/scripts/gbm_*.py`, `gbm_orders.py`, `gbm_positions.py`) send and expect. This file is the only place these facts are written; a script that disagrees with it is wrong, or this file is out of date.

**The API is unofficial.** It is the one the GBM+ web app calls, undocumented by GBM and found by reading that app's traffic. It can change without notice, and GBM's terms may forbid automated access. The user accepts that risk. The scripts only read; none can place, change or cancel an order.

## Evidence

Every row says how we know it. **claimed** means one third party's published notes, not yet seen by us. **confirmed** means the user captured it from their own browser (DevTools) or a live run on the date shown. Until a row is confirmed, a script that fails on it is the first sign the claim is wrong.

| Mark | Meaning |
| ---- | ------- |
| claimed | from the notes of the `gbm-mx-api` project, read as a specification; nothing from it is installed or run |
| confirmed `date` | seen in the user's own traffic or live run on that date |

All rows below are **claimed** on 2026-12-04.

## Hosts and requests

Only these requests exist in the code. `gbm_http.py` has an allowlist, and any other URL raises before a byte is sent.

| Request | Host and path | Body | Evidence |
| ------- | ------------- | ---- | -------- |
| Login | `POST auth.gbm.com/api/v1/session/user` | `{"clientid", "user", "password"}` | claimed |
| Answer the code | `POST auth.gbm.com/api/v1/session/user/challenge` | `{"clientid", "user", "session", "code", "challengeType"}` | claimed |
| Renew | `POST auth.gbm.com/api/v1/session/user/refresh` | `{"ClientId", "RefreshToken"}` (PascalCase) | claimed |
| Contracts | `GET api.gbm.com/v1/contracts` | none | claimed |
| Accounts | `GET api.gbm.com/v2/contracts/{contractId}/accounts` | none | claimed |
| Positions | `POST homebroker-api.gbm.com/GBMP/api/Portfolio/GetPositionSummary` | `{"request": "<account id>"}`, plus `"accountId"` for a non-default account | claimed |
| Orders of one day | `POST homebroker-api.gbm.com/GBMP/api/Operation/GetBlotterOrders` | `{"contractId": "<account id>", "instrumentTypes": [0, 2], "processDate": "YYYY-MM-DDT06:00:00Z"}` | claimed |

- **Renew goes through `auth.gbm.com`.** Renewing against Cognito directly returns a token the API then refuses. The notes say a token from `auth.gbm.com` is the only one the API accepts. Claimed.
- **Headers on every request:** `device-latitude` and `device-longitude`. Without them the service answers 400 before it looks at anything else. They are anti-fraud headers about the device's place. The scripts send the user's own approximate coordinates and never invent them. Claimed.
- **Authorization:** `Authorization: Bearer <access token>` on every request except login, answer and renew.
- **`clientid`** is the public client id of the web app. It is not a secret (it is in the login page's URL). The scripts keep it as a named constant.
- **Client name:** the scripts send `finance-skills/<version>` and no browser identity. Whether the service refuses that is unknown. If it does, the first live run shows it, and a change to the headers needs the user's approval and a line here.
- **Redirects** are never followed, so a token cannot travel to another host.

## Login

1. Login returns `challengeInfo` with `challengeType` `SOFTWARE_TOKEN_MFA`, a temporary `session` and a `user` id, when the account has two-step verification. Claimed.
2. The answer returns `accessToken`, `refreshToken`, `tokenType` and `expiresIn` (3600). Claimed.
3. A refused login returns HTTP 422 `NotAuthorizedException`, not 401. The scripts treat 401, 403 and 422 as a refusal. Claimed.

**How long a token lives.** The notes say the real life is much shorter than the `expiresIn` of 3600 seconds, and that GBM can end a session early (for example when the user signs in on a phone). The scripts therefore trust an access token for **10 minutes** (our choice, not GBM's) and renew before a run when it is older. A 401 during a run is final for that run.

## Accounts

`GET .../accounts` lists the contract's accounts. Each has `legacy_contract_id` (the account id the position and order requests take), `account_id` (a UUID) and `management_type_template`:

| `management_type_template` | Name | What the live reads give |
| -------------------------- | ---- | ------------------------ |
| `trading` | Personal, Asesor: Mexican exchange and the SIC (US shares in pesos) | positions and orders |
| `trading_usa` | Trading USA | positions only; the price is in pesos; no orders |
| `smart_cash`, `wealth` | Smart Cash | positions and cash movements (the cash movements are not read yet) |

The order request answers only for the primary trading account. For any other account it returns an empty list. Claimed.

## Positions

The response groups lines in sections: `mercadosGlobalesSIC`, `mercadoCapitales`, `sociedadesInversionDeuda`, `sociedadesInversionComun`, `mercadoExtranjero`, `efectivo` and `totalPortfolioValue`. Each line has `issueId`, `quantity`, `averagePrice`, `averageCost` (the total cost), `lastPrice`, `marketValue` and others. Each section ends with a line whose `issueId` is `Subtotal`, which the scripts drop. `issueId` joins the issuer and the series with a space, such as `AMD *` or `FMTY 14`. Claimed.

## Orders

The request takes one day. A `fromDate` and `toDate` are accepted and ignored, so a range is one request per day. The day starts at 06:00 UTC, which is midnight in Mexico City (a fixed UTC-6; Mexico has no daylight saving time since 2022). The response has `ordersList`. Fields the scripts read: `sobId` (the order's id), `issueId`, `bitBuy` (true is a buy), `assignedQuantity`, `averagePrice`, `commision` (sic), `iva`, `processDate`, `gbmIntProcessStatus` (7 is filled, 5 is cancelled) and `instrumentType` (0 Mexican exchange, 2 SIC). Claimed. The time zone of the answer's `processDate` is not known: `diff_holdings.py` reads its date and time as Mexico City time, so check one order against the broker's own screen before trusting the comparison near a journal entry's time.

The scripts keep `sobId` as the order's id and drop `accountId` and every other identifier. The commission's rate is **not** in the response: the scripts compute it as `commision / (assignedQuantity × averagePrice)`.

## Our limits

GBM publishes no limits. The scripts keep a small budget of their own, recorded here because it is our choice and not GBM's:

| Limit | Value | Lowered by |
| ----- | ----- | ---------- |
| Requests a minute | 10 | `GBM_MAX_PER_MINUTE` |
| Requests a day (rolling 24 hours) | 200 | `GBM_MAX_PER_DAY` |
| Days of orders read in one run | 31 | `GBM_MAX_DAYS_PER_RUN` |
| Pause between two requests | random, 3 to 9 seconds (1 to 3 before the first) | not changed |

A variable can only lower a limit. A value under 1 is refused. A 429 answer, or a refusal, blocks the ledger until the time the service names, or 15 minutes, and the run stops.

## Session storage

The session (tokens, their times and the device coordinates; never the password, the code or the email) is kept by the first of these that works:

| System | Store | Needs |
| ------ | ----- | ----- |
| Windows | `~/.finance/.credentials/gbm-session.bin`, encrypted with Windows DPAPI for the user's account | nothing |
| Linux with a desktop keyring | the Secret Service, through the `secret-tool` command | `libsecret-tools` and a running keyring (GNOME Keyring, KWallet) |
| Linux without one, or another system | `~/.finance/.credentials/gbm-session.json`, mode `0600` in a `0700` folder | the user's typed `yes`: the file is not encrypted |

When `secret-tool` is missing, the login stops before it asks for a password and prints the install command for the system. It never installs anything and never runs `sudo`. The commands are, by system:

```bash
sudo apt install libsecret-tools   # Debian, Ubuntu
sudo dnf install libsecret         # Fedora
sudo pacman -S libsecret           # Arch
```

The package names are from memory, not checked on this machine. A login with the tool present and no running keyring service stops and says so.

`~/.finance/.env` may hold `GBM_EMAIL`, `GBM_DEVICE_LATITUDE` and `GBM_DEVICE_LONGITUDE`. A variable already in the environment wins over the file. The password and the code are never read from either.
