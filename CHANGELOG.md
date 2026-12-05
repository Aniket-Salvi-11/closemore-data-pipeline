# CHANGELOG.md

Newest first. One line per change that another area should know about. Add your line in the same commit as the
change. Tag the area(s): [routing] [sql] [documents] [security] [tests] [frontend] [website] [all].
The full delivery notes for the main developer are in `INTEGRATION_CHANGES.md`.

## 2026-12-05
- [all] `backend/server.py` split into config, resources, llm_client, turn_state, people, dialog, sql_steps,
  rag_answer, answers, api_models (code moved unchanged; RBAC-frozen code and every per-user data read stay in
  server.py). Settings at run time: `config.override()`. Branch `integration-refactor-split`. Nothing for the
  website to do.
- [tests] The "every data read goes through RBAC" tests read all split files, not only server.py.
- [documents][security] Update 3: deal documents backend (migration section 5, `deal_router` + `/v1`, view link,
  padlock, deal-first search, deleting a deal deletes its documents, region spelling fix, self-test checks).
- [website] One combined guide `UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md`; not applied by the main developer yet.
- [all] Update 2: logs to S3 + Ref code, Stop (`/v1/stop`, `/v1/question-deleted`), up to 4 questions at once,
  BOTH in parallel, row detail card in the widget, Shadow-DOM fixes.

## 2026-11-17
- [routing][frontend] Cleo's name, face, sizes, relevance check, BOTH split (ported from the testing system).

## 2026-11-15
- [all] Update 1: the integration copy itself (website connector, `/v1` routes, production migration tested on the
  real schema, self-test, guides).
