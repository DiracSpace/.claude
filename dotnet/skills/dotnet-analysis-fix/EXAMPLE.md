# Examples — dotnet-analysis-fix

`/dotnet:dotnet-analysis-fix [rule-id] [solution]`

Arguments are recognized by shape: an analyzer ID is the rule, and a `.sln` or `.slnx` path is the solution. If one is missing, the skill asks for it.

| Invocation                                                                                     | Effect                                                         |
| ---------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| `/dotnet:dotnet-analysis-fix`                                                                 | Lists the rules that have a script and asks for one            |
| `/dotnet:dotnet-analysis-fix IDE0052 backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx` | Dry-runs the unread-field cleanup, then asks before deleting   |
| `/dotnet:dotnet-analysis-fix CS1998 backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx`  | Drops `async` from methods that never await (SonarQube's "lacks 'await' operators") |
| `/dotnet:dotnet-analysis-fix CA2007 backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx`  | Adds `.ConfigureAwait(false)`, after warning that applications rarely need it |
| `/dotnet:dotnet-analysis-fix comments backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx` | Removes dead and redundant comments; keeps those that carry a reason |
| `/dotnet:dotnet-analysis-fix CA1727 backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx`  | PascalCases log placeholders after the sink caveat             |
| `/dotnet:dotnet-analysis-fix CA1720 backend/DiracSpace.Services.Forms/src/DiracSpace.Services.Forms.slnx`  | Reports parameters named after their type; renames only once you supply `--map Old=New` |

**Refuses:** a rule with no script, more than one rule per run, and any edit to `team-baseline.editorconfig`.
