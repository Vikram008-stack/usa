const BASE = 100000; // starting paper capital
export default function Equity({ snaps, scale = 1 }: { snaps: { ts: string; equity: string | number }[]; scale?: number }) {
  if (snaps.length < 2) return <div className="card mut">Equity chart appears after a few cycles.</div>;
  const v = snaps.map((s) => +s.equity * scale), t = snaps.map((s) => new Date(s.ts).getTime());
  const base = BASE * scale;
  const W = 900, H = 240, L = 64, R = 14, T = 16, B = 28;
  // Always show at least a ±0.25% band around the start value, so tiny moves are honest (flat) but the axis is readable.
  const half = Math.max(base * 0.0025, (Math.max(...v, base) - Math.min(...v, base)) * 0.6);
  const mid = (Math.max(...v, base) + Math.min(...v, base)) / 2, lo = mid - half, hi = mid + half;
  const x = (i: number) => L + ((t[i] - t[0]) / Math.max(1, t[t.length - 1] - t[0])) * (W - L - R);
  const y = (n: number) => T + (1 - (n - lo) / (hi - lo)) * (H - T - B);
  const pts = v.map((n, i) => `${x(i).toFixed(1)},${y(n).toFixed(1)}`);
  const line = "M" + pts.join(" L"), area = `${line} L${x(v.length - 1).toFixed(1)},${H - B} L${x(0).toFixed(1)},${H - B} Z`;
  const last = v[v.length - 1], chg = last - base, up = chg >= 0;
  const fmt = (n: number) => "$" + n.toLocaleString("en-US", { maximumFractionDigits: 0 });
  const ticks = [hi, (hi + lo) / 2, lo];
  const d = (ms: number) => new Date(ms).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });
  return (
    <div className="card" style={{ padding: 12 }}>
      <div className="mut" style={{ display: "flex", justifyContent: "space-between", fontSize: 13, marginBottom: 4 }}>
        <span>Now <b style={{ color: "var(--txt)" }}>${last.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</b></span>
        <span className={up ? "up" : "dn"}>{up ? "+" : "−"}${Math.abs(chg).toFixed(2)} ({((chg / base) * 100).toFixed(3)}%) vs start</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label="Portfolio value over time">
        <defs><linearGradient id="eqg" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="var(--up)" stopOpacity=".28" /><stop offset="100%" stopColor="var(--up)" stopOpacity="0" /></linearGradient></defs>
        {ticks.map((n, i) => <g key={i}><line x1={L} x2={W - R} y1={y(n)} y2={y(n)} stroke="var(--line2)" strokeDasharray="3 4" /><text x={L - 8} y={y(n) + 4} textAnchor="end" fontSize="11" fill="var(--mut)">{fmt(n)}</text></g>)}
        <line x1={L} x2={W - R} y1={y(base)} y2={y(base)} stroke="var(--mut)" strokeWidth="1" />
        <text x={W - R} y={y(base) - 4} textAnchor="end" fontSize="10.5" fill="var(--mut)">start $100,000</text>
        <path d={area} fill="url(#eqg)" />
        <path d={line} fill="none" stroke="var(--up)" strokeWidth="2" strokeLinejoin="round" />
        <circle cx={x(v.length - 1)} cy={y(last)} r="4" fill="var(--up)" />
        <text x={L} y={H - 8} fontSize="11" fill="var(--mut)">{d(t[0])} IST</text>
        <text x={W - R} y={H - 8} textAnchor="end" fontSize="11" fill="var(--mut)">{d(t[t.length - 1])} IST</text>
      </svg>
    </div>
  );
}
