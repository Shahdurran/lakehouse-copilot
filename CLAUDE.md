# CLAUDE.md — working agreement for Claude Code on this repo

## What this is
A Databricks App: FastAPI backend + React/TypeScript SPA. A tool-calling agent answers
questions over Unity Catalog data, running every data call as the signed-in user (OBO).

## Commands
- `make api` — backend on :8000 in demo mode (SQLite + scripted LLM, no credentials)
- `make ui` — Vite dev server on :5173
- `make test` — pytest + vitest. **Run before declaring any task done.**
- `make lint` — ruff + tsc. Must be clean.
- `make deploy` — DAB deploy to the dev target

## Non-negotiable rules
1. **Every data call uses the user's forwarded token** (`UserContext.access_token`).
   Never fall back to the app service principal for data. Never log or persist the token.
2. **Every model-generated SQL string goes through `guardrails.validate_sql`** — including
   SQL that comes back from Genie. No exceptions, no "trusted" paths.
3. **The agent finishes only via `final_answer` → `AgentAnswer` (Pydantic).** Change the
   schema in `backend/schemas.py` and `frontend/src/types.ts` together.
4. Tool and guardrail failures are returned to the model as tool results, not raised.
5. Deterministic logic (limits, allowlists, masking, grounding) lives in plain Python
   with unit tests. Do not move it into the prompt.

## Adding a tool
1. Add the JSON schema to `TOOL_SPECS` in `backend/tools.py`.
2. Add the branch in `execute_tool`; apply allowlist checks before touching the backend.
3. Implement it on both `DatabricksBackend` and `DemoBackend` in `backend/data.py`.
4. Add a test in `tests/test_agent.py` using `FakeLLM` that exercises success and a
   guardrail/error path.

## Style
- Python 3.11, ruff (line length 110), type hints everywhere.
- React function components, no state library; API types live in `frontend/src/types.ts`.
- Small, reviewable diffs. Explain *why* in the PR description, not in comments.
