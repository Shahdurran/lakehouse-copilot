import { useState } from "react";
import { formatCell, toCsv } from "./format";
import type { ChatResponse, TableResult, TraceEvent } from "./types";

export function ResultTable({ table }: { table: TableResult }) {
  const download = () => {
    const blob = new Blob([toCsv(table.columns, table.rows)], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = Object.assign(document.createElement("a"), { href: url, download: `${table.call_id}.csv` });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="table-wrap">
      <div className="table-head">
        <span>
          {table.rows.length} row{table.rows.length === 1 ? "" : "s"}
          {table.truncated && " (limit reached)"}
        </span>
        <button className="link" onClick={download}>
          Download CSV
        </button>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              {table.columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((r, i) => (
              <tr key={i}>
                {r.map((v, j) => (
                  <td key={j} className={typeof v === "number" ? "num" : ""}>
                    {formatCell(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const KIND_LABEL: Record<TraceEvent["kind"], string> = {
  tool_call: "tool",
  guardrail: "blocked",
  retry: "repair",
  error: "error",
};

export function Trace({ events }: { events: TraceEvent[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!events.length) return null;
  return (
    <ol className="trace">
      {events.map((e, i) => (
        <li key={i} className={`trace-item ${e.kind}`}>
          <button className="trace-row" onClick={() => setOpen(open === i ? null : i)}>
            <span className={`badge ${e.kind}`}>{KIND_LABEL[e.kind]}</span>
            <code>{e.name}</code>
            <span className="trace-summary">{e.summary}</span>
            {e.latency_ms !== null && <span className="muted">{e.latency_ms} ms</span>}
          </button>
          {open === i && e.arguments && <pre>{JSON.stringify(e.arguments, null, 2)}</pre>}
        </li>
      ))}
    </ol>
  );
}

export function AnswerCard({ res, onFollowUp }: { res: ChatResponse; onFollowUp: (q: string) => void }) {
  const [tab, setTab] = useState<"data" | "sql" | "trace">("data");
  const a = res.answer;
  return (
    <div className="answer">
      <p className="answer-text">{a.answer}</p>
      <div className="meta">
        <span className={`confidence ${a.confidence}`}>{a.confidence} confidence</span>
        <span className="muted">
          {res.model} · {res.total_latency_ms} ms · req {res.request_id}
        </span>
      </div>
      <div className="tabs" role="tablist">
        {(["data", "sql", "trace"] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
            {t === "data" ? `Data (${res.tables.length})` : t === "sql" ? "SQL" : `Agent trace (${res.trace.length})`}
          </button>
        ))}
      </div>
      {tab === "data" &&
        (res.tables.length ? res.tables.map((t) => <ResultTable key={t.call_id} table={t} />) : <p className="muted">No data returned.</p>)}
      {tab === "sql" && (a.sql ? <pre className="sql">{a.sql}</pre> : <p className="muted">No SQL for this answer.</p>)}
      {tab === "trace" && <Trace events={res.trace} />}
      {a.follow_ups.length > 0 && (
        <div className="chips">
          {a.follow_ups.map((f) => (
            <button key={f} className="chip" onClick={() => onFollowUp(f)}>
              {f}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
