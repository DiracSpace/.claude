# Examples — cpm-setup

`/dotnet:cpm-setup`

No arguments. The skill asks which service to convert, one service per run.

| Invocation           | Converts                                                    |
| -------------------- | ----------------------------------------------------------- |
| `/dotnet:cpm-setup` | one service's `.csproj` files to Central Package Management |

**Refuses:** a service already under Central Package Management; more than one service in a run.
