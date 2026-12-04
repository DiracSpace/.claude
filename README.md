# .claude

Personal Claude Code configuration: skills, rules and the Python scripts behind them.

## Setup

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs the Python version pinned in `.python-version` on demand.

```bash
git clone git@github.com:DiracSpace/.claude.git ~/.claude
cd ~/.claude
uv sync
```

## Adding a skill

Create `skills/<skill-name>/SKILL.md`. A Python script the skill needs sits beside it and runs with `uv run skills/<skill-name>/<script>.py`; add dependencies to the project with `uv add <pkg>`.

## Development

```bash
uv run ruff check --fix   # lint
uv run ruff format        # format
uv run ty check           # type-check
uv run pytest             # test (includes the dotnet plugin)
```

Dependencies resolve to releases at least seven days old (`exclude-newer` in `pyproject.toml`).

## Plugins

`.claude-plugin/marketplace.json` is the plugin marketplace manifest.

| Plugin   | Skills                                                          |
| -------- | --------------------------------------------------------------- |
| `dotnet` | `cpm-setup`, `dotnet-analysis-setup`, `dotnet-analysis-fix`     |
| `finance` | `finance-define-goal`, `finance-pick-candidates`, `finance-research-candidate`, `finance-project-growth`, `finance-write-plan`, `finance-checkpoint`, `finance-import-holdings`, `finance-fetch-rates`, `finance-scan-events`, `finance-register-source`, `finance-connect-broker`, `finance-fetch-orders`, `finance-sync-holdings`, `finance-next-step` |

```claude
/plugin marketplace add DiracSpace/.claude
/plugin install dotnet@diracspace
/plugin install finance@diracspace
```

## Updating the dotnet plugin

`dotnet/` is copied from a source plugin with brand names replaced. Do not edit it by hand. In this repository run:

```claude
/skills-update <path-to-source-plugin> [skill-name]
```

It dry-runs, reports added, changed and removed files, and writes only after you approve. The scrub rules live in `build_scrub_rules` in `.claude/skills/skills-update/sync_skills.py`.

### Differences from the source plugin

The scrub renames what the skills generate, so a repository set up by the source plugin is not recognised by `dotnet-analysis-setup`:

| Source                                      | `dotnet` plugin                      |
| ------------------------------------------- | ------------------------------------ |
| `EdGraph.CodeAnalysis.props`                | `CodeAnalysis.props`                 |
| `edgraph-code-analysis` markers             | `code-analysis` markers              |
| `EdGraphAnalysisLevel`, `EdGraphCodeAnalysisDisabled`, `EdGraphNoWarnGeneratedFunctionsObsolete` | `CodeAnalysisLevel`, `CodeAnalysisDisabled`, `NoWarnGeneratedFunctionsObsolete` |

Before running the skill on such a repository, rename those names by hand, or the next apply adds a second props file and a second managed block.

## Finance plugin

A loop of small skills that reviews a portfolio and ends with a one-page plan. Data lives in `~/.finance/`, outside this repository.

```claude
/finance:finance-define-goal
/finance:finance-pick-candidates
/finance:finance-research-candidate <ticker>
/finance:finance-project-growth
/finance:finance-write-plan
/finance:finance-checkpoint
/finance:finance-import-holdings <file>
/finance:finance-fetch-rates [series]
/finance:finance-connect-broker [--status]
/finance:finance-fetch-orders [--since YYYY-MM-DD] [--until YYYY-MM-DD]
/finance:finance-sync-holdings [--apply] [--account trading | usa]
/finance:finance-scan-events <topics> [regions]
/finance:finance-register-source <ticker> [site] [file]
/finance:finance-next-step [more | what you did | what you want to buy]
```

### Reading GBM+ live

`finance-connect-broker`, `finance-fetch-orders` and `finance-sync-holdings` read the account through GBM's own web API. It is unofficial and undocumented, so it can change without notice, and GBM's terms may forbid automated access: use it at your own risk. The skills only read, never place an order, and keep to small requests with random pauses: 10 a minute, 200 a day and 31 days of orders a run at most.

Requirements:

- [`uv`](https://docs.astral.sh/uv/). The scripts declare `httpx` inline.
- A place to keep the session. Windows uses the built-in DPAPI. Linux uses the system keyring through `secret-tool`: install it with `sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora) or `sudo pacman -S libsecret` (Arch). Without a keyring service the login can keep a plain file, and only after you type `yes`.
- Your approximate latitude and longitude, which GBM's web app sends. Put them with your email in the environment or in `~/.finance/.env`: `GBM_EMAIL`, `GBM_DEVICE_LATITUDE`, `GBM_DEVICE_LONGITUDE`. The password and the authenticator code are always typed, never read from a file.

Log in once from your own terminal, so the secrets never reach the chat:

```bash
! uv run --script finance/scripts/gbm_login.py
```

Facts about the API are marked unverified in `finance/guidelines/gbm-api.md` until you check them against your own browser's network tab.

`finance-next-step` is the guide to start with each month. It reads the store, gives one next step in plain words, checks a planned purchase against your own limits and keeps its place in `~/.finance/NEXT.md`. Each other skill offers the next one when it finishes. The projection is a model with stated assumptions, not a forecast, and the skills never place orders. This is not personal financial advice.
