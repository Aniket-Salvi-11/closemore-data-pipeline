# Frontend (the website chat widget)

Folder: `frontend/` (React, TypeScript, Vite, Tailwind v4, shadcn/ui). `npm run build:widget` builds
`frontend/dist-widget/closemore-copilot.js`: one file the website adds with one `<script>` tag. It runs in a Shadow
DOM, so it never clashes with the website's styles.

## Where things are
| Path | Part |
|---|---|
| `frontend/src/widget/` | the widget entry, Shadow DOM mount, `CloseMoreCopilot.reset()` on logout |
| `frontend/src/components/chat/` | messages, tables, row card, chart, sources, choices, Stop, Ref code, ratings |
| `frontend/src/hooks/use-chat.ts`, `frontend/src/lib/api-service.ts` | sending questions (`askQuestion(question, sessionId, options)`), Stop, feedback |
| `frontend/vite.widget.config.ts` | the widget build (the mock module is replaced; no sample data ships) |
| `frontend/widget-demo/index.html` | a test page for the built widget |

## Rules
- The widget calls only the website's own `/api/copilot/*` routes; it never holds a secret or a user id.
- Inside the Shadow DOM use `pageRoot()` / `composedPath()`, never `document.querySelector`.
- API shapes: CONTRACTS.md section 2. New response fields are optional; old ones never change.
- UI changes are designed (mock-up) and tested in the testing system first, then ported.

## Test
`cd frontend && npx vitest run` (219), then build the widget and open `widget-demo/index.html`.
