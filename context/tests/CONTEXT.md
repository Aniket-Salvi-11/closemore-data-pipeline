# Tests and evaluations

| Suite | Command | Needs | Last result |
|---|---|---|---|
| Pipeline (fakes) | `python test_server.py` | nothing | 164/164 |
| Guardrails | `python test_guardrails.py` | nothing | 81/81 |
| Understanding / answer text / memory | `python test_phase4_parts.py` | nothing | 12/12 |
| Log Viewer | `python tools/log_viewer/test_log_store.py` | nothing | 8/8 |
| Demo frontend | `cd clearanswer-chat-companion-main && npx vitest run` | node | 252/252 |
| RBAC per persona | `python run_phase1.py --tests-only`, `python run_phase2.py`, `python run_rbac_review.py` | demo DB | pass / 88 |
| Deal document rules | `python test_deal_documents.py` | demo DB | 47/47 |
| Documents live | `python run_phase3.py`, `python test_deal_documents.py --live` | demo DB + AWS | 33 / 78 |
| RAG scores | `python rag_compare.py testset_stem_proposals.jsonl` | models + AWS | MRR 0.60 |
| One RAG question | `python rag_lab.py "question"` | models + AWS | - |
| Manual Q&A | `Cleo_QA_Test_Checklist.xlsx` (114 questions) | demo site | - |

## How the tests work
- `test_stubs.py` replaces the database, AWS, the embedding model and RBAC with fakes, then imports `server`.
- `patch(server, name, value)` in test_server.py sets the name in every split file (`config.override`).
- Part 1 of test_server.py: the RBAC freeze reads `server.py`; the data-read checks read all files in
  `config.CLEO_MODULES`. Add a new split file to that list.

## Missing (planned)
A question set with expected answers for SQL, BOTH and routing accuracy (today only RAG has one).
