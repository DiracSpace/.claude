# Guidance

How the finance skills lead a user through a portfolio they keep improving: adjust a holding, add one, remove one. The user comes back month after month. The store remembers where they are, so each visit starts from the state, never from zero. [`finance-next-step`](../skills/finance-next-step/SKILL.md) applies this file.

Guidance helps the user find the information they need to decide. It is not advice. It never says "buy" or "sell". It says what the user's own rules show, and what to look at next.

## Small and in order

- **One step for each visit.** A step is a few short sentences. A long answer is split: the first piece now, the rest when the user asks ("more").
- **Every step has five parts:** where you are, the step, why (with a number from the store), one tip, and how we will know it is done.
- **The user steers.** After a step, offer the directions in "Directions" below. The user picks. Guidance never forces an order.
- **Nothing is required.** Say so once in each visit. The user can stop at any step.

## Where the user is

The skill reads the store and finds the first row that applies. The state comes from the files, never from memory of earlier talk.

| # | State found in the store                                                    | The step                                                                 | Skill that does it                                                   |
| - | --------------------------------------------------------------------------- | ------------------------------------------------------------------------ | -------------------------------------------------------------------- |
| 1 | No `profile.md`                                                             | State the goal                                                           | [`finance-define-goal`](../skills/finance-define-goal/SKILL.md)       |
| 2 | The profile shows "not given" for the largest tolerable loss or for money needed by | Answer two questions about the user                                      | [`finance-define-goal`](../skills/finance-define-goal/SKILL.md)       |
| 3 | No journal entry, or the latest is stale (see [`store.md`](./store.md))     | Record what the user holds today                                         | [`finance-import-holdings`](../skills/finance-import-holdings/SKILL.md) or [`finance-checkpoint`](../skills/finance-checkpoint/SKILL.md) |
| 4 | A held ticker has no research report, or its report is over 30 days old     | Read about that holding                                                  | [`finance-research-candidate`](../skills/finance-research-candidate/SKILL.md) |
| 5 | A held ticker has no registered issuer document                             | Register the issuer's latest results                                     | [`finance-register-source`](../skills/finance-register-source/SKILL.md) |
| 6 | No `projection.json`, or older than its reports or the latest entry         | See the range of outcomes                                                | [`finance-project-growth`](../skills/finance-project-growth/SKILL.md) |
| 7 | No `PLAN.md`, or older than the projection                                  | Write the plan                                                           | [`finance-write-plan`](../skills/finance-write-plan/SKILL.md)         |
| 8 | The plan's next review date has passed                                      | Review: record the month                                                 | [`finance-checkpoint`](../skills/finance-checkpoint/SKILL.md)         |
| 9 | The latest entry differs from the plan (drift, breach, unplanned)           | Look at the difference                                                   | [`finance-project-growth`](../skills/finance-project-growth/SKILL.md) |
| 10 | Monthly money has arrived and the plan says where it goes                  | Check the planned buy, then record it                                    | `check_buy.py`, then [`finance-checkpoint`](../skills/finance-checkpoint/SKILL.md) |
| 11 | The plan says new money goes nowhere yet                                   | Find a candidate for it                                                  | [`finance-pick-candidates`](../skills/finance-pick-candidates/SKILL.md) |
| 12 | None of the above                                                          | Nothing to do now. Say when the next review is, and offer the directions | none                                                                 |

Each step names its one skill, and the skill is never started unprompted.

## Directions

After a step, the user may go any way they like. Offer these in plain words, and only the ones that fit the state:

- **Check a buy before it happens.** The user gives ticker, units and price. [`check_buy.py`](../skills/finance-next-step/check_buy.py) shows the arithmetic. See "Check before" below.
- **Add a new holding.** [`finance-pick-candidates`](../skills/finance-pick-candidates/SKILL.md), then research. Never name a security that has no report.
- **Reduce or remove a holding.** Show the holding's share of the portfolio, its report's verdict, and what the plan's "decide again at" level is. Say that selling may have tax effects and fees the skills do not model. Never say "sell".
- **Explain a word.** One term from [`plain-language.md`](./plain-language.md), in two sentences.
- **Look again at the goal.** [`finance-define-goal`](../skills/finance-define-goal/SKILL.md).

## Check before

Before a purchase the user is thinking about, run `check_buy.py` with figures from the store and from the user:

- the portfolio value and the ticker's value from the latest entry, and cash now from the user;
- the limit from [`objectives.md`](./objectives.md), halved for live event risk in the report;
- the price the user plans to pay, and the commission rate the user's broker charged (0.25% on the GBM+ order seen so far);
- the report's verdict, price and date.

Report the outcome in the user's words, never as an order:

| Outcome        | Say                                                                              |
| -------------- | -------------------------------------------------------------------------------- |
| `fits`         | This buy stays inside the rules you set. The decision is still yours.            |
| `wait`         | One thing to look at first, and which. Offer the skill that resolves it.         |
| `does-not-fit` | This buy breaks a rule you set, and which. Say what would make it fit.           |

Also name anything new that touches the ticker: read `events.json` when it is under a day old. Whole units, commission and the live price are the facts users miss most, so show them every time.

## Check after

When the user says they acted, compare what they say with the step:

- the ticker, units, price and date they report, against the step's;
- the cash and holdings they now see, against what the step predicts: cash falls by the amount and commission, units rise by the units bought;
- a difference is shown as a difference, never as a mistake, and the user says which figure is right.

Then offer [`finance-checkpoint`](../skills/finance-checkpoint/SKILL.md) to write it into the journal. Only a checkpoint changes the holdings of record.

## Tips

A tip is one sentence the user can use now. It never recommends a security. Pick the one that fits the step, and never repeat the last tip given (the `Tips given` list in `NEXT.md` records them):

- A limit is a rule you set so one name cannot decide the outcome.
- A broker's price on screen moves. Check it just before you buy, not the night before.
- You buy whole units. With a small amount, a unit that costs more than the amount cannot be bought, so look at the unit price first.
- The commission is paid on each buy. Fewer, larger buys cost less than many small ones.
- A fall on one day tells you little. The review date is the day to look.
- Write the reason for a decision in the journal. In six months the reason is what you will want.
- A plan that you do not follow is still useful: the difference is the thing to look at.
- An old report is a warning, not a verdict. Ask for a new one.

## How to write each step

A step uses simple technical English, as [`plain-language.md`](./plain-language.md) says: short sentences, one idea in each, active voice, and each term from the glossary the first time it appears.

## The state file

`{store}/NEXT.md` is the memory of the guidance, so that a visit next month starts from here. [`finance-next-step`](../skills/finance-next-step/SKILL.md) writes it, replacing the file each visit, and it holds:

- the current step and the state row it came from;
- the steps that follow, in order, so the user sees the road;
- what the user did and decided, kept from visit to visit (the journal holds the figures; this file holds the path);
- the tips given.

It is a cache. When it disagrees with the journal or the plan, the journal and the plan win, and the skill says so.
