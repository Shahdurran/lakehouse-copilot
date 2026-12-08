"""`python -m backend` — the command Databricks Apps runs (see app.yaml)."""

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=int(os.getenv("DATABRICKS_APP_PORT", "8000")),
        proxy_headers=True,
        log_config=None,
    )
