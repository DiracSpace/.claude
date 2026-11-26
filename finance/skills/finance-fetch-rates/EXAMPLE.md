# Examples — finance-fetch-rates

`/finance:finance-fetch-rates [series]`

`[series]` is a comma-separated list of aliases (`FIX`, `CETES28`, `TIIE28`) or SIE series ids. Leave it out for all three. You need a Banxico token first.

| Invocation                                | Effect                                                     |
| ----------------------------------------- | ---------------------------------------------------------- |
| `/finance:finance-fetch-rates`            | Fetches USD/MXN FIX, CETES 28 and TIIE 28 into `rates.json` |
| `/finance:finance-fetch-rates FIX`        | Fetches only the exchange rate                             |
| `/finance:finance-fetch-rates SF61745`    | Fetches one series by its SIE id                           |

**Refuses:** to run without a token (it shows how to make one); to send a request that would pass Banxico's query limits.
