"""Data backends the agent's tools run against.

`DatabricksBackend` talks to a real workspace *as the signed-in user*:
  * SQL Warehouse via databricks-sql-connector (access_token = OBO token)
  * Unity Catalog metadata via the Databricks SDK
  * Genie Conversational API via the Databricks SDK

`DemoBackend` mirrors the same interface over an in-memory SQLite copy of a
small slice of `samples.tpch`, so the app, the UI and the test-suite run with
zero credentials.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any, Protocol

import sqlglot
from sqlglot import exp

from .auth import UserContext
from .config import Settings


class DataBackend(Protocol):
    def run_sql(self, sql: str) -> tuple[list[str], list[list[Any]]]: ...
    def list_tables(self, catalog: str, schema: str) -> list[dict[str, str]]: ...
    def describe_table(self, full_name: str) -> list[dict[str, str]]: ...
    def ask_genie(self, question: str) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# Databricks (production)
# ---------------------------------------------------------------------------


class DatabricksBackend:
    def __init__(self, user: UserContext, settings: Settings):
        if not user.access_token:
            raise RuntimeError("DatabricksBackend requires the user's forwarded token")
        self._user = user
        self._s = settings
        self._ws = None

    @property
    def _host(self) -> str:
        host = self._s.databricks_host
        if not host:
            from databricks.sdk.core import Config

            host = Config().host or ""  # resolves from the Apps runtime environment
        return host.removeprefix("https://").rstrip("/")

    def _workspace(self):
        if self._ws is None:
            from databricks.sdk import WorkspaceClient

            # auth_type="pat" stops the SDK from picking up the app's service
            # principal credentials (DATABRICKS_CLIENT_ID/SECRET) from the env.
            self._ws = WorkspaceClient(
                host=f"https://{self._host}", token=self._user.access_token, auth_type="pat"
            )
        return self._ws

    def run_sql(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        from databricks import sql as dbsql

        with (
            dbsql.connect(
                server_hostname=self._host,
                http_path=f"/sql/1.0/warehouses/{self._s.warehouse_id}",
                access_token=self._user.access_token,
            ) as conn,
            conn.cursor() as cur,
        ):
            cur.execute(sql)
            columns = [d[0] for d in cur.description or []]
            rows = [list(r) for r in cur.fetchmany(self._s.max_rows)]
        return columns, rows

    def list_tables(self, catalog: str, schema: str) -> list[dict[str, str]]:
        tables = self._workspace().tables.list(catalog_name=catalog, schema_name=schema)
        return [{"name": t.full_name or "", "comment": t.comment or ""} for t in tables]

    def describe_table(self, full_name: str) -> list[dict[str, str]]:
        t = self._workspace().tables.get(full_name=full_name)
        return [
            {"name": c.name or "", "type": c.type_text or "", "comment": c.comment or ""}
            for c in (t.columns or [])
        ]

    def ask_genie(self, question: str) -> dict[str, Any]:
        if not self._s.genie_space_id:
            raise RuntimeError("No Genie space is configured for this app.")
        w = self._workspace()
        msg = w.genie.start_conversation_and_wait(
            self._s.genie_space_id, question, timeout=timedelta(seconds=90)
        )
        out: dict[str, Any] = {"text": None, "sql": None, "columns": [], "rows": []}
        for att in msg.attachments or []:
            if att.text and att.text.content:
                out["text"] = att.text.content
            if att.query:
                out["sql"] = att.query.query
                out["text"] = out["text"] or att.query.description
                res = w.genie.get_message_attachment_query_result(
                    self._s.genie_space_id, msg.conversation_id, msg.message_id, att.attachment_id
                )
                stmt = res.statement_response
                if stmt and stmt.manifest and stmt.manifest.schema:
                    out["columns"] = [c.name for c in stmt.manifest.schema.columns or []]
                if stmt and stmt.result:
                    out["rows"] = (stmt.result.data_array or [])[: self._s.max_rows]
        return out


# ---------------------------------------------------------------------------
# Demo (local / CI)
# ---------------------------------------------------------------------------

_DEMO_TABLES: dict[str, dict[str, Any]] = {
    "samples.tpch.region": {
        "columns": [("r_regionkey", "bigint", "Region key"), ("r_name", "string", "Region name")],
        "rows": [(0, "AFRICA"), (1, "AMERICA"), (2, "ASIA"), (3, "EUROPE"), (4, "MIDDLE EAST")],
    },
    "samples.tpch.nation": {
        "columns": [
            ("n_nationkey", "bigint", "Nation key"),
            ("n_name", "string", "Nation name"),
            ("n_regionkey", "bigint", "FK to region"),
        ],
        "rows": [
            (0, "ALGERIA", 0),
            (1, "ARGENTINA", 1),
            (2, "BRAZIL", 1),
            (3, "CANADA", 1),
            (6, "FRANCE", 3),
            (7, "GERMANY", 3),
            (8, "INDIA", 2),
            (12, "JAPAN", 2),
            (20, "SAUDI ARABIA", 4),
            (23, "UNITED KINGDOM", 3),
            (24, "UNITED STATES", 1),
        ],
    },
    "samples.tpch.customer": {
        "columns": [
            ("c_custkey", "bigint", "Customer key"),
            ("c_name", "string", "Customer name"),
            ("c_nationkey", "bigint", "FK to nation"),
            ("c_phone", "string", "Phone number (PII)"),
            ("c_mktsegment", "string", "Market segment"),
        ],
        "rows": [
            (1, "Customer#001", 24, "25-989-741-2988", "BUILDING"),
            (2, "Customer#002", 7, "23-768-687-3665", "AUTOMOBILE"),
            (3, "Customer#003", 8, "11-719-748-3364", "AUTOMOBILE"),
            (4, "Customer#004", 12, "14-128-190-5944", "MACHINERY"),
            (5, "Customer#005", 3, "13-750-942-6364", "HOUSEHOLD"),
            (6, "Customer#006", 23, "30-114-968-4951", "AUTOMOBILE"),
            (7, "Customer#007", 2, "28-190-982-9759", "AUTOMOBILE"),
            (8, "Customer#008", 6, "27-147-574-9335", "BUILDING"),
        ],
    },
    "samples.tpch.orders": {
        "columns": [
            ("o_orderkey", "bigint", "Order key"),
            ("o_custkey", "bigint", "FK to customer"),
            ("o_orderstatus", "string", "F=fulfilled, O=open, P=partial"),
            ("o_totalprice", "decimal(18,2)", "Order total"),
            ("o_orderdate", "date", "Order date"),
        ],
        "rows": [
            (1, 1, "O", 173665.47, "1996-01-02"),
            (2, 2, "O", 46929.18, "1996-12-01"),
            (3, 3, "F", 193846.25, "1993-10-14"),
            (4, 4, "O", 32151.78, "1995-10-11"),
            (5, 5, "F", 144659.20, "1994-07-30"),
            (6, 6, "F", 58749.59, "1992-02-21"),
            (7, 7, "O", 252004.18, "1996-01-10"),
            (8, 8, "O", 208660.75, "1998-07-16"),
            (9, 1, "F", 163243.98, "1993-07-21"),
            (10, 3, "P", 58111.00, "1995-02-23"),
            (11, 7, "F", 225364.01, "1994-11-05"),
            (12, 2, "O", 98710.44, "1997-03-14"),
        ],
    },
}


def _strip_qualifiers(sql: str) -> str:
    """Rewrite samples.tpch.orders -> tpch__orders and transpile to SQLite."""
    tree = sqlglot.parse_one(sql, read="databricks")
    for t in tree.find_all(exp.Table):
        if t.db:
            t.set("this", exp.to_identifier(f"{t.db}__{t.name}"))
            t.set("db", None)
            t.set("catalog", None)
    return tree.sql(dialect="sqlite")


class DemoBackend:
    def __init__(self) -> None:
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        for fqn, spec in _DEMO_TABLES.items():
            _, schema, name = fqn.split(".")
            cols = ", ".join(c[0] for c in spec["columns"])
            marks = ", ".join("?" for _ in spec["columns"])
            self._conn.execute(f"CREATE TABLE {schema}__{name} ({cols})")
            self._conn.executemany(f"INSERT INTO {schema}__{name} VALUES ({marks})", spec["rows"])

    def run_sql(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        cur = self._conn.execute(_strip_qualifiers(sql))
        columns = [d[0] for d in cur.description or []]
        return columns, [list(r) for r in cur.fetchall()]

    def list_tables(self, catalog: str, schema: str) -> list[dict[str, str]]:
        prefix = f"{catalog}.{schema}.".lower()
        return [{"name": k, "comment": ""} for k in _DEMO_TABLES if k.startswith(prefix)]

    def describe_table(self, full_name: str) -> list[dict[str, str]]:
        spec = _DEMO_TABLES.get(full_name.lower())
        if not spec:
            raise LookupError(f"Table {full_name} not found or not accessible.")
        return [{"name": n, "type": t, "comment": c} for n, t, c in spec["columns"]]

    def ask_genie(self, question: str) -> dict[str, Any]:
        sql = (
            "SELECT o_orderstatus AS status, COUNT(*) AS orders "
            "FROM samples.tpch.orders GROUP BY o_orderstatus ORDER BY orders DESC"
        )
        cols, rows = self.run_sql(sql)
        return {
            "text": "Order count by status (demo Genie space).",
            "sql": sql,
            "columns": cols,
            "rows": rows,
        }


_demo_singleton: DemoBackend | None = None


def get_backend(user: UserContext, settings: Settings) -> DataBackend:
    global _demo_singleton
    if settings.is_databricks:
        return DatabricksBackend(user, settings)
    if _demo_singleton is None:
        _demo_singleton = DemoBackend()
    return _demo_singleton
