"""Pydantic contracts for the API and for the agent's structured output."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class AgentAnswer(BaseModel):
    """The only shape the model is allowed to finish with.

    Delivered through the `final_answer` tool, validated here, and rejected
    (with the validation error fed back to the model) if it does not conform.
    """

    answer: str = Field(min_length=1, max_length=4000, description="Plain-language answer.")
    confidence: Literal["high", "medium", "low"]
    sources: list[str] = Field(
        default_factory=list,
        description="IDs of the tool calls whose results support the answer.",
    )
    sql: str | None = Field(default=None, description="The SQL the answer is based on, if any.")
    follow_ups: list[str] = Field(default_factory=list, max_length=3)

    @field_validator("answer")
    @classmethod
    def no_empty_answer(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("answer must not be blank")
        return v.strip()


class TraceEvent(BaseModel):
    step: int
    kind: Literal["tool_call", "guardrail", "retry", "error"]
    name: str
    call_id: str | None = None
    arguments: dict[str, Any] | None = None
    summary: str
    latency_ms: int | None = None


class TableResult(BaseModel):
    call_id: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False


class ChatResponse(BaseModel):
    request_id: str
    answer: AgentAnswer
    tables: list[TableResult] = Field(default_factory=list)
    trace: list[TraceEvent] = Field(default_factory=list)
    model: str
    total_latency_ms: int


class Me(BaseModel):
    email: str
    user_name: str
    mode: str
