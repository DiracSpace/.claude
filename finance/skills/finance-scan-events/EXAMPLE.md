# Examples — finance-scan-events

`/finance:finance-scan-events <topics> [regions]`

Positional arguments. `<topics>` is a comma-separated list of up to 8 short phrases. `[regions]` is a comma-separated list of aircraft regions. The result is context for the research, never a trading signal.

| Invocation                                                    | Effect                                                    |
| ------------------------------------------------------------- | --------------------------------------------------------- |
| `/finance:finance-scan-events "Iran, Venezuela oil"`          | News volume, outlets and headlines for both topics        |
| `/finance:finance-scan-events "Iran" persian-gulf,red-sea`    | The same, plus aircraft counts in those regions           |
| `/finance:finance-scan-events "Greenland" greenland`          | One topic and the aircraft in its region                  |

**Refuses:** more than 8 topics; a region it does not know; to name an aircraft.
