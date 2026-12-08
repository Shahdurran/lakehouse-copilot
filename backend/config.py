"""Runtime configuration.

Values come from environment variables. In a Databricks App, resource-backed
values (warehouse, Genie space) are injected through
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
    # "databricks" = real workspace (OBO auth, SQL warehouse, Unity Gateway, Genie)
    # "demo"       = local SQLite + scripted LLM, no credentials needed
    mode: str = field(default_factory=lambda: os.getenv("APP_MODE", "demo").lower())

    databricks_host: str = field(default_factory=lambda: os.getenv("DATABRICKS_HOST", ""))
    warehouse_id: str = field(default_factory=lambda: os.getenv("DATABRICKS_WAREHOUSE_ID", ""))
    # Unity Gateway model service: a foundation model addressed by its Unity Catalog name.
    model_service: str = field(
        default_factory=lambda: os.getenv("MODEL_SERVICE", "system.ai.claude-sonnet-4-5")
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

    @property
    def workspace_host(self) -> str:
        """Bare workspace hostname, e.g. dbc-123.cloud.databricks.com."""
        host = self.databricks_host
        if not host:
            from databricks.sdk.core import Config

            host = Config().host or ""  # resolves from the Apps runtime environment
        return host.removeprefix("https://").rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
