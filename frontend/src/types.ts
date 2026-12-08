// Mirrors backend/schemas.py. Keep in sync.

export type Confidence = "high" | "medium" | "low";

export interface AgentAnswer {
  answer: string;
  confidence: Confidence;
  sources: string[];
  sql: string | null;
  follow_ups: string[];
}

export interface TraceEvent {
  step: number;
  kind: "tool_call" | "guardrail" | "retry" | "error";
  name: string;
  call_id: string | null;
  arguments: Record<string, unknown> | null;
  summary: string;
  latency_ms: number | null;
}

export interface TableResult {
  call_id: string;
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
}

export interface ChatResponse {
  request_id: string;
  answer: AgentAnswer;
  tables: TableResult[];
  trace: TraceEvent[];
  model: string;
  total_latency_ms: number;
}

export interface Me {
  email: string;
  user_name: string;
  mode: string;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}
