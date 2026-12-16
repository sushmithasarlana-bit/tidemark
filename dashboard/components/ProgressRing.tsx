/** Ring showing completed / goal. Pure SVG, server-rendered. */
export default function ProgressRing({ value, goal, size = 132, stroke = 12 }: { value: number; goal: number; size?: number; stroke?: number }) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r;
  const frac = goal > 0 ? Math.min(1, Math.max(0, value / goal)) : 0;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${value} of ${goal} trades completed`}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--tint)" strokeWidth={stroke} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--teal)" strokeWidth={stroke} strokeLinecap="round"
        strokeDasharray={`${c * frac} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text x="50%" y="50%" textAnchor="middle" dominantBaseline="central" style={{ fontFamily: "var(--font-fraunces), Georgia, serif", fontSize: size * 0.3, fill: "var(--ink)" }}>{Math.round(frac * 100)}%</text>
    </svg>
  );
}
