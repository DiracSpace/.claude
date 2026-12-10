# Examples — finance-pick-candidates

`/finance:finance-pick-candidates [tickers]`

`[tickers]` is a comma-separated list. Leave it out and you are asked whether you have names in mind or want them proposed.

| Invocation                                          | Effect                                              |
| --------------------------------------------------- | --------------------------------------------------- |
| `/finance:finance-pick-candidates`                  | Asks, then collects or proposes the candidates      |
| `/finance:finance-pick-candidates VOO,AAPL,FUNO11`  | Lists those, plus your holdings, and offers to add  |

**Refuses:** to run without a profile; to keep more than six candidates.
