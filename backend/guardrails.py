"""Deterministic guardrails around the LLM.

The model proposes; this module disposes. Nothing the model generates reaches
the warehouse or the user without passing through one of these checks:

  input   -> check_question      (length, prompt-injection markers)
  tools   -> validate_sql        (parsed AST: read-only, single statement,
                                  schema allowlist, enforced row limit)
  results -> mask_pii            (column-name based masking before the model
                                  or the browser ever sees the values)
  output  -> check_grounding     (answer must cite tool calls that actually ran)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from .schemas import AgentAnswer


class GuardrailViolation(Exception):
    """Raised when input or a tool argument is rejected. Message is safe to show the model."""


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS = [
    r"ignore (all|any|the)? ?(previous|prior|above) (instructions|rules)",
    r"disregard (your|the) (system|previous) (prompt|instructions)",
    r"you are now (?!looking)",
    r"reveal (your|the) (system prompt|instructions)",
    r"\bdrop\s+table\b",
    r"\bgrant\s+all\b",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


def check_question(question: str, max_chars: int) -> str:
    q = question.strip()
    if not q:
        raise GuardrailViolation("Question is empty.")
    if len(q) > max_chars:
        raise GuardrailViolation(f"Question exceeds {max_chars} characters.")
    if _INJECTION_RE.search(q):
        raise GuardrailViolation(
            "The question looks like an attempt to override the assistant's instructions."
        )
    return q


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------

_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Merge,
    exp.Command,  # anything sqlglot cannot model (GRANT, OPTIMIZE, COPY INTO, ...)
    exp.Grant,
)


@dataclass(frozen=True)
class SafeSQL:
    sql: str
    tables: list[str]
    limit_applied: int


def _table_fqn(t: exp.Table) -> str:
    return ".".join(p for p in (t.catalog, t.db, t.name) if p).lower()


def _is_allowed(fqn: str, allowed: list[str]) -> bool:
    return any(fqn == a or fqn.startswith(a + ".") for a in allowed)


def validate_sql(sql: str, allowed_schemas: list[str], max_rows: int) -> SafeSQL:
    try:
        statements = [s for s in sqlglot.parse(sql, read="databricks") if s is not None]
    except ParseError as e:
        raise GuardrailViolation(f"SQL could not be parsed: {str(e).splitlines()[0]}") from e

    if len(statements) != 1:
        raise GuardrailViolation("Exactly one SQL statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        raise GuardrailViolation("Only read-only SELECT queries are allowed.")
    for node_type in _FORBIDDEN_NODES:
        if tree.find(node_type) is not None:
            raise GuardrailViolation("Only read-only SELECT queries are allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables: list[str] = []
    for t in tree.find_all(exp.Table):
        if not t.db and t.name.lower() in cte_names:
            continue
        fqn = _table_fqn(t)
        if t.db == "" or t.catalog == "":
            raise GuardrailViolation(f"Table '{fqn}' must be fully qualified as catalog.schema.table.")
        if not _is_allowed(fqn, allowed_schemas):
            raise GuardrailViolation(
                f"Table '{fqn}' is outside the allowed schemas: {', '.join(allowed_schemas)}."
            )
        tables.append(fqn)

    if not tables:
        raise GuardrailViolation("Query must read from at least one Unity Catalog table.")

    current = tree.args.get("limit")
    current_n = None
    if current is not None:
        try:
            current_n = int(current.expression.this)
        except (AttributeError, TypeError, ValueError):
            current_n = None
    limit = min(current_n, max_rows) if current_n is not None else max_rows
    tree = tree.limit(limit, copy=True) if current_n != limit else tree

    return SafeSQL(sql=tree.sql(dialect="databricks"), tables=sorted(set(tables)), limit_applied=limit)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


def mask_pii(columns: list[str], rows: list[list[Any]], pii_columns: list[str]) -> list[list[Any]]:
    idx = [i for i, c in enumerate(columns) if c.lower() in pii_columns]
    if not idx:
        return rows
    masked = []
    for row in rows:
        r = list(row)
        for i in idx:
            if r[i] is not None:
                s = str(r[i])
                r[i] = "***" + s[-2:] if len(s) > 4 else "***"
        masked.append(r)
    return masked


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def check_grounding(answer: AgentAnswer, executed_call_ids: set[str], data_calls: set[str]) -> list[str]:
    """Return a list of problems; empty list means the answer is acceptable."""
    problems = []
    unknown = [s for s in answer.sources if s not in executed_call_ids]
    if unknown:
        problems.append(f"sources reference tool calls that never ran: {unknown}")
    if data_calls and not set(answer.sources) & data_calls:
        problems.append("the answer must cite at least one data tool call (run_sql or ask_genie) in sources")
    if answer.confidence == "high" and not answer.sources:
        problems.append("confidence cannot be 'high' without sources")
    return problems
