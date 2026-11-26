# Examples — finance-research-candidate

`/finance:finance-research-candidate <ticker> [stock | fibra | etf]`

Positional arguments. `<ticker>` is required. Leave out the asset type and the research decides it.

| Invocation                                         | Effect                                                    |
| -------------------------------------------------- | --------------------------------------------------------- |
| `/finance:finance-research-candidate VOO`          | Researches the ETF and writes `research/VOO.md`           |
| `/finance:finance-research-candidate AAPL stock`   | Researches it as a stock                                  |
| `/finance:finance-research-candidate FUNO11 fibra` | Researches it as a Fibra, with occupancy, NOI and AFFO    |

**Refuses:** to run without a profile; to state a figure it did not find.
