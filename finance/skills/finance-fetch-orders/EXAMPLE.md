# Examples — finance-fetch-orders

`/finance:finance-fetch-orders [--since YYYY-MM-DD] [--until YYYY-MM-DD]`

Both are optional and order-independent.

| Invocation                                                              | Effect                                           |
| ----------------------------------------------------------------------- | ------------------------------------------------ |
| `/finance:finance-fetch-orders`                                         | Reads the days since the last run, up to today   |
| `/finance:finance-fetch-orders --since 2026-10-01`                      | Reads from that day, using the cache for old days |
| `/finance:finance-fetch-orders --since 2026-10-01 --until 2026-10-31`   | Reads one month                                  |

**Refuses:** a future date; to place or cancel an order.
