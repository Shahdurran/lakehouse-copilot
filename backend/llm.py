"""LLM clients.

`GatewayLLM` calls a foundation model through Databricks Unity Gateway, the
OpenAI-compatible endpoint at /ai-gateway/mlflow/v1, addressing the model by
its Unity Catalog name (e.g. system.ai.claude-sonnet-4-5). It authenticates
with the signed-in user's forwarded token (scope `ai-gateway`), so model usage
is governed and attributed per user, exactly like data access.

`ScriptedLLM` is a deterministic stand-in used in demo mode and in tests. It
emits real tool calls, including one deliberately bad SQL query, so the
guardrail -> self-correction path is visible without any credentials.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from .auth import UserContext
from .config import Settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string as returned by the model


@dataclass
class AssistantMessage:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)

    def to_openai(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": t.id, "type": "function", "function": {"name": t.name, "arguments": t.arguments}}
                for t in self.tool_calls
            ]
        return msg


class LLM(Protocol):
    name: str

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> AssistantMessage: ...


def _text(content: Any) -> str | None:
    """Normalize message content: reasoning models (e.g. GPT OSS) return a list of
    typed blocks instead of a string. Keep only the visible text blocks."""
    if content is None or isinstance(content, str):
        return content
    parts = []
    for block in content:
        b = block if isinstance(block, dict) else getattr(block, "__dict__", {})
        if b.get("type") == "text" and b.get("text"):
            parts.append(b["text"])
    return "\n".join(parts) or None


class GatewayLLM:
    def __init__(self, settings: Settings, user: UserContext):
        from openai import OpenAI

        if not user.access_token:
            raise RuntimeError("GatewayLLM requires the user's forwarded token")
        self.name = settings.model_service
        self._client = OpenAI(
            api_key=user.access_token,
            base_url=f"https://{settings.workspace_host}/ai-gateway/mlflow/v1",
        )

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> AssistantMessage:
        resp = self._client.chat.completions.create(
            model=self.name,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            temperature=0,
            max_tokens=1500,
        )
        m = resp.choices[0].message
        calls = [
            ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments or "{}")
            for tc in (m.tool_calls or [])
        ]
        return AssistantMessage(content=_text(m.content), tool_calls=calls)


# ---------------------------------------------------------------------------
# Scripted LLM (demo + tests)
# ---------------------------------------------------------------------------

_PLANS: list[tuple[re.Pattern[str], dict[str, str]]] = [
    (
        re.compile(r"revenue|sales|nation|countr", re.I),
        {
            "table": "samples.tpch.orders",
            "bad_sql": "SELECT n_name, SUM(o_totalprice) FROM orders JOIN nation GROUP BY 1",
            "sql": (
                "SELECT n.n_name AS nation, ROUND(SUM(o.o_totalprice), 2) AS revenue "
                "FROM samples.tpch.orders o "
                "JOIN samples.tpch.customer c ON o.o_custkey = c.c_custkey "
                "JOIN samples.tpch.nation n ON c.c_nationkey = n.n_nationkey "
                "GROUP BY n.n_name ORDER BY revenue DESC"
            ),
            "lead": "Revenue by customer nation",
        },
    ),
    (
        re.compile(r"customer|phone|contact", re.I),
        {
            "table": "samples.tpch.customer",
            "sql": (
                "SELECT c_name, c_mktsegment, c_phone FROM samples.tpch.customer "
                "WHERE c_mktsegment = 'AUTOMOBILE' ORDER BY c_name"
            ),
            "lead": "Customers in the AUTOMOBILE segment (phone numbers are masked)",
        },
    ),
    (
        re.compile(r".*", re.S),
        {
            "table": "samples.tpch.orders",
            "sql": (
                "SELECT o_orderstatus AS status, COUNT(*) AS orders, "
                "ROUND(AVG(o_totalprice), 2) AS avg_value FROM samples.tpch.orders "
                "GROUP BY o_orderstatus ORDER BY orders DESC"
            ),
            "lead": "Orders by status",
        },
    ),
]


class ScriptedLLM:
    name = "scripted-demo-llm"

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> AssistantMessage:
        question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        n = len(tool_msgs)

        if re.search(r"genie|kpi", question, re.I):
            if n == 0:
                return self._call("ask_genie", {"question": question}, n)
            return self._final(tool_msgs[-1], "Genie answered from the curated space", n)

        plan = next(p for rx, p in _PLANS if rx.search(question))
        if n == 0:
            return self._call("describe_table", {"full_name": plan["table"]}, n)
        if n == 1 and "bad_sql" in plan:
            return self._call("run_sql", {"sql": plan["bad_sql"], "purpose": plan["lead"]}, n)
        last = json.loads(tool_msgs[-1]["content"])
        if isinstance(last, dict) and last.get("error"):
            return self._call("run_sql", {"sql": plan["sql"], "purpose": plan["lead"]}, n)
        if "executed_sql" not in (last if isinstance(last, dict) else {}):
            return self._call("run_sql", {"sql": plan["sql"], "purpose": plan["lead"]}, n)
        return self._final(tool_msgs[-1], plan["lead"], n)

    @staticmethod
    def _call(name: str, args: dict[str, Any], n: int) -> AssistantMessage:
        return AssistantMessage(None, [ToolCall(f"call_{n + 1}", name, json.dumps(args))])

    @staticmethod
    def _final(tool_msg: dict[str, Any], lead: str, n: int) -> AssistantMessage:
        data = json.loads(tool_msg["content"])
        rows = data.get("rows", [])[:3]

        def fmt(v: Any) -> str:
            return f"{v:,.2f}" if isinstance(v, float) else str(v)

        top = "; ".join(" ".join(fmt(v) for v in r) for r in rows)
        answer = {
            "answer": f"{lead}. Top results: {top}." if top else f"{lead}: no rows returned.",
            "confidence": "high" if rows else "low",
            "sources": [tool_msg["tool_call_id"]],
            "sql": data.get("executed_sql") or data.get("genie_sql"),
            "follow_ups": ["Break this down by year?", "Show only fulfilled orders?"],
        }
        return AssistantMessage(None, [ToolCall(f"call_{n + 1}", "final_answer", json.dumps(answer))])


def get_llm(settings: Settings, user: UserContext) -> LLM:
    return GatewayLLM(settings, user) if settings.is_databricks else ScriptedLLM()
