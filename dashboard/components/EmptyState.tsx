type Kind = "chart" | "ledger" | "boat" | "wave";

/** Small inline illustrations in the palette; they inherit colour from CSS variables. */
function Art({ kind }: { kind: Kind }) {
  const line = { stroke: "var(--muted)", strokeWidth: 1.6, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, fill: "none" };
  const teal = { stroke: "var(--teal)", strokeWidth: 2, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, fill: "none" };
  return (
    <svg viewBox="0 0 120 84" role="img" aria-hidden="true">
      <ellipse cx="60" cy="74" rx="42" ry="5" fill="var(--tint)" />
      {kind === "chart" && (<>
        <rect x="20" y="10" width="80" height="58" rx="8" {...line} fill="var(--card)" />
        <path d="M30 52c10-2 14-14 24-14s12 10 22 6 10-16 14-18" {...teal} strokeDasharray="1 5" />
        <path d="M30 58h60" {...line} />
      </>)}
      {kind === "ledger" && (<>
        <rect x="28" y="8" width="64" height="62" rx="8" {...line} fill="var(--card)" />
        <path d="M40 24h40M40 36h40M40 48h24" {...line} />
        <circle cx="84" cy="52" r="9" {...teal} fill="var(--card)" />
        <path d="m80 52 3 3 5-6" {...teal} />
      </>)}
      {kind === "boat" && (<>
        <path d="M22 54h76c-4 10-12 14-22 14H44c-10 0-18-4-22-14z" {...line} fill="var(--card)" />
        <path d="M60 14v38M60 14l22 30H60M56 22 40 44h16" {...teal} />
        <path d="M14 70c8-4 14 4 22 0s14 4 22 0 14 4 22 0 14 4 22 0" {...line} />
      </>)}
      {kind === "wave" && (<>
        <path d="M14 36c10-10 18 10 28 0s18 10 28 0 18 10 28 0" {...teal} />
        <path d="M14 52c10-10 18 10 28 0s18 10 28 0 18 10 28 0" {...line} />
        <circle cx="92" cy="18" r="7" {...line} fill="var(--card)" />
      </>)}
    </svg>
  );
}

export default function EmptyState({ kind = "wave", title, children }: { kind?: Kind; title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <Art kind={kind} />
      <b>{title}</b>
      {children && <p>{children}</p>}
    </div>
  );
}
