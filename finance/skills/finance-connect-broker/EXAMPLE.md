# Examples — finance-connect-broker

`/finance:finance-connect-broker [--status]`

Runs with no arguments to renew or hand over the login. `--status` only reports.

| Invocation                                   | Effect                                                            |
| -------------------------------------------- | ----------------------------------------------------------------- |
| `/finance:finance-connect-broker`            | Checks the session, renews it, or tells you the login command     |
| `/finance:finance-connect-broker --status`   | Reports the session state and the minutes left, and changes nothing |

**Refuses:** to take a password, a code or a token in the chat; to run the login itself.
