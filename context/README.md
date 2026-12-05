# context/: one folder per area, for working in separate chats

Each area has a `CONTEXT.md`: its files, what they do, its rules and how to test it. All code files are in
`backend/` unless a path says otherwise. Start a new chat for one area by giving it, in this order:

1. that area's `context/<area>/CONTEXT.md`
2. `CONTRACTS.md` (what the areas promise each other; the RBAC rules; the website contract)
3. the newest lines of `CHANGELOG.md`
4. only the code files the CONTEXT.md lists for the task

| Area | Folder | In one line |
|---|---|---|
| Routing and understanding | `routing/` | which route a question takes, follow-ups, "which one?", small talk, guard decisions |
| SQL path | `sql/` | templates, name lookup, SQL generation / checks / repair, the text above a table |
| Documents (RAG) | `documents/` | website documents, deal documents, vector search, document answers |
| Security (frozen) | `security/` | RBAC + the production migration; changes only with the owner's explicit OK |
| Tests | `tests/` | every test suite here and the self-test |
| Frontend (widget) | `frontend/` | the chat widget for the website (one script, Shadow DOM) |
| Website side | `website/` | what the main developer owns: connector, proxy routes, migration, guides |

This copy is built from the testing system (`closemore-vector-rag`, branch `testing-system`). New features are
built and tested there first, then ported here. When a change touches a contract, update `CONTRACTS.md`. Every
change gets one line in `CHANGELOG.md`.
