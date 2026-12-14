# Examples — repo-world

`/repo-world [world | setup]`

| Invocation | Effect |
| --- | --- |
| `/repo-world` | Shows the keys; when `claude.world` is missing, detects the world and offers to stamp it |
| `/repo-world constelutions` | Previews the keys for that world, writes them after a yes |
| `/repo-world setup` | Registers the SessionStart hook in `~/.claude/settings.json`, after a yes |

**Refuses:** to overwrite a key that holds another value; to write `--global`; to invent a name, email or account.

## A fresh clone

```
> git commit -m "first"
Author identity unknown

> /repo-world

claude.world is not set
user.email is not set
Detected constelutions by remote owner constelutions.

would run: git -C "." config --local claude.world "constelutions"
would run: git -C "." config --local user.name "..."
would run: git -C "." config --local user.email "..."
would run: git -C "." config --local claude.github-account "DiracSpace"
not set (optional) claude.ticket-context: no CONSTELUTIONS_TICKET_CONTEXT
constelutions: 4 set, 0 conflict(s), 0 missing

Write these four keys to this repository's .git/config?
```

## A conflict

```
> /repo-world edwire

conflict user.email: kept 'someone@example.test', the world's value is 'work@example.test'
edwire: 2 set, 1 conflict(s), 0 missing

The repository already commits as someone@example.test. Change it with
git config --local user.email "work@example.test", or keep it.
```
