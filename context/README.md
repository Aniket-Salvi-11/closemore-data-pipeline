# context/: one folder per area, for working in separate chats

Each area has a `CONTEXT.md`: its files, what they do, its rules and how to test it. Start a new chat for one area
by giving it, in this order:

1. that area's `context/<area>/CONTEXT.md`
2. `CONTRACTS.md` (what the areas promise each other; the RBAC rules)
3. the newest lines of `CHANGELOG.md`
4. only the code files the CONTEXT.md lists for the task

| Area | Folder | In one line |
|---|---|---|
| Routing and understanding | `routing/` | which route a question takes, follow-ups, "which one?", small talk, guard decisions |
| SQL path | `sql/` | templates, name lookup, SQL generation / checks / repair, the text above a table |
| Documents (RAG) | `documents/` | upload, chunking, vector search, document answers, deal documents |
| Security (frozen) | `security/` | RBAC: who may see what; changes only with the owner's explicit OK |
| Tests and evaluations | `tests/` | every test suite, the lab tools, the manual Q&A checklist |
| Frontend | `frontend/` | the demo website and the chat widget (React) |
| Integration | `integration/` | the separate copy for the main developer's website |

When a change touches a contract, update `CONTRACTS.md`. Every change gets one line in `CHANGELOG.md`.
