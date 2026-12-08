"""Runtime configuration.

Values come from environment variables. In a Databricks App, resource-backed
values (warehouse, serving endpoint, Genie space) are injected through
`valueFrom` in app.yaml, so no IDs are hard-coded in source.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _csv(value: str | None) -> list[str]:
    return [v.strip().lower() for v in (value or "").split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    # "databricks" = real workspace (OBO auth, SQL warehouse, Model Serving, Genie)
    # "demo"       = local SQLite + scripted LLM, no credentials needed
    mode: str = field(default_factory=lambda: os.getenv("APP_MODE", "demo").lower())

    databricks_host: str = field(default_factory=lambda: os.getenv("DATABRICKS_HOST", ""))
    warehouse_id: str = field(default_factory=lambda: os.getenv("DATABRICKS_WAREHOUSE_ID", ""))
    serving_endpoint: str = field(
        default_factory=lambda: os.getenv("SERVING_ENDPOINT", "databricks-claude-sonnet-4")
    )
    genie_space_id: str = field(default_factory=lambda: os.getenv("GENIE_SPACE_ID", ""))

    # Guardrails
    allowed_schemas: list[str] = field(
        default_factory=lambda: _csv(os.getenv("ALLOWED_SCHEMAS", "samples.tpch,main"))
    )
    max_rows: int = field(default_factory=lambda: int(os.getenv("MAX_ROWS", "200")))
    max_agent_steps: int = field(default_factory=lambda: int(os.getenv("MAX_AGENT_STEPS", "6")))
    max_question_chars: int = field(default_factory=lambda: int(os.getenv("MAX_QUESTION_CHARS", "2000")))
    pii_columns: list[str] = field(
        default_factory=lambda: _csv(os.getenv("PII_COLUMNS", "email,phone,c_phone,ssn"))
    )

    @property
    def is_databricks(self) -> bool:
        return self.mode == "databricks"


@lru_cache
def get_settings() -> Settings:
    return Settings()
