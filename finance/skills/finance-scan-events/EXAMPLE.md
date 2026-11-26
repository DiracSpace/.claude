# Examples — finance-scan-events

`/finance:finance-scan-events <topics> [regions] [--opensky]`

Positional arguments. `<topics>` is a comma-separated list of up to 8 short phrases. `[regions]` is a comma-separated list of aircraft regions: built-in names, or your own `name=south,west,north,east` box. `--opensky` adds a second source within a credit budget. The result is context for the research, never a trading signal.

| Invocation                                                    | Effect                                                    |
| ------------------------------------------------------------- | --------------------------------------------------------- |
| `/finance:finance-scan-events "Iran, Venezuela oil"`          | News volume, outlets and headlines for both topics        |
| `/finance:finance-scan-events "Iran" persian-gulf,red-sea`    | The same, plus aircraft counts in those regions           |
| `/finance:finance-scan-events "Greenland" greenland`          | One topic and the aircraft in its region                  |
| `/finance:finance-scan-events "Chile copper" chile=-30,-72,-20,-67` | A country the built-ins lack, as your own box     |
| `/finance:finance-scan-events "Iran" persian-gulf --opensky`  | The same, with OpenSky as a second opinion                |

**Refuses:** more than 8 topics; a region or box it cannot read; to name an aircraft; `--opensky` without a region.
