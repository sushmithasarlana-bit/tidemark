/** Shared Recharts tooltip: a small paper card with a label and one line per series. */
export default function ChartTooltip({ active, payload, label, title, line }: { active?: boolean; payload?: any[]; label?: any; title: (l: any) => string; line: (name: string, v: number, p: any) => [string, string] | null }) {
  if (!active || !payload?.length) return null;
  const rows = payload.map((p) => (p.value == null ? null : line(String(p.dataKey), Number(p.value), p))).filter(Boolean) as [string, string][];
  if (!rows.length) return null;
  return (
    <div style={{ background: "var(--card)", border: "1px solid var(--rule)", borderRadius: 10, padding: "8px 11px", boxShadow: "0 10px 30px -12px rgba(0,0,0,.35)", fontSize: 12.5 }}>
      <div style={{ color: "var(--faint)", marginBottom: 3 }}>{title(label)}</div>
      {rows.map(([k, v]) => <div key={k} style={{ display: "flex", justifyContent: "space-between", gap: 18 }}><span>{k}</span><b className="mono" style={{ fontWeight: 500 }}>{v}</b></div>)}
    </div>
  );
}
