export default function Equity({ snaps, scale = 1 }: { snaps: { ts: string; equity: string | number }[]; scale?: number }) {
  if (snaps.length < 2) return <div className="card mut">Equity chart appears after a few cycles.</div>;
  const v = snaps.map((s) => +s.equity * scale), t = snaps.map((s) => new Date(s.ts).getTime());
  const W = 900, H = 200, P = 8, lo = Math.min(...v) * 0.9995, hi = Math.max(...v) * 1.0005;
  const x = (i: number) => P + ((t[i] - t[0]) / Math.max(1, t[t.length - 1] - t[0])) * (W - 2 * P);
  const y = (n: number) => H - P - ((n - lo) / Math.max(1e-9, hi - lo)) * (H - 2 * P);
  return <svg className="chart" viewBox={`0 0 ${W} ${H}`}><path d={v.map((n, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(n).toFixed(1)}`).join(" ")} fill="none" stroke="#2ecc8f" strokeWidth="1.8" /></svg>;
}
