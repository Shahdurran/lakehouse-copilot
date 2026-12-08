"""Tool registry: JSON schemas the model sees + guarded executors.

Each executor returns a ToolOutcome. The model only ever receives
`model_content` (a compact JSON string); the UI receives the table.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .data import DataBackend
from .guardrails import GuardrailViolation, mask_pii, validate_sql
from .schemas import AgentAnswer, TableResult

MAX_ROWS_TO_MODEL = 25  # the model sees a sample; the UI gets the full (capped) result

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "List Unity Catalog tables in a schema the user can access.",
            "parameters": {
                "type": "object",
                "properties": {
                    "catalog": {"type": "string"},
                    "schema": {"type": "string"},
                },
                "required": ["catalog", "schema"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_table",
            "description": "Get columns, types and comments for a fully-qualified table.",
            "parameters": {
                "type": "object",
                "properties": {"full_name": {"type": "string", "description": "catalog.schema.table"}},
                "required": ["full_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "Run ONE read-only Databricks SQL SELECT on the SQL warehouse as the current user. "
                "Tables must be fully qualified. A row limit is enforced automatically."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string"},
                    "purpose": {"type": "string", "description": "One line: what this query answers."},
                },
                "required": ["sql", "purpose"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_genie",
            "description": (
                "Ask the curated Genie space a business question in natural language. Prefer this for "
                "KPI-style questions the space was built for; it returns Genie's SQL and result."
            ),
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "final_answer",
            "description": "Finish. Must be called exactly once with the structured answer.",
            "parameters": AgentAnswer.model_json_schema(),
        },
    },
]

DATA_TOOLS = {"run_sql", "ask_genie"}


@dataclass
class ToolOutcome:
    model_content: str
    summary: str
    ok: bool = True
    table: TableResult | None = None
    guardrail: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _schema_allowed(catalog: str, schema: str, settings: Settings) -> bool:
    fqn = f"{catalog}.{schema}".lower()
    return any(fqn == a or fqn.startswith(a + ".") or a == catalog.lower() for a in settings.allowed_schemas)


def _table(
    call_id: str, columns: list[str], rows: list[list[Any]], cap: int, settings: Settings
) -> TableResult:
    rows = mask_pii(columns, rows, settings.pii_columns)
    return TableResult(call_id=call_id, columns=columns, rows=rows[:cap], truncated=len(rows) >= cap)


def _to_model(columns: list[str], rows: list[list[Any]], extra: dict[str, Any] | None = None) -> str:
    payload = {
        "columns": columns,
        "row_count": len(rows),
        "rows": rows[:MAX_ROWS_TO_MODEL],
        "note": "rows truncated for the model" if len(rows) > MAX_ROWS_TO_MODEL else None,
        **(extra or {}),
    }
    return json.dumps(payload, default=str)


def execute_tool(
    name: str, args: dict[str, Any], call_id: str, backend: DataBackend, settings: Settings
) -> ToolOutcome:
    try:
        if name == "list_tables":
            if not _schema_allowed(args["catalog"], args["schema"], settings):
                raise GuardrailViolation(f"Schema {args['catalog']}.{args['schema']} is not allowed.")
            tables = backend.list_tables(args["catalog"], args["schema"])
            return ToolOutcome(json.dumps(tables), f"{len(tables)} tables")

        if name == "describe_table":
            fqn = args["full_name"].lower()
            if not any(fqn.startswith(a + ".") for a in settings.allowed_schemas):
                raise GuardrailViolation(f"Table {fqn} is outside the allowed schemas.")
            cols = backend.describe_table(fqn)
            return ToolOutcome(json.dumps(cols), f"{len(cols)} columns in {fqn}")

        if name == "run_sql":
            safe = validate_sql(args["sql"], settings.allowed_schemas, settings.max_rows)
            columns, rows = backend.run_sql(safe.sql)
            table = _table(call_id, columns, rows, settings.max_rows, settings)
            return ToolOutcome(
                _to_model(table.columns, table.rows, {"executed_sql": safe.sql}),
                f"{len(rows)} rows from {', '.join(safe.tables)}",
                table=table,
                extra={"executed_sql": safe.sql},
            )

        if name == "ask_genie":
            res = backend.ask_genie(args["question"])
            if res.get("sql"):
                # Genie's SQL is model-generated too: hold it to the same allowlist.
                validate_sql(res["sql"], settings.allowed_schemas, settings.max_rows)
            table = _table(call_id, res["columns"], res["rows"], settings.max_rows, settings)
            return ToolOutcome(
                _to_model(
                    table.columns, table.rows, {"genie_text": res.get("text"), "genie_sql": res.get("sql")}
                ),
                f"Genie returned {len(res['rows'])} rows",
                table=table,
                extra={"executed_sql": res.get("sql")},
            )

        return ToolOutcome(json.dumps({"error": f"Unknown tool {name}"}), f"unknown tool {name}", ok=False)

    except GuardrailViolation as e:
        return ToolOutcome(
            json.dumps({"error": "guardrail", "message": str(e)}),
            f"blocked: {e}",
            ok=False,
            guardrail=str(e),
        )
    except KeyError as e:
        return ToolOutcome(json.dumps({"error": f"missing argument {e}"}), f"missing argument {e}", ok=False)
    except Exception as e:  # warehouse / permission / network errors go back to the model
        msg = str(e).splitlines()[0][:300]
        return ToolOutcome(
            json.dumps({"error": "execution_failed", "message": msg}), f"failed: {msg}", ok=False
        )
