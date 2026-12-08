# Lakehouse Copilot

**A governed, agentic analytics app on Databricks.** Ask a question in plain English; a
tool-calling agent inspects Unity Catalog, writes SQL, runs it on a SQL Warehouse *as you*,
or delegates to a Genie space, then returns a structured, source-cited answer.

FastAPI + React/TypeScript, packaged as a **Databricks App**, deployed with **Databricks Asset Bundles**.

![Agent trace showing a blocked query and the agent's correction](docs/screenshot-trace.png)

> The screenshot shows the guardrail loop: the model's first SQL used an unqualified table,
> the validator blocked it, the error went back to the model as a tool result, and the
> corrected query ran. Every answer exposes this trace.

---

## Why it's built this way

Most "chat with your data" demos are a Streamlit page that pastes model-written SQL into a
connection with admin rights. This app is designed around three rules:

| Concern | What the app does |
|---|---|
| **Whose permissions?** | On-behalf-of-user auth. The Apps proxy forwards the user's downscoped OAuth token (`X-Forwarded-Access-Token`); every SQL, Unity Catalog and Genie call uses it, so UC grants apply per user. Missing token → 401 (fail closed). The token is never logged or stored. |
| **Can the model do damage?** | Model output is untrusted. SQL is parsed to an AST with `sqlglot` and must be a single read-only `SELECT`, on fully-qualified tables inside an allowlist, with a row limit enforced. Genie's SQL goes through the same check. PII columns are masked before the model or browser sees them. |
| **Can the answer be trusted?** | The agent can only finish through a `final_answer` tool whose arguments are validated by a Pydantic model (`AgentAnswer`). Answers must cite the tool-call IDs that produced the data; uncited or invalid answers are sent back for repair (max 2), then fail to a low-confidence response. |

## Architecture

```mermaid
flowchart LR
  U[Browser: React + TS SPA] -->|HTTPS| P[Databricks Apps proxy<br/>SSO + X-Forwarded-Access-Token]
  P --> F[FastAPI<br/>/api/chat]
  F --> G1[Input guardrails<br/>length, injection]
  G1 --> A[Agent loop<br/>bounded steps]
  A <-->|tool calls, user token| M[Unity Gateway<br/>system.ai foundation model]
  A --> T{Tools}
  T --> V[validate_sql<br/>AST, allowlist, LIMIT]
  V -->|user token| W[(SQL Warehouse<br/>Unity Catalog)]
  T -->|user token| UC[UC metadata API]
  T -->|user token| GN[Genie Conversational API]
  A --> O[final_answer → Pydantic<br/>+ grounding check]
  O --> F
```

One identity end to end: the model call (through Unity Gateway) and every data call run with
the signed-in user's downscoped token, so both model usage and data access are governed and
attributed per user in Unity Catalog.

## Agent tools

| Tool | Purpose | Guardrails |
|---|---|---|
| `list_tables` | List UC tables in a schema | schema allowlist |
| `describe_table` | Columns, types, comments | table allowlist |
| `run_sql` | One read-only query on the SQL Warehouse | AST validation, allowlist, row cap, PII masking |
| `ask_genie` | Delegate KPI questions to a curated Genie space | Genie SQL re-validated, PII masking |
| `final_answer` | Structured finish (`AgentAnswer`) | Pydantic schema + grounding |

## Run it locally (no Databricks account needed)

```bash
make install
make api     # FastAPI on :8000 — demo mode: SQLite copy of samples.tpch + scripted LLM
make ui      # Vite on :5173
make test    # 48 tests: 44 pytest + 4 vitest
```

Demo mode swaps two components behind the same interfaces: `DemoBackend` (SQLite) for
`DatabricksBackend`, and `ScriptedLLM` (deterministic tool calls, including one deliberately
bad query) for `GatewayLLM`. Everything else (guardrails, agent loop, API, UI) is the
production code path.

## Deploy to Databricks

Prerequisites: a workspace with Databricks Apps and user authorization enabled, a Pro or
Serverless SQL warehouse, access to a tool-calling foundation model in Unity Gateway
(e.g. `system.ai.claude-sonnet-4-5`), and a Genie space
over `samples.tpch`.

```bash
databricks auth login --host https://<workspace>
cd frontend && npm ci && npm run build && cd ..
databricks bundle deploy -t dev \
  --var warehouse_id=<id> --var genie_space_id=<space-id>
databricks bundle run lakehouse_copilot -t dev
```

`databricks.yml` declares the app, its resources (warehouse, Genie space) and
its user API scopes (`sql`, `genie`, `ai-gateway`, `catalog.tables:read`, `catalog.schemas:read`). `app.yaml`
maps those resources to env vars with `valueFrom`, so no IDs live in code.

CI (`.github/workflows/ci.yml`): ruff + pytest, vitest + typecheck + build, then on `main` a
service-principal deploy via `databricks bundle deploy -t prod`.

## Project layout

```
backend/
  main.py         FastAPI app, request-ID middleware, JSON logs, SPA serving
  auth.py         OBO token extraction, fail-closed
  agent.py        bounded tool-calling loop, structured-output repair
  tools.py        tool schemas + guarded executors
  guardrails.py   input, SQL, PII and grounding checks (pure, unit-tested)
  data.py         DatabricksBackend (SQL connector, SDK, Genie) / DemoBackend
  llm.py          GatewayLLM (Unity Gateway, OpenAI-compatible) / ScriptedLLM
  schemas.py      Pydantic API + AgentAnswer contracts
frontend/src/     React + TypeScript SPA (chat, result tables, SQL, agent trace)
tests/            guardrail, agent-loop and API tests
app.yaml          Databricks Apps runtime config
databricks.yml    Asset Bundle: app, resources, OBO scopes, targets
CLAUDE.md         Working rules for Claude Code on this repo
```

## Built with Claude Code

Developed with Claude Code as a pair programmer under the rules in [`CLAUDE.md`](CLAUDE.md)
(test-first for guardrails, `make test` and `make lint` before any change is done) and a
project slash command (`.claude/commands/add-guardrail.md`) for adding new checks.

## What I'd add next

- MLflow Tracing for each agent step, with Agent Evaluation on a labeled question set
- Streaming responses (SSE) for long Genie runs
- Lakebase-backed conversation history per user
- Row-level result caching keyed by user + SQL hash
