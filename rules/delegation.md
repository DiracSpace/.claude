# Delegation and cost

The user wants low usage. Bulk reading goes to cheaper subagents, and the main session keeps the conclusions.

| Need | Delegate to | Model |
| --- | --- | --- |
| Find files, symbols or patterns; inventory folders or repositories | `repo-explorer`, or the built-in Explore agent | `haiku` |
| Trace one operation across components (Application → HttpAggregator → gRPC Service → storage) | `codebase-investigator` | `sonnet` |
| Map a spec or ticket to existing code | `requirements-analyst` | `sonnet` |
| Implement an approved .NET change with tests | `dotnet-implementer` | `sonnet` |
| Cross-service design decision with real trade-offs | `architect` | `opus`, only when the decision warrants it |

- **Set the model explicitly** when spawning a built-in agent: `model: "haiku"` for search, `"sonnet"` for reading and summarizing.
- **Brief every subagent with the world and the component(s) in scope**, and tell it to label its findings by component. The SubagentStart hook gives each subagent the world, the glossary and the Vault paths. Name the specific notes the task needs, because the hook only lists where they are.
- **Code work names the conventions.** A brief that has a subagent write or review code names the conventions files for its language (`rules/conventions-*.md`).
- **Don't delegate tiny lookups.** Reading one known file, or a single grep, is cheaper inline.
