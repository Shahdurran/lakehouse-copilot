"""The agent loop: plan -> call tools -> validate -> answer.

Design choices
  * Bounded: hard cap on steps and on repair attempts; never loops forever.
  * Structured finish: the model must call `final_answer`; its arguments are
    parsed into `AgentAnswer` (Pydantic) and checked for grounding. Failures
    are returned to the model as tool errors so it can repair, up to
    MAX_REPAIRS times.
  * Errors are data: tool and guardrail failures go back to the model as
    tool results instead of crashing the request.
  * Every step is recorded in a trace the UI renders, so a reviewer can see
    exactly which SQL ran, what was blocked and why.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from pydantic import ValidationError

from .config import Settings
from .data import DataBackend
from .guardrails import check_grounding
from .llm import LLM
from .schemas import AgentAnswer, ChatTurn, TableResult, TraceEvent
from .tools import DATA_TOOLS, TOOL_SPECS, execute_tool

log = logging.getLogger("lakehouse_copilot.agent")

MAX_REPAIRS = 2

SYSTEM_PROMPT = """You are Lakehouse Copilot, a data analyst for Databricks users.

Rules:
- Answer only from data you retrieved with tools in this conversation. Never invent numbers.
- Inspect a table with describe_table before writing SQL against it.
- Write ONE read-only Databricks SQL SELECT per run_sql call. Always fully qualify tables
  as catalog.schema.table. Allowed schemas: {allowed}.
- If a tool returns an error, read it, fix the cause and try again. Do not repeat a failing call unchanged.
- Prefer ask_genie for business KPI questions when a Genie space is available.
- Finish by calling final_answer exactly once. Every tool result contains a "call_id" field;
  list in `sources` the exact call_id values of the results that support your answer.
  Use confidence "low" when the data is partial or ambiguous.
- If the question cannot be answered with the available data, say so plainly.
"""


class AgentResult:
    def __init__(self) -> None:
        self.answer: AgentAnswer | None = None
        self.tables: list[TableResult] = []
        self.trace: list[TraceEvent] = []


def run_agent(
    question: str,
    history: list[ChatTurn],
    backend: DataBackend,
    llm: LLM,
    settings: Settings,
) -> AgentResult:
    result = AgentResult()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(allowed=", ".join(settings.allowed_schemas))},
        *[t.model_dump() for t in history[-10:]],
        {"role": "user", "content": question},
    ]
    executed: set[str] = set()
    data_calls: set[str] = set()
    repairs = 0

    for step in range(1, settings.max_agent_steps + 1):
        reply = llm.complete(messages, TOOL_SPECS)
        messages.append(reply.to_openai())

        if not reply.tool_calls:
            # Model answered in prose instead of the structured tool. Nudge once per repair budget.
            repairs += 1
            result.trace.append(
                TraceEvent(
                    step=step,
                    kind="retry",
                    name="structured_output",
                    summary="Model replied without final_answer; asked to use it.",
                )
            )
            if repairs > MAX_REPAIRS:
                break
            messages.append({"role": "user", "content": "Respond by calling the final_answer tool."})
            continue

        for call in reply.tool_calls:
            try:
                args = json.loads(call.arguments or "{}")
            except json.JSONDecodeError:
                args = None

            if call.name == "final_answer":
                problems: list[str]
                answer: AgentAnswer | None = None
                if args is None:
                    problems = ["arguments were not valid JSON"]
                else:
                    try:
                        answer = AgentAnswer.model_validate(args)
                        problems = check_grounding(answer, executed, data_calls)
                    except ValidationError as e:
                        problems = [f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()]

                if answer is not None and not problems:
                    result.answer = answer
                    return result

                repairs += 1
                result.trace.append(
                    TraceEvent(
                        step=step,
                        kind="retry",
                        name="final_answer",
                        call_id=call.id,
                        summary="; ".join(problems),
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"error": "invalid_final_answer", "problems": problems}),
                    }
                )
                if repairs > MAX_REPAIRS:
                    return _fallback(result, "The model could not produce a valid, grounded answer.")
                continue

            t0 = time.perf_counter()
            if args is None:
                outcome_content = json.dumps({"error": "arguments were not valid JSON"})
                result.trace.append(
                    TraceEvent(
                        step=step,
                        kind="error",
                        name=call.name,
                        call_id=call.id,
                        summary="invalid JSON arguments",
                    )
                )
                messages.append({"role": "tool", "tool_call_id": call.id, "content": outcome_content})
                continue

            outcome = execute_tool(call.name, args, call.id, backend, settings)
            latency = int((time.perf_counter() - t0) * 1000)
            executed.add(call.id)
            if outcome.ok and call.name in DATA_TOOLS:
                data_calls.add(call.id)
            if outcome.table:
                result.tables.append(outcome.table)

            shown_args = dict(args)
            if outcome.extra.get("executed_sql") and call.name == "run_sql":
                shown_args["executed_sql"] = outcome.extra["executed_sql"]
            result.trace.append(
                TraceEvent(
                    step=step,
                    kind="guardrail" if outcome.guardrail else ("tool_call" if outcome.ok else "error"),
                    name=call.name,
                    call_id=call.id,
                    arguments=shown_args,
                    summary=outcome.summary,
                    latency_ms=latency,
                )
            )
            log.info(
                "tool=%s ok=%s latency_ms=%d summary=%s", call.name, outcome.ok, latency, outcome.summary
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": _with_call_id(call.id, outcome.model_content),
                }
            )

    return _fallback(result, "I couldn't finish within the step budget. Try a narrower question.")


def _with_call_id(call_id: str, content: str) -> str:
    """Put the call id inside the tool result so the model can cite it in `sources`.

    Many models never see the tool_call_id metadata, only the content, so without
    this they cannot produce a grounded answer.
    """
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        payload = content
    if isinstance(payload, dict):
        return json.dumps({"call_id": call_id, **payload}, default=str)
    return json.dumps({"call_id": call_id, "result": payload}, default=str)


def _fallback(result: AgentResult, message: str) -> AgentResult:
    result.answer = AgentAnswer(answer=message, confidence="low", sources=[])
    return result
