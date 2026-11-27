---
name: finance-define-goal
description: Interviews the user for capital, objective (swing, long-term, short-term growth), horizon, target return, risk tolerance and holdings, then writes profile.md in the finance store and flags a target that is a stretch. First skill of the finance loop.
---

This skill records what the user wants and has. Every later finance skill reads the result, so no skill asks for these figures again. The horizon and target are planning inputs for the calculations; they do not have to match the real situation.

End state: `{store}/profile.md` holds the confirmed goal, and the user has been told whether the target is a stretch for the objective.

`{store}` and the files in it are defined in [`store.md`](../../guidelines/store.md). The objectives and their defaults are in [`objectives.md`](../../guidelines/objectives.md).

## Ground rules

1. **Never place an order or touch an account.** The finance skills only write files in `{store}`.
2. **Never write before the user confirms the summary.** Step 4 is the first write.
3. **Never invent a figure.** An answer the user does not give stays blank and is reported as blank.
4. **Never advise in this skill.** Record, check the target against the objective, and stop. Choosing assets is the next skill's work.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md` and the latest `{store}/journal/*.md` entry, when they exist.

- **No profile:** continue to Step 2 with every question open.
- **A profile exists:** show it, then ask only what changed. Keep every answer the user does not change.

### Step 2 — Interview

Ask for every missing field in one batch. Use `AskUserQuestion` for the fields with fixed choices, and plain questions for the rest.

| Field                   | Answer                                                                               |
| ----------------------- | ------------------------------------------------------------------------------------ |
| Capital and currency    | The amount available to invest, and its currency                                     |
| Objective               | `swing`, `long-term` or `short-term-growth`, as defined in `objectives.md`           |
| Horizon                 | Months the user wants to invest to reach the target                                  |
| Target return           | The gain, in percent, the user hopes for over the horizon                            |
| Risk tolerance          | `low`, `medium` or `high`                                                            |
| Largest tolerable loss  | The drop the user can accept without selling in panic, in percent or in currency. Convert a currency amount to a percent of the portfolio's value that day, and keep both |
| Money needed by         | The date the user may need the money, or "not needed within the horizon". Ask whether the money can be lost without hardship |
| Markets                 | `US`, `MX` (BMV, Fibras), or both                                                    |
| Holdings                | Each position held now: ticker, quantity, cost per unit. `None` is an answer. Offer [`finance-import-holdings`](../finance-import-holdings/SKILL.md) when the user has a statement |

Record an override when the user changes a default from `objectives.md`.

### Step 3 — Check the target

Compare the target return against the objective with the table in `objectives.md`, under "Reality check on the target". Scale the target to a 3-month figure when the horizon is longer.

- **Within the table:** write "Within the usual range for the objective."
- **Above the table:** write that the target is a stretch, and which risk would have to rise to reach it.

### Step 4 — Confirm and write

Present the profile as it will be written. Fill [`PROFILE.md`](./PROFILE.md): `{updatedAt}` is the UTC time, and each guidance comment is replaced by content or the section is dropped.

Ask whether to write it. When a profile exists, show what changes first. Write `{store}/profile.md` only after the user agrees.

### Step 5 — Hand off

Report the path written. Offer [`finance-pick-candidates`](../finance-pick-candidates/SKILL.md) as the next skill. Never start it unprompted.
