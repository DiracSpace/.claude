# Sources for finance-scan-events

The public sources the script uses, their limits, and what was tested live on 2026-11-26. Read the linked pages for the terms.

## GDELT DOC 2.0 API

| What                      | URL                                                                       |
| ------------------------- | ------------------------------------------------------------------------- |
| The API's launch post     | <https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/> (2017)          |
| About, and how to cite    | <https://www.gdeltproject.org/about.html>                                 |
| Data and API overview     | <https://www.gdeltproject.org/data.html>                                  |

- **Endpoint:** `https://api.gdeltproject.org/api/v2/doc/doc`, with `mode=artlist`, `format=json`, `timespan`, `maxrecords` (at most 250), `sort` and a `query` that can carry `sourcelang:english`, `sourcecountry:` and `domain:`. The documented window is the last 3 months.
- **Limit:** the service itself answers "Please limit requests to one every 5 seconds". No page states a daily limit. The script waits 5.5 seconds between requests and retries a refusal twice, after 10 and 15 seconds.
- **Citation:** GDELT asks that any use cite the GDELT Project and link to the site. The about page says this for the datasets and does not say whether it covers the API, so the script and every report cite it.
- **Tested live:** the article list answers, but the timeline modes (`timelinevolraw`, `timelinetone`) were refused with HTTP 429 in every attempt, so the script does not use them. Even the article list was refused on a first request in a burst, and answered on a later one.
- **Headline order:** a date-sorted list put articles that only mention the term first (an "Iran" query returned headlines about the ECB and a diplomatic visit), so the script sorts by `HybridRel`, the API's documented relevance ranking. This change was not confirmed live: after about a dozen test requests in a few hours, GDELT refused every further request from the test address, even after waiting. Counts and outlets do not depend on the order.
- **Requests per run:** a run asks at most 3 queries, and the cache keeps each answer for an hour. A burst of 4 queries on 2026-11-26 had 3 refused; a single query a day later was answered. Choose the 1 to 3 queries that matter most, and read a candidate's own news with the web search instead.
- **After many requests:** expect HTTP 429 for a while. The script reports it per query and keeps the others; wait before running a scan again.
- **Not confirmed:** whether the API is meant for keyless use at any volume. The service points high-volume users to its n-grams dataset.

## adsb.lol

| What                      | URL                                                                       |
| ------------------------- | ------------------------------------------------------------------------- |
| API                       | <https://www.adsb.lol/docs/open-data/api/>                                |
| Privacy and licence       | <https://www.adsb.lol/docs/privacy-license>                               |
| Historical data           | <https://www.adsb.lol/docs/open-data/historical>                          |

- **Endpoint used:** `https://api.adsb.lol/v2/mil`, the list of military-flagged aircraft. The pages do not list endpoints, so the path was confirmed by calling it: it answered with an `ac` list.
- **Limit:** 500 requests a day per address without a key, reported in the `x-ratelimit-remaining` header. Over the limit it answers HTTP 429. The script keeps the list for 15 minutes.
- **Licence:** ODbL 1.0, which asks for attribution and that derived data stay open. The pages read do not state commercial terms.
- **Tested live:** 61 to 67 military aircraft were visible worldwide, and none were inside the Persian Gulf, Venezuela, Caribbean or Greenland boxes at the time. A 250 nautical mile query around the Persian Gulf found 29 aircraft, none flagged military.
- **What it cannot show:** it lists only aircraft that broadcast their position and are received by volunteer stations. The pages do not say which military flights are absent, but a military aircraft can switch its transponder off. Treat the count as a lower bound of an unknown size.

## OpenSky Network (optional, `--opensky`)

| What                      | URL                                                                       |
| ------------------------- | ------------------------------------------------------------------------- |
| REST API documentation    | <https://openskynetwork.github.io/opensky-api/rest.html>                  |
| Network                   | <https://opensky-network.org/>                                            |

- **Endpoint:** `GET https://opensky-network.org/api/states/all?lamin=&lomin=&lamax=&lomax=`, the aircraft in a bounding box. Anonymous use works and returns the latest state vectors at 10-second resolution.
- **Credits:** an anonymous user has 400 a day. A request costs by box area in square degrees: up to 25 is 1 credit, up to 100 is 2, up to 400 is 3, and more is 4. The header `X-Rate-Limit-Remaining` reports what is left, and a refused request carries `X-Rate-Limit-Retry-After-Seconds`. The script stays at half the allowance, keeps 100 in reserve, and asks for at most 4 regions a run.
- **Tested live:** one 4-square-degree box over the Strait of Hormuz answered with 3 aircraft and reported 399 credits left, so the headers work as documented.
- **What it cannot show:** OpenSky has no military flag, and its country field is the country of registration. The script identifies only aircraft in the US military address block (`AE0000` to `AFFFFF`), so every other country's military aircraft is missed and the count is a floor. State vectors carry no destination, so a heading is all that tells where an aircraft is going.
- **Not confirmed:** the page states no commercial-use terms or citation requirement.

## Not used

| Source                         | Why not                                                                                       |
| ------------------------------ | --------------------------------------------------------------------------------------------- |
| Scraping a news site or search | Many disallow it: Brave Search's `robots.txt` disallows `/search`. News comes from GDELT instead |
| ACLED and similar event data   | Need registration. Add one if conflict-event data is wanted                                  |

## Regions

The region names and their boxes come from `world_events.py --list-regions`. Each box is a rough rectangle for counting, not a border.
