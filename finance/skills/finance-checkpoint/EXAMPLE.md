# Examples — finance-checkpoint

`/finance:finance-checkpoint [note]`

`[note]` is free text. Without it you are asked what changed since the last entry. Nothing is written before you approve the draft.

| Invocation                                              | Effect                                              |
| ------------------------------------------------------- | --------------------------------------------------- |
| `/finance:finance-checkpoint`                           | Asks what changed and appends a journal entry       |
| `/finance:finance-checkpoint "sold half of AAPL early"` | The same, with that note recorded as a decision     |

**Refuses:** to edit or delete an entry; to record a price nobody gave.
