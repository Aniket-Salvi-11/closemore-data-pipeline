# Frontend (demo website + chat)

Folder: `clearanswer-chat-companion-main/` (React, TypeScript, Vite, TanStack Router, Tailwind v4, shadcn/ui).
The website widget is built from the same components in the integration repo (`npm run build:widget`, Shadow DOM).

## Where things are
| Path | Part |
|---|---|
| `src/components/chat/` | messages, `ResultTable(s)`, `RowCard`, `ResultChart`, `SourceChips`, `ChoiceButtons`, `PeopleChips`, `DealDocuments`, `RefCode`, `AnswerActions` (thumbs), `ChatComposer` (send / Stop) |
| `src/components/cleo/`, `splash/`, `demo/` | Cleo's button and face, splash screen, user picker |
| `src/components/documents/` | Documents panel (upload, status, deal tag + padlock) |
| `src/hooks/use-chat.ts` | sending questions, Stop, history; `use-documents.ts` |
| `src/lib/api-service.ts` | calls to `/ask`, `/feedback`, `/stop`; `documents-api.ts`; `table-view.ts`, `row-card.ts`, `chart-layout.ts` |
| `src/lib/mock-*.ts` | sample data for running without the backend (never in the website build) |

## Rules
- The API shapes are in CONTRACTS.md section 2. New response fields are optional; old ones never change.
- UI changes: a mock-up first, approved, then built (owner's rule).
- Safe Markdown only (no HTML, no images); links with noopener.

## Test
`npx vitest run` (252). Run: `npm run dev` with the backend on port 8000. Manual: checklist section Features.
