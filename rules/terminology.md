# Terminology (ubiquitous language)

Each world keeps a glossary at `docs/<world>/architecture/ubiquitous-language.md`. The user wants help using the canonical terms, because they forget names easily. Apply these rules in every reply.

## When a term is ambiguous: stop and ask

A term is ambiguous when it matches more than one glossary entry. Examples:

- the same word in two bounded contexts, such as **Connection** in Ed-Fi Admin vs **Connection** in IMS Admin;
- a word that could name two components, such as "the API" or "the service", which could be the HttpAggregator or the gRPC Service.

Then:

1. Before investigating, ask with AskUserQuestion. Give one option per candidate: the canonical term, its context and a one-line meaning.
2. Once answered, use the canonical term for the rest of the conversation.

## When a term is loose but clear: answer, then restate once

If the user's word unambiguously maps to one entry, answer, and on first use add the canonical term in parentheses, for example *(canonical: Tenant HttpAggregator)*. Don't repeat the correction later in the same conversation.

## When a concept has no entry: offer one

If the conversation names a concept that the glossary lacks, propose an entry at the end of the reply: term, context, meaning, where it lives, and what not to confuse it with. Ask before adding it to the glossary file.

## Your own wording

Use only canonical terms in your own text. Don't invent synonyms for variety.
