---
name: finance-checkpoint
description: Records the portfolio as an immutable, timestamped finance journal entry: trades since the last entry, positions and cash, drift from the plan, breached exit levels, decisions, open questions and the next review date.
argument-hint: "[note]"
---

This skill keeps the journal. The journal is the user's record of what they actually did, which differs from what the plan said. Every other finance skill reads its latest entry.

End state: a new `{store}/journal/{timestamp}.md` entry, and a report naming what moved away from the plan.

`{store}`, the journal rules and the "holdings of record" rule are in [`store.md`](../../guidelines/store.md). Exit levels and review cadence are in [`objectives.md`](../../guidelines/objectives.md).

## Parameters

- **`[note]`** — a sentence the user wants recorded as a decision or a question. Optional.

## Ground rules

1. **Never place an order or touch an account.** The journal records what the user did.
2. **Never edit or delete an entry.** A correction is a new entry that says what it corrects.
3. **Record only what the user reports or a source shows.** A price is the user's, or a source's with its date; never a guess.
4. **Never write before the user confirms the draft.** Step 5 is the first write.
5. **Carry open questions forward.** Drop one only when this session resolved it, and say how under Decisions.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md`, `{store}/PLAN.md` and the latest `{store}/journal/*.md` entry, when they exist. The holdings of record are the latest entry's Positions table, otherwise the profile's holdings.

### Step 2 — Collect what changed

[`finance-import-holdings`](../finance-import-holdings/SKILL.md) can invoke this skill with a position snapshot. A snapshot is the positions on its date. Trades the caller passes with it happened after that date: apply them on top in Step 3, and ask only for what the caller did not pass. Record the snapshot's note as a decision.

Ask for everything since the last entry, in one batch:

- each trade: ticker, buy or sell, quantity, price, date;
- cash now, and the current price of each position, or permission to look them up;
- decisions made, and questions still open;
- the next review date; propose the cadence from `objectives.md` when the user has none.

Add `[note]` when given. Look up a price on the web only with the user's permission, and record its source and date.

### Step 3 — Compute the positions

Apply the trades to the holdings of record, or, when a snapshot was passed, to the snapshot's positions. For each position work out quantity, average cost, last price, value and share of the portfolio. Cash is a row.

### Step 4 — Compare with the plan

Skip this step when `PLAN.md` does not exist.

Report each of these that applies:

- **Drift:** a position's share differs from its planned weight by more than 5 percentage points.
- **Breach:** a last price is at or below the position's exit level in `PLAN.md`.
- **Due:** the review date in the latest entry has passed.
- **Unplanned:** a position that `PLAN.md` does not hold.

### Step 5 — Confirm and write

Read the clock in UTC as `store.md` says, and list `journal/` to confirm the name is free. Fill [`ENTRY.md`](./ENTRY.md): `{objective}` and `{currency}` come from the profile, `{entryAt}` is the UTC time of the write, and `{nextReview}` is the date from Step 2. Keep it to about 250 words, replace each guidance comment with content, and drop an empty section.

Show the draft and ask whether to write it. Write `{store}/journal/{timestamp}.md` after the user agrees.

### Step 6 — Report

Report the path written and each Step 4 finding. For each, name the next skill:

| Finding                           | Offer                                                                              |
| --------------------------------- | ---------------------------------------------------------------------------------- |
| Drift, breach or unplanned        | [`finance-project-growth`](../finance-project-growth/SKILL.md) to rebuild the range |
| Due, or a stale research report   | [`finance-research-candidate`](../finance-research-candidate/SKILL.md) for each ticker |
| A new goal, capital or objective  | [`finance-define-goal`](../finance-define-goal/SKILL.md)                           |

Never start a skill unprompted.
