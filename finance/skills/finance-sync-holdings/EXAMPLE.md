# Examples — finance-sync-holdings

`/finance:finance-sync-holdings [--apply] [--account trading | usa]`

Both are optional. Without `--apply` the run is a dry run.

| Invocation                                      | Effect                                                         |
| ----------------------------------------------- | -------------------------------------------------------------- |
| `/finance:finance-sync-holdings`                | Dry run: lists the differences between the journal and GBM+    |
| `/finance:finance-sync-holdings --apply`        | Dry run, then asks, then records the live positions            |
| `/finance:finance-sync-holdings --account usa`  | Dry run on the Trading USA account                             |

**Refuses:** to write without a confirmation; to place or cancel an order.
