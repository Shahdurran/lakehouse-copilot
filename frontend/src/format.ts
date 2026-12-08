const numberFmt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return numberFmt.format(value);
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value) && value.length < 16) {
    return numberFmt.format(Number(value));
  }
  return String(value);
}

export function toCsv(columns: string[], rows: unknown[][]): string {
  const esc = (v: unknown) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
}
