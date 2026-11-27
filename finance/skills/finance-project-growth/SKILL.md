---
name: finance-project-growth
description: Allocates the profile's capital across researched candidates, then runs a seeded Monte Carlo model for a 3-month range per position and for the portfolio, with the chance of a gain and of a loss of 10% or more. Writes projection.json. A model, not a forecast.
argument-hint: "[correlation]"
allowed-tools: Read Grep Glob Bash(uv run --no-project *project_growth.py:*)
---

This skill turns the research into numbers. The user confirms an allocation, and [`project_growth.py`](./project_growth.py) simulates the outcomes. The script owns the mathematics; this file owns the allocation and what to relay.

End state: `{store}/projection-input.json` holds the confirmed scenario, `{store}/projection.json` holds its result, and the user has seen the range and the worst case.

`{store}` and the files in it are defined in [`store.md`](../../guidelines/store.md). The allocation limits are in [`objectives.md`](../../guidelines/objectives.md). The wording of results follows [`disclaimer.md`](../../guidelines/disclaimer.md).

## Parameters

- **`[correlation]`** — the pairwise correlation between positions, from 0 to 1. Defaults to 0.5. Refuse a value outside the range.

## Ground rules

1. **Never place an order or touch an account.** The finance skills only write files in `{store}`.
2. **Never allocate to a candidate whose verdict is `avoid`.** A `watch` candidate joins only when the user asks.
3. **Never write before the user confirms the allocation.** Step 3 is the first write.
4. **Never present a result as a forecast.** Follow the language rules in `disclaimer.md`, and report the loss figures beside the gains.
5. **Use only figures the research holds.** A candidate whose report lacks a model input waits until the research has it.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md`, the latest `{store}/journal/*.md` entry and every `{store}/research/*.md`. Stop when the profile is missing, and name [`finance-define-goal`](../finance-define-goal/SKILL.md). Stop when no report exists, and name [`finance-research-candidate`](../finance-research-candidate/SKILL.md).

List each report's ticker, verdict and as-of date. Report a report older than 30 days as stale.

### Step 2 — Propose the allocation

Include the candidates with verdict `pass`. Stop and say so when none has it, and offer [`finance-pick-candidates`](../finance-pick-candidates/SKILL.md).

Set each weight from the profile's capital and `objectives.md`:

- no weight above the largest position for the objective, scaled by the risk tolerance, and halved for a candidate whose report found live event risk;
- at least three positions, or one broad ETF;
- weights sum to at most 1, and the remainder is cash.

Present the table: ticker, weight, amount, price with its currency, volatility, annual return assumed. Name each candidate whose price currency differs from the profile's: the model takes every return in the profile's currency and excludes exchange-rate movement. Ask the user to confirm or change the allocation.

### Step 3 — Write the scenario

Write `{store}/projection-input.json` in the format the module docstring of `project_growth.py` documents. Use the profile's capital and currency, the confirmed weights, each report's model inputs, and `[correlation]` when given.

### Step 4 — Run the model

Run from the session's working directory:

```bash
uv run --no-project "{path-to-skill}/project_growth.py" --input "{store}/projection-input.json" --output "{store}/projection.json"
```

- **Exit 0:** continue to Step 5.
- **Exit 2:** the scenario is invalid. Relay the message, correct the input with the user, and run again.

### Step 5 — Relay the result

Open with three or four sentences in plain words, as [`plain-language.md`](../../guidelines/plain-language.md) says: what the model did, that it is not a prediction of a gain, the bad case in the profile's currency, and that nothing is required.

Then report one table per position and one for the portfolio: the 5th, median and 95th percentile value, the probability of a gain and the probability of a loss of 10% or more. Read the columns once in everyday words: the 5th percentile is the bad case, the median the middle result, the 95th the good case, and a probability counts runs out of 100. State the assumptions that produced them: window, correlation, each return and volatility, and the exclusion of exchange-rate movement when Step 2 named a candidate in another currency.

Name the largest loss the 5th percentile shows. Compare the median with the profile's target, and say when the target lies above the 95th percentile.

### Step 6 — Hand off

Offer [`finance-write-plan`](../finance-write-plan/SKILL.md). Never start it unprompted.
