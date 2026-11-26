# Examples — dotnet-analysis-setup

`/dotnet:dotnet-analysis-setup [service-root] [level] [--dry-run]`

Arguments are recognized by shape: a path is the service root, and `minimum`/`recommended`/`strict` is the level. If one is missing, the skill asks for it.

| Invocation                                                                        | Effect                                                   |
| --------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `/dotnet:dotnet-analysis-setup backend/DiracSpace.Services.Forms recommended`            | Applies the team-default level, builds, counts comments  |
| `/dotnet:dotnet-analysis-setup backend/DiracSpace.Services.ImageServer minimum`          | First adoption with no change to build outcomes          |
| `/dotnet:dotnet-analysis-setup backend/DiracSpace.Services.Forms strict`                 | Escalates to warnings-as-errors; expect a failed build   |
| `/dotnet:dotnet-analysis-setup backend/DiracSpace.Services.Instances strict --dry-run`   | Reports every planned change and writes nothing          |
| `/dotnet:dotnet-analysis-setup backend/DiracSpace.Services.Tenant`                       | Reports the current level and hazards, then asks for one |

**Refuses:** more than one service per run, and any edit to a `.csproj`.
