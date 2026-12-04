# Examples — finance-register-source

`/finance:finance-register-source <ticker> [site] [file] [--kind <kind>] [--as-of <date>]`

`<ticker>` is the symbol the research uses. `[site]` is the issuer's own `https://` address, `[file]` is a PDF, `.txt`, `.md`, `.csv` or XML `.xls` file you downloaded from it (a fund sponsor's holdings CSV and fund-data sheet work), and one run takes one file. `--kind` is one of `results`, `annual-report`, `filing`, `presentation`, `factsheet`, `prospectus` or `other`. `--as-of` is the date the document shows, `YYYY-MM-DD`.

| Invocation                                                                                                                                                  | Effect                                                              |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `/finance:finance-register-source KOFUBL https://investors.coca-colafemsa.com/`                                                                             | Registers the issuer's site                                         |
| `/finance:finance-register-source KOFUBL C:\Users\me\Downloads\coca-cola-femsa-resultados-3t26.pdf --kind results --as-of 2026-10-26`                      | Registers the results PDF and keeps its text                        |
| `/finance:finance-register-source KOFUBL https://investors.coca-colafemsa.com/ C:\Users\me\Downloads\coca-cola-femsa-resultados-3t26.pdf --kind results`   | Registers the site and the document in one run; asks for the date   |
| `/finance:finance-register-source NAFTRAC https://www.ishares.com/ factsheet.pdf --kind factsheet`                                                          | Registers a fund's factsheet                                        |

**Refuses:** a site that is not `https://` or that carries a password; a broker statement (use `finance-import-holdings`); a file that is missing, scanned, or not one of those types, including a binary Excel file (export it as CSV); a date in the future; a registry file it cannot read, which it leaves as it was.
