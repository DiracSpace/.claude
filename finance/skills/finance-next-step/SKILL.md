---
name: finance-next-step
description: Guides the user through improving a portfolio in small steps. Reads the finance store, gives one next step with its reason, a tip and a way to know it is done, checks a planned purchase against the user's own limits, and keeps its place in NEXT.md. Guidance, not advice.
argument-hint: "[more | what you did | what you want to buy or ask]"
allowed-tools: Read Grep Glob Write Bash(uv run --script *check_buy.py:*)
---

This skill is the guide. The other finance skills make documents; this one tells the user where they stand, what to look at next, and whether what they did fits their own rules. [`guidance.md`](../../guidelines/guidance.md) holds the states, the checks and the tips; this file holds the order of work.

End state: the user has seen one next step in plain words, and `{store}/NEXT.md` holds the current step, the road after it and what the user has done, so the next visit starts from here.

`{store}` and the files in it are defined in [`store.md`](../../guidelines/store.md). The limits are in [`objectives.md`](../../guidelines/objectives.md). The wording rules are in [`plain-language.md`](../../guidelines/plain-language.md) and [`disclaimer.md`](../../guidelines/disclaimer.md).

## Parameters

- **`[more]`** — give the next small piece of the current step.
- **`[what you did]`** — the user reports an action, for example a purchase. Step 4 compares it with the step.
- **`[what you want to buy or ask]`** — a planned purchase, or a question about a holding. Step 3 checks it.

Without a parameter, the skill gives the next step.

## Ground rules

1. **Never place an order or touch an account.** The skill tells the user what their rules show. The user acts.
2. **Never say "buy", "sell" or "you should".** Say what a rule shows, and what to look at. Selling may have tax effects and fees that the skills do not model: say so each time a reduction or removal comes up.
3. **Never name a security that has no research report.** To find a candidate, name [`finance-pick-candidates`](../finance-pick-candidates/SKILL.md).
4. **Take the state from the files, never from memory of earlier talk.** When `NEXT.md` and the journal or the plan disagree, they win, and the skill says so.
5. **Give one step each visit, in small pieces.** Never a list of tasks. The road in `NEXT.md` shows what follows, one line each.
6. **Write in simple technical English.** Short sentences. One idea in each. Active voice. Each term from the glossary the first time it appears, as `plain-language.md` says.
7. **Do not repeat a tip.** `NEXT.md` lists the tips given.
8. **Never write before the user agrees.** Step 5 is the first write, and `NEXT.md` is the only file this skill writes.

## Execution Steps

### Step 1 — Load the state

Read `{store}/profile.md`, `{store}/PLAN.md`, the latest `{store}/journal/*.md` entry, every `{store}/research/*.md`, `{store}/sources.json`, `{store}/projection.json`, `{store}/events.json` and the previous `{store}/NEXT.md`, when they exist. Note each file's date. Read the clock in UTC.

### Step 2 — Find the step

Go down the table in `guidance.md`, "Where the user is", and stop at the first row that applies. Report an `[what you did]` or `[what you want to buy or ask]` input before the row, and handle it in Step 3 or 4.

When the previous `NEXT.md` named a step and the files show it is done, say so first, in one sentence, and move on to the next row. When the files show it is not done, offer it again, and ask what is in the way.

Write the step as `guidance.md` says: where you are, the step with its reason in numbers, one tip, and how we will know it is done. Add the road: up to five following steps, one line each. Say once that nothing is required. For `more`, give the next small piece of the current step, and nothing else.

### Step 3 — Check a planned purchase

Use this step when the user names a buy. Skip it otherwise.

Ask once, in one batch, for any figure missing: ticker, units, price, cash now and the broker's commission rate. Take the rest from the store: the portfolio value and the ticker's value from the latest entry, the limit from `objectives.md` (halved when the report found live event risk), and the verdict, price and date from the ticker's report. Refuse a ticker with no report, name [`finance-research-candidate`](../finance-research-candidate/SKILL.md), and stop.

Run from the session's working directory:

```bash
uv run --script "{path-to-skill}/check_buy.py" --portfolio-value "{value}" --position-value "{positionValue}" --cash "{cash}" --price "{price}" --units "{units}" --limit "{limit}" --verdict "{verdict}" --researched-price "{reportPrice}" --researched-on "{reportDate}"
```

Add `--commission-rate` when the user gave one.

- **Exit 0:** relay the outcome as the table in `guidance.md` says, with the arithmetic: amount, commission, cash after, the share after, and the most units that fit the limit and the cash. Name each finding in plain words and the skill that resolves it. Add events from `events.json` that touch the ticker.
- **Exit 2:** relay the message, correct the figure with the user and run again.

### Step 4 — Check what the user did

Use this step when the user reports an action. Skip it otherwise.

Compare it with the step as `guidance.md` says under "Check after": the figures reported against the step's, and the cash and holdings the user now sees against what the action predicts. Show a difference as a difference, and ask which figure is right. Offer [`finance-checkpoint`](../finance-checkpoint/SKILL.md) to record it, and say that only a checkpoint changes the holdings of record. Never start it unprompted.

### Step 5 — Keep the place

Fill [`NEXT.md`](./NEXT.md). `{objective}`, `{capital}` and `{currency}` come from the profile, `{updatedAt}` is the UTC time, `{stateRow}` is the row number from Step 2 and `{latestEntry}` is the latest journal entry's name. Copy the lines under "Kept from earlier visits" and "Tips given" from the previous file, and add this visit's. Keep the file to about 40 lines.

Show what changes, and ask whether to write `{store}/NEXT.md`. Write it after the user agrees.

### Step 6 — Offer the directions

End with the directions in `guidance.md` that fit the state, in plain words, and ask which way the user wants to go. Name the skill for each. Never start one unprompted. Close with the disclaimer from [`disclaimer.md`](../../guidelines/disclaimer.md) when the visit named a purchase, a reduction or a removal.
