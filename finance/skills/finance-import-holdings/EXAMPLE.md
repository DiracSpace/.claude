# Examples — finance-import-holdings

`/finance:finance-import-holdings <file>`

`<file>` is a path to a statement you exported from your broker. The file is read, never changed or copied.

| Invocation                                                | Effect                                                    |
| --------------------------------------------------------- | --------------------------------------------------------- |
| `/finance:finance-import-holdings ~/Downloads/gbm.csv`    | Maps the positions, asks you to confirm, journals them    |
| `/finance:finance-import-holdings ~/Downloads/cetes.pdf`  | The same, reading a PDF statement                         |

**Refuses:** a missing file; to keep an account number, name or address.
