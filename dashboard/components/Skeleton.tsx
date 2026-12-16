export function Skel({ h = 16, w = "100%", r }: { h?: number; w?: number | string; r?: number }) {
  return <div className="skel" style={{ height: h, width: w, borderRadius: r }} aria-hidden="true" />;
}

export function SkeletonCard({ rows = 3, chart = false }: { rows?: number; chart?: boolean }) {
  return (
    <div className="card" aria-busy="true">
      <Skel h={18} w="38%" />
      <div style={{ display: "grid", gap: 10, marginTop: 18 }}>
        {chart ? <Skel h={220} r={12} /> : Array.from({ length: rows }, (_, i) => <Skel key={i} h={14} w={`${92 - i * 11}%`} />)}
      </div>
    </div>
  );
}

export function SkeletonPage({ kpis = 4 }: { kpis?: number }) {
  return (
    <div className="stack-lg" role="status" aria-label="Loading">
      <div><Skel h={36} w="34%" /><div style={{ marginTop: 10 }}><Skel h={14} w="52%" /></div></div>
      <div className="kpis">{Array.from({ length: kpis }, (_, i) => <div key={i} className="kpi"><Skel h={12} w="50%" /><div style={{ marginTop: 10 }}><Skel h={24} w="70%" /></div></div>)}</div>
      <SkeletonCard chart />
      <SkeletonCard rows={4} />
    </div>
  );
}
