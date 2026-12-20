# AranyaSetu enhancement report

AranyaSetu now has a shared assistant in the signed-in workspaces. It can report fresh community, registry and field-monitoring data without an AI key. Optional model mode streams answers through a configured chat-completions server.

## Repository review and implementation order

The product has five browser entry points. The landing page handles email sign-in and community registration. My plots handles boundaries, submissions and support. The FRA registry handles intake, document extraction, case review, spatial evidence, monitoring, planning and reports. Cadastral evidence links extracts to parcels. Staff services handles community reviews, tickets and publications.

FastAPI routes own access control and writes. SQLAlchemy and Alembic manage persistence in SQLite or PostgreSQL/PostGIS. Background processing handles document and imagery work. The frontend uses shared CSS and plain JavaScript, with Leaflet for maps. Redis provides shared rate limiting when configured. Existing provider configuration for document extraction stays separate from the assistant.

The implementation sequence was to reuse existing authorization and read paths, build the live-data response, connect the optional model transport, add the shared UI, and verify through HTTP and browser tests. The most immediate gap was the absence of a way to interpret counts or find the next task across workspaces. Staff tools also used different navigation paths depending on the current page. The test suite included assertions for the previous regional title and staff-code sign-in.

## Interface and workflows

The shared palette uses stone backgrounds, dark earth-toned text and clay actions. The assistant opens in a keyboard-accessible dialog with progress, error and source states. Escape closes it, links take users to the relevant workspace, and reduced-motion preferences disable the entrance animation. The conversation remains available while the dialog is closed in the same page. Staff can move directly between the FRA overview, Community services and Cadastral evidence from the related workspaces.

| Workspace | Assistant evidence and next actions |
|---|---|
| My plots | Owner-scoped totals for saved plots, pending submissions and open support requests |
| FRA registry | Verifier dashboard totals for archive, intake, claims, spatial findings, unverified observations and failed or overdue jobs |
| Satellite evidence | Latest live reading per metric and device in the past 24 hours, filtered to authorized devices |
| Cadastral evidence | Registry context and directions for reviewing cadastral records |
| Community services | Totals for pending boundary reviews and open support requests, using the existing registry-wide staff access policy |

## Architecture, freshness and security

The browser sends the current workspace and a bounded history to `POST /api/assistant/chat`. The server authenticates each request and selects the read tool. Changing the workspace value cannot switch a community member into staff retrieval. Restricted reviewers use the existing location policy. For reviewers with several assignments, registry summaries direct them to choose a scope in the registry instead of using an unrestricted total. Monitoring uses the same device-scope function as the sensor API.

Every question runs fresh queries. The endpoint sends source labels, links and a retrieval time, then streams newline-delimited JSON events. The database transaction is released before model streaming. There is no answer cache or push connection to maintain. The assistant sends aggregates rather than raw records, documents, device secrets or contact fields. A configured model does receive the user's question and conversation history. Model output is rendered as text, and navigation links come from the server. The assistant has no record-write or arbitrary-query tool. It uses the project's authenticated API rate limiting.

The model adapter supports OpenAI-compatible servers. Gemini, Claude and local models can be connected through a server or gateway that implements the same streaming protocol. Native provider-specific APIs were not implemented. Provider failure is labelled and falls back to current workspace data. The prompt distinguishes observed facts, inference and field checks. Deterministic recommendations use a small set of rules and do not predict environmental outcomes.

No migration was required. Changes include the assistant API and retrieval service, shared assistant JavaScript and CSS, workspace HTML and theme tokens, environment templates, and focused assistant and UI tests. Existing records and workflows were retained.

## Configuration and deployment

Local development from the repository root in PowerShell:

```powershell
& .\.venv\Scripts\python.exe -m scripts.migrate
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/login`. Keep `ASSISTANT_MODE=live` for the deterministic experience. To turn on model mode, set these values on the server and restart it:

```dotenv
ASSISTANT_MODE=model
ASSISTANT_BASE_URL=https://api.openai.com/v1
ASSISTANT_MODEL=<provider model ID>
ASSISTANT_API_KEY=<provider credential>
```

Use the same variables in the deployment's secret configuration. For cloud providers use an HTTPS base URL. Model mode is optional and no key belongs in frontend configuration.

The existing production Compose overlay uses PostgreSQL/PostGIS, Redis, OIDC, malware scanning and HTTPS at the reverse proxy. Configure `.env.production` from the example, then run:

```text
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

See [Docker operations](DOCKER.md) and the [README](../README.md) for the infrastructure setup.

## Verification

- All 109 JavaScript tests passed.
- The full Python suite returned 567 passes, 15 skips, and six failures. The six failures came from fixtures that still used the legacy username IDs after the switch to email accounts. After correcting the fixtures, all four community workflow tests and the four affected land-cover tests passed on targeted reruns.
- The five assistant API tests cover anonymous denial, owner-scoped refresh, model stream parsing, provider fallback and field-sensor scope.
- Edge checks at 390, 768 and 1440 pixels exercised monitor, community staff and cadastral chat, source links and Escape handling.
- Five theme foreground/background pairs measured between 5.86:1 and 15.16:1.
- A single local smoke pass measured 30 to 296 ms for live replies across the three staff data tools. This used the existing development database and was not a capacity benchmark.

## Current boundaries and follow-up work

The assistant retrieves the supported aggregates above. It does not yet search reports, document text, historical notifications or all analytical outputs. It does not store conversations across page loads or support native provider APIs. No live model credentials were available for a production provider test. A complete redesign of every workflow and production load testing remain outstanding.

Extend retrieval through permission-checked tools with explicit sources. Start with report and evidence metadata, then add scoped time-series comparisons. Validate multi-assignment reviewer context and load-test representative data volumes before enabling model mode broadly.
