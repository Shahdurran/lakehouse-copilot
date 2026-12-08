import json

from backend.agent import run_agent
from backend.config import Settings
from backend.data import DemoBackend
from backend.llm import AssistantMessage, ScriptedLLM, ToolCall

SETTINGS = Settings(mode="demo", allowed_schemas=["samples.tpch"], max_rows=50, max_agent_steps=6)


class FakeLLM:
    """Replays a fixed list of assistant messages."""

    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def complete(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


def call(i, name, **args):
    return AssistantMessage(None, [ToolCall(f"c{i}", name, json.dumps(args))])


def test_scripted_happy_path_with_self_correction():
    r = run_agent("revenue by nation", [], DemoBackend(), ScriptedLLM(), SETTINGS)
    kinds = [e.kind for e in r.trace]
    assert "guardrail" in kinds, "the deliberately unqualified SQL must be blocked"
    assert r.answer.confidence == "high"
    assert r.tables and r.tables[0].columns == ["nation", "revenue"]
    revenues = [row[1] for row in r.tables[0].rows]
    assert revenues == sorted(revenues, reverse=True)
    assert r.tables[0].rows[0][0] == "BRAZIL"  # customer 7: 252,004.18 + 225,364.01
    assert r.answer.sources == [r.tables[0].call_id]


def test_pii_is_masked_before_model_and_ui():
    r = run_agent("automobile customers phone", [], DemoBackend(), ScriptedLLM(), SETTINGS)
    phones = [row[2] for row in r.tables[0].rows]
    assert all(p.startswith("***") for p in phones)


def test_invalid_final_answer_is_repaired():
    llm = FakeLLM(
        [
            call(1, "run_sql", sql="SELECT COUNT(*) AS n FROM samples.tpch.orders", purpose="count"),
            call(2, "final_answer", answer="12 orders", confidence="certain", sources=["c1"]),  # bad enum
            call(3, "final_answer", answer="12 orders", confidence="high", sources=["nope"]),  # ungrounded
            call(4, "final_answer", answer="There are 12 orders.", confidence="high", sources=["c1"]),
        ]
    )
    r = run_agent("how many orders", [], DemoBackend(), llm, SETTINGS)
    assert r.answer.answer == "There are 12 orders."
    assert [e.kind for e in r.trace].count("retry") == 2
    # the validation error was fed back to the model as a tool result
    assert any("invalid_final_answer" in (m.get("content") or "") for m in llm.seen[2])


def test_repair_budget_exhausted_returns_low_confidence():
    bad = [call(i, "final_answer", answer="x", confidence="high", sources=["ghost"]) for i in range(5)]
    r = run_agent("q", [], DemoBackend(), FakeLLM(bad), SETTINGS)
    assert r.answer.confidence == "low"


def test_step_budget():
    loop = [call(i, "describe_table", full_name="samples.tpch.orders") for i in range(10)]
    r = run_agent("q", [], DemoBackend(), FakeLLM(loop), SETTINGS)
    assert r.answer.confidence == "low"
    assert len(r.trace) == SETTINGS.max_agent_steps


def test_tool_errors_go_back_to_model_not_user():
    llm = FakeLLM(
        [
            call(1, "run_sql", sql="SELECT nope FROM samples.tpch.orders", purpose="x"),
            call(2, "final_answer", answer="Couldn't find that column.", confidence="low", sources=["c1"]),
        ]
    )
    r = run_agent("q", [], DemoBackend(), llm, SETTINGS)
    assert r.trace[0].kind == "error"
    assert "execution_failed" in llm.seen[1][-1]["content"]


def test_genie_path():
    r = run_agent("genie: order KPIs", [], DemoBackend(), ScriptedLLM(), SETTINGS)
    assert r.trace[0].name == "ask_genie"
    assert r.answer.sql and "samples.tpch.orders" in r.answer.sql


def test_tool_results_expose_call_id_for_citation():
    llm = FakeLLM(
        [
            call(1, "describe_table", full_name="samples.tpch.orders"),
            call(2, "run_sql", sql="SELECT COUNT(*) AS n FROM samples.tpch.orders", purpose="count"),
            call(3, "final_answer", answer="12 orders.", confidence="high", sources=["c2"]),
        ]
    )
    run_agent("how many orders", [], DemoBackend(), llm, SETTINGS)
    tool_msgs = [m for m in llm.seen[-1] if m["role"] == "tool"]
    assert [json.loads(m["content"])["call_id"] for m in tool_msgs] == ["c1", "c2"]
