# Examples — finance-next-step

`/finance:finance-next-step [say]`

`[say]` is free text: what you did, or what you want to know. Without it you get the next step. The skill writes only `NEXT.md`, and only after you agree.

| Invocation                                                      | Effect                                                              |
| --------------------------------------------------------------- | ------------------------------------------------------------------- |
| `/finance:finance-next-step`                                    | Reads the store and gives the one next step                         |
| `/finance:finance-next-step more`                               | Gives the next small piece of the current step                      |
| `/finance:finance-next-step "I want to buy 3 of X at 85.10"`    | Checks that buy against your limits and shows the arithmetic        |
| `/finance:finance-next-step "I bought 3 of X at 85.10 today"`   | Compares what you did with the step, then offers a checkpoint       |
| `/finance:finance-next-step "should I drop Y?"`                 | Shows Y's share, verdict and "decide again at" level; no advice     |

**Refuses:** to tell you to buy or sell; to place an order; to name a security that has no research report.
