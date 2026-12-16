type Bar = { t: string; c: number };
export default function Chart({ bars, marks = [], lines = [] }: { bars: Bar[]; marks?: { t: string; p: number; label: string; color: string }[]; lines?: { p: number; label: string; color: string }[] }) {
  if (bars.length < 2) return <div className="card mut">No price data yet for this period.</div>;
  const W = 900, H = 320, P = 40;
  const ts = bars.map((b) => new Date(b.t).getTime()), t0 = ts[0], t1 = ts[ts.length - 1];
  const all = [...bars.map((b) => b.c), ...marks.map((m) => m.p), ...lines.map((l) => l.p)];
  const lo = Math.min(...all) * 0.998, hi = Math.max(...all) * 1.002;
  const x = (t: number) => P + ((t - t0) / Math.max(1, t1 - t0)) * (W - P - 10);
  const y = (p: number) => H - P + 10 - ((p - lo) / Math.max(1e-9, hi - lo)) * (H - P - 20);
  const d = bars.map((b, i) => `${i ? "L" : "M"}${x(ts[i]).toFixed(1)},${y(b.c).toFixed(1)}`).join(" ");
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`}>
      {[0, 0.25, 0.5, 0.75, 1].map((f) => { const p = lo + (hi - lo) * f; return <g key={f}><line x1={P} x2={W - 10} y1={y(p)} y2={y(p)} stroke="var(--line2)" /><text x={4} y={y(p) + 4} fill="var(--mut)" fontSize="11">{p.toFixed(2)}</text></g>; })}
      {lines.map((l) => <g key={l.label}><line x1={P} x2={W - 10} y1={y(l.p)} y2={y(l.p)} stroke={l.color} strokeDasharray="5 4" /><text x={W - 12} y={y(l.p) - 4} fill={l.color} fontSize="11" textAnchor="end">{l.label} {l.p.toFixed(2)}</text></g>)}
      <path d={d} fill="none" stroke="var(--acc)" strokeWidth="1.6" />
      {marks.map((m) => { const mx = Math.min(W - 10, Math.max(P, x(new Date(m.t).getTime()))); return <g key={m.label + m.t}><circle cx={mx} cy={y(m.p)} r="6" fill={m.color} /><text x={mx} y={y(m.p) - 10} fill={m.color} fontSize="12" textAnchor="middle">{m.label}</text></g>; })}
    </svg>
  );
}
