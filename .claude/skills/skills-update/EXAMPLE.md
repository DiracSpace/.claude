# Examples — skills-update

`/skills-update <source> [skill-name]`

Positional arguments. `<source>` is required. Leave out `[skill-name]` to sync every skill already in `dotnet/skills/`. Nothing is written before you approve the dry-run.

| Invocation                                           | Syncs                                |
| ---------------------------------------------------- | ------------------------------------ |
| `/skills-update ~/src/market/plugins/foo`            | every skill in `dotnet/skills/`      |
| `/skills-update ~/src/market/plugins/foo cpm-setup`  | that skill and its shared scripts    |
| `/skills-update ~/src/market/plugins/foo deploy-dev` | adds a skill not yet in `dotnet/`    |

**Refuses:** a `<source>` that is not a plugin root; a `[skill-name]` the source does not hold; any write while a brand token remains.
