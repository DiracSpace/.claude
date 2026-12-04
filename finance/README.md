# Finance plugin

A set of small skills that help you decide what to do with your portfolio, a step at a time. Each visit starts from what the files in `~/.finance/` show, so you can come back any day or month and get the next step, not a lecture.

This is guidance, not financial advice. The skills never say "buy" or "sell", they say what **your own rules** show and what to look at. They never place an order: you make every trade yourself in GBM+. The projection is a model with stated assumptions, not a forecast.

## The idea in one picture

You ask for the next step. The guide reads your store, finds where you are, and gives **one** step. You do it (or not), and the result goes back into the store.

```mermaid
flowchart LR
    You([You]) -->|"/finance:finance-next-step"| Guide["Guide<br/>reads the store,<br/>gives ONE step"]
    Guide -->|"names one skill"| Skill["The skill for that step<br/>(research, plan, sync...)"]
    Skill -->|"writes"| Store[("~/.finance/<br/>profile, journal, research,<br/>projection, PLAN, orders")]
    Store -->|"state of the files"| Guide
    Skill -->|"you decide and act in GBM+"| Broker[["GBM+<br/>(you, by hand)"]]
    Broker -->|"sync or statement"| Skill
    Guide -.->|"checks a planned buy<br/>against YOUR limits"| You
```

## How a portfolio moves through it

```mermaid
flowchart TD
    A["1. Goal<br/>finance-define-goal<br/>capital, objective, horizon,<br/>loss you can bear"] --> B
    B["2. Holdings of record<br/>finance-import-holdings (statement)<br/>or finance-sync-holdings (live)<br/>then finance-checkpoint"] --> C
    C["3. Candidates<br/>finance-pick-candidates<br/>(at most six)"] --> D
    D["4. Research each one<br/>finance-research-candidate<br/>pass / watch / avoid<br/>finance-register-source: issuer's own documents<br/>finance-scan-events: world context<br/>finance-fetch-rates: FIX, CETES, TIIE"] --> E
    E["5. Range of outcomes<br/>finance-project-growth<br/>3-month chance of gain and of -10%"] --> F
    F["6. One-page plan<br/>finance-write-plan<br/>amounts, tranches, exit levels, review dates"] --> G
    G(["You act in GBM+"]) --> H
    H["7. Record the month<br/>finance-checkpoint<br/>immutable journal entry"] --> I
    I{"Next review date<br/>or new money?"} -->|"review date passed"| B
    I -->|"new money, nowhere to go"| C
    I -->|"nothing to do"| J(["Wait. The guide says when."])
```

## What you do each day, month and quarter

| When | What | Skill |
| ---- | ---- | ----- |
| Any day you are unsure | Ask for the next step, or "what you want to buy" to check it | `finance-next-step` |
| Before a purchase | See whether it fits your limits, whole units and commission included | `finance-next-step <ticker, units, price>` |
| Each month | Compare the account with your journal, explain differences with the orders, record the month | `finance-sync-holdings`, `finance-fetch-orders`, `finance-checkpoint` |
| When a report is over 30 days old, or a holding has none | Read about that holding again | `finance-research-candidate` |
| When money arrives | Check the planned buy, then record it | `finance-next-step`, `finance-checkpoint` |
| When your goal changes | Re-state it | `finance-define-goal` |

Nothing is required. You can stop at any step.

## Key findings built into the skills

- **One step per visit.** Where you are, the step, why (with a number from your store), one tip, and how you will know it is done.
- **Your files decide the state, not memory of earlier chats.** If `NEXT.md` and the journal disagree, the journal and plan win.
- **Limits come from your objective.** Largest position: 20% (swing), 15% (short-term growth), 10% a stock or 25% a broad ETF (long-term). Risk tolerance scales it by 0.5, 1.0 or 1.25. A candidate with live event risk gets half.
- **Never fewer than three positions** (or one broad ETF), and cash is kept as a position.
- **An `avoid` verdict is never allocated.** A `watch` verdict only if you ask.
- **A stop is a level where you decide again,** not an order.
- **Check before, check after.** Before a buy: does it fit, and whole units, live price and commission (0.25% on the GBM+ order seen so far). After: your figures against the step's, shown as differences, never as mistakes.
- **A statement older than 2 days is only your holdings on its date.** The import asks what changed since.

## Reading your GBM+ account live

`finance-connect-broker`, `finance-fetch-orders` and `finance-sync-holdings` read the account so you do not retype positions.

```mermaid
flowchart LR
    U([You, in your own terminal]) -->|"password + authenticator code<br/>typed, never in the chat"| L["gbm_login.py"]
    L -->|"tokens only"| V[("Session store<br/>Windows DPAPI<br/>Linux keyring<br/>or a file you agreed to")]
    V --> R["Read-only client<br/>allowlist of 4 reads<br/>10/min, 200/day<br/>random pauses"]
    R --> P["finance-sync-holdings<br/>dry run: live vs journal"]
    R --> O["finance-fetch-orders<br/>fills, commission, VAT<br/>cached per day"]
    O --> P
    P -->|"--apply, after you confirm"| I["finance-import-holdings<br/>then finance-checkpoint"]
```

What to know before you trust it:

- GBM's API is **unofficial and undocumented**. It can change without notice, and GBM's terms may forbid automated access. Use it at your own risk.
- Every endpoint, header and field in [`guidelines/gbm-api.md`](./guidelines/gbm-api.md) is marked **claimed** until you check it against your own browser's network tab. Nothing has run against GBM yet.
- Requests are small and slow on purpose: 10 a minute, 200 a day, 31 days of orders a run. A refusal is never retried.
- No password, code or token reaches the chat, a log or the store. No account or contract id is saved.
- Setup, requirements and the login command are in the [root README](../README.md#reading-gbm-live).

## Where things live

| File in `~/.finance/` | What it holds | Written by |
| --------------------- | ------------- | ---------- |
| `profile.md` | your goal, horizon, loss limit | `finance-define-goal` |
| `candidates.md`, `research/{TICKER}.md` | what you consider, and one report each | `finance-pick-candidates`, `finance-research-candidate` |
| `projection.json`, `PLAN.md` | the 3-month range, the one-page plan | `finance-project-growth`, `finance-write-plan` |
| `journal/{timestamp}.md` | one immutable entry per checkpoint: the holdings of record | `finance-checkpoint` |
| `orders.json` | filled orders with commission and VAT | `finance-fetch-orders` |
| `rates.json`, `events.json`, `sources.json` | official rates, world context, issuer documents | `finance-fetch-rates`, `finance-scan-events`, `finance-register-source` |
| `NEXT.md` | where the guide has you, and the road after it | `finance-next-step` |

The full table and the rules are in [`guidelines/store.md`](./guidelines/store.md). The store holds personal figures: never copy it into a repository.
