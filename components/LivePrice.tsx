"use client";
import { useEffect, useState } from "react";
export default function LivePrice({ symbols, entry }: { symbols: string[]; entry?: number }) {
  const [px, setPx] = useState<Record<string, number>>({});
  const [ts, setTs] = useState("");
  useEffect(() => {
    let on = true;
    const tick = async () => { try { const r = await fetch(`/api/live?s=${symbols.join(",")}`, { cache: "no-store" }); const j = await r.json(); if (on) { setPx(j.prices ?? {}); setTs(new Date().toLocaleTimeString()); } } catch {} };
    tick(); const id = setInterval(tick, 5000); return () => { on = false; clearInterval(id); };
  }, [symbols.join(",")]);
  return <span>{symbols.map((s) => { const v = px[s]; const d = entry && v ? ((v / entry - 1) * 100) : null;
    return <span key={s} style={{ marginRight: 12 }}><b>{s}</b> {v ? "$" + v.toFixed(2) : "…"}{d != null && <span className={d >= 0 ? "up" : "dn"}> {d >= 0 ? "+" : ""}{d.toFixed(2)}%</span>}</span>; })}<span className="mut" style={{ fontSize: 12 }}> live {ts}</span></span>;
}
