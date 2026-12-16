"use client";
import { useState, ReactNode } from "react";
export default function Pager({ head, rows, empty = "Nothing yet." }: { head: string[]; rows: ReactNode[]; empty?: string }) {
  const [p, setP] = useState(0);
  const pages = Math.max(1, Math.ceil(rows.length / 6));
  const cur = Math.min(p, pages - 1);
  return (
    <div>
      <table><thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.length ? rows.slice(cur * 6, cur * 6 + 6) : <tr><td colSpan={head.length} className="mut">{empty}</td></tr>}</tbody></table>
      <div className="pager"><button disabled={cur === 0} onClick={() => setP(cur - 1)}>Prev</button><span>Page {cur + 1} / {pages}</span><button disabled={cur >= pages - 1} onClick={() => setP(cur + 1)}>Next</button></div>
    </div>
  );
}
