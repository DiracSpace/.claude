# Examples — finance-project-growth

`/finance:finance-project-growth [correlation]`

`[correlation]` is a number from 0 to 1. Leave it out for 0.5. You confirm the allocation before anything is written or run.

| Invocation                              | Effect                                                   |
| --------------------------------------- | -------------------------------------------------------- |
| `/finance:finance-project-growth`       | Proposes an allocation, then projects 3 months at 0.5    |
| `/finance:finance-project-growth 0.8`   | The same, with positions that move together more         |

**Refuses:** a correlation outside 0 to 1; to allocate to an `avoid` candidate.
