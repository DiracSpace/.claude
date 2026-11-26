# Examples — finance-import-holdings

`/finance:finance-import-holdings <file>`

`<file>` is a path to a statement you downloaded from your broker. For GBM use the PDF, not the `.xml` invoice. The file is read, never changed or copied.

| Invocation                                                  | Effect                                                    |
| ----------------------------------------------------------- | --------------------------------------------------------- |
| `/finance:finance-import-holdings ~/Downloads/statement.pdf` | Reads the GBM statement, asks you to confirm, journals it |
| `/finance:finance-import-holdings ~/Downloads/other.csv`     | Reads another broker's export by hand, then the same      |

**Refuses:** a missing file; a CFDI `.xml` invoice; to keep an account number, name or address.
