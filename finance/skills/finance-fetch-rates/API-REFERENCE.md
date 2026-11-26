# Banxico SIE API reference

The Sistema de Información Económica (SIE) API of Banco de México. This file is the official reference for `banxico_series.py`: the links, the limits the script obeys, and the series it reads.

## Official links

| What                               | URL                                                                                                                  |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| API documentation                  | <https://www.banxico.org.mx/SieAPIRest/service/v1/>                                                                  |
| Token (made by hand, see below)    | <https://www.banxico.org.mx/SieAPIRest/service/v1/token>                                                             |
| Query limits                       | <https://www.banxico.org.mx/SieAPIRest/service/v1/doc/limiteConsultas>                                               |
| Swagger, the **Series** operations | <https://www.banxico.org.mx/SieAPIRest/swagger/index.html#/Series>                                                   |
| Terms of use (salvedad)            | <https://www.banxico.org.mx/footer-es/salvedad-politicas-uso-banco-.html>                                            |

Read the Swagger page for the exact paths and parameters of every operation, including the historical ones this script does not call.

The user generates the token manually: see [`GET-A-TOKEN.md`](./GET-A-TOKEN.md).

## Query limits

From the query-limits page. Banxico blocks the token when a limit is exceeded.

| Type                                | Window                 | Per day |
| ----------------------------------- | ---------------------- | ------- |
| Oportuna (latest value and metadata) | 80 requests per 1 minute | 40,000  |
| Histórica (historical data)          | 200 requests per 5 minutes | 10,000  |

- When a limit is exceeded the API answers HTTP 400 and blocks the token for that type only. A window block lasts until the window ends. A daily block lasts until the end of the calendar day in Mexico City time.
- The response carries `timeReset` and `secondsToReset`, and the headers `Bmx-timeReset` and `Bmx-secondsToReset`.
- Banxico recommends caching results, and not calling the API on every page view.

### Constraints the script applies

- A damaged ledger file means past usage is unknown. The run is reported and uses a quarter of the budgets, and the rewritten ledger starts again from that run.
- Both state files are written to a temporary file and renamed, so a crash or a full disk cannot leave a half-written file. A file that cannot be saved is a warning and does not stop the run.

- It calls only the oportuna operation, so only the first row of the table applies.
- It stays at **half** of each limit: 40 requests per minute and 20,000 per day. The margin covers a second program sharing the token.
- A ledger file, `~/.finance/.cache/banxico-usage.json`, keeps the time of each request, so the limits hold across runs. The day is the calendar day in Mexico City, a fixed UTC-6.
- A run that would pass a budget sends nothing and exits 4.
- After a refused query the script sends nothing until `secondsToReset` has passed.
- Never delete the ledger or call the API by another route to get around a refusal. A blocked token cannot be used until the reset.

## Cache

Banxico recommends caching, and the values change slowly, so the script keeps the last value of each series in `~/.finance/.cache/banxico-series.json` and serves it without a request while it is fresh.

| Series              | Fresh for | Why                                                       |
| ------------------- | --------- | --------------------------------------------------------- |
| `FIX`, `TIIE28`     | 12 hours  | Banxico publishes each once per business day              |
| `CETES28`           | 24 hours  | the rate changes once per weekly auction                  |
| any other SIE id    | 12 hours  | the default, until the series' own schedule is known      |

- A value served from the cache is not a request: it does not count against the budgets, and it is still served while the token is blocked.
- `--max-age-hours` replaces every freshness above, and `--refresh` ignores the cache. Both still obey the query limits.
- When a refresh fails or is not allowed, the script serves the last cached value marked `stale`, and the error says why. A stale value is never current.
- Each cached value keeps `queried_at`, the time Banxico was last asked, so a report can say how old it is.
- The cache holds values only, never the token.
- **A fixed freshness is not the publication schedule.** Freshness counts from when a value was fetched, not from when Banxico publishes. A FIX fetched in the morning can be served for hours after the day's new FIX is out, so the rate can be up to about a day behind. This is acceptable for converting a small position, and `--refresh` gets the latest. Expiring a value at the next publication time would need the schedule, and no official page gives it.

## Series

Ids from the official lists on the documentation and token pages. The script checks each title against the alias, because third-party sources disagree on some ids.

| Alias     | SIE id    | Series                           |
| --------- | --------- | -------------------------------- |
| `FIX`     | `SF43718` | Pesos por dólar, FIX             |
| `CETES28` | `SF60633` | CETES at 28 days                 |
| `TIIE28`  | `SF60648` | TIIE at 28 days                  |

The documentation's own request example uses `SF43783` and labels it "TIIE a 28 días", which differs from the list's `SF60648`. The alias uses the list.

**Checked live on 2026-11-26** with a real token: `SF43718`, `SF60633` and `SF60648` answered with titles that match their aliases, and `SF43783` returned the same value and date as `SF60648` (6.6353, dated 2026-11-27). The two ids are the same TIIE 28 series. Check any other id with the metadata operation, shown in the Swagger, before relying on it.

### What the date means

The `date` of a value is the series' own date, not the day it was fetched:

| Alias     | The date is                                                              |
| --------- | ------------------------------------------------------------------------ |
| `FIX`     | the determination date of the rate, usually the day it was fetched       |
| `CETES28` | the date of the weekly auction, so up to a week old                      |
| `TIIE28`  | the determination date, which can be the next business day: it is published ahead |

## Request and response

```
GET https://www.banxico.org.mx/SieAPIRest/service/v1/series/{id}/datos/oportuno
Accept: application/json
Bmx-Token: {token}
```

The token may also go in a `token` query parameter. The header wins, and the script uses the header, so the token never appears in a URL.

The default response is JSON. Dates are `DD/MM/YYYY` and values are strings:

```json
{"bmx": {"series": [{"idSerie": "SF43783", "titulo": "TIIE a 28 días", "datos": [{"fecha": "31/01/2023", "dato": "10.8162"}]}]}}
```

The API requires TLS 1.3. Documented API version: 1.5.2-rc1, last documentation update 20/04/2026.

## Terms of use

The terms ask anyone who reproduces the information to name its source and give Banco de México's web address. The script's output carries both in `source` and `source_url`, and every report that shows a rate repeats them.

Banxico accepts no liability for differences from final figures, or for how a third party uses the data.

## Not confirmed

- The cost. No page states a price.
- Whether an account is needed to generate a token.
- Rules for commercial use or redistribution. The terms do not state them.
