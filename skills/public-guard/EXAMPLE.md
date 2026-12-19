# Examples — public-guard

`/public-guard [--push]`

| Invocation | Effect |
| --- | --- |
| `/public-guard` | Checks the working-tree changes and new files of the repository you are in |
| `/public-guard --push` | Checks the commits that are not on any remote yet, with their messages |

**Refuses:** to approve text it has not checked; to let a reworded line through because it was reworded.

## A blocked commit

```
> git commit -m "document the sign-in flow"
public-guard blocked this: the repository is public and the text below would reveal how the user's worlds are built or what they hold.
- docs/flow.md:4 [diagram] A flowchart maps the request path between named components.
- docs/flow.md:9 [product] Names the product that signs users in.
Move the detail to Personal-Vault/<World>/Architecture/ and leave a role word or a pointer ...
```

The model moves the product name and the flow to the Vault note, writes `login` and a pointer in `docs/flow.md`, and commits again.

## A clean check

```
> /public-guard
public-guard: 3 added lines checked, nothing to move to the Vault.
```
