# Routing and understanding

**What it does:** decides what happens to a question before any data is read: guardrails, conversation state
(follow-ups, "which one?" answers, "Shall I try again?"), the understanding call (route CHAT | SQL | RAG | BOTH,
standalone question, names, safety flag, relevance, BOTH split) and code overrides on top of the model's route.

## Files
| File | Part |
|---|---|
| `server.py` | `_handle_question` (the main flow), `_handle_answer`, `_run_pipeline`, `_route_overrides`, `_resolve_names`, `_complete_names`, `_crm_names_route`, `_docs_names_split`, `orchestrate` (frozen, the old router) |
| `dialog.py` | small talk and fixed replies (no model), `_understand`, `_safety_recheck`, `_model_safety_block`, `_read_clarification`, `_remember_turn`, `_names_in_list` |
| `understander.py` | the understanding prompt and the JSON parser (`build_prompt`, `parse`) |
| `people.py` | lettered "which one?" lists, labels, the person key column |
| `turn_state.py` | per-request ContextVars (names, choices, people, BOTH split) |
| `session_store.py` | chat history kept on the server per `session_id` |
| `conversation.py` | fixed messages (`SYSTEM_MSG`, `OFFER_SENTENCE` ...), history clean-up |
| `guardrails.py` | input rules (injection, secrets, writes, toxic words, length); also SQL and output rules |

## Settings (config.py)
`UNDERSTAND_ENABLED`, `UNDERSTAND_URL`, `HISTORY_TURNS`, `HISTORY_FULL_TURNS`, `GUARD_MODEL_ACTION`,
`SAFETY_RECHECK_URL`, `FALLBACK_ENABLED`, `FALLBACK_ON_EMPTY`, `PARALLEL_BOTH`, `MAX_CHOICES` (people.py).

## Rules
- `orchestrate()` is RBAC-frozen. Name scans must pass `get_lookup_connection` (a test checks the argument).
- Routing code never reads per-user data. Name lookups only, through `entity_lookup` + the lookup connection.
- A message about CRM records is never plain CHAT (`_DATA_WORDS` and the name scan).

## Test
`python test_server.py` (routing, follow-ups, choices, Stop), `python test_phase4_parts.py` (understanding parser,
session memory), `python test_guardrails.py`. Cases for the understanding call: `understander_cases.jsonl`.
Manual: Q&A checklist sections Guardrails, SQL (follow-ups, "which one?"), BOTH.
