import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = { title: "Anchorline Capital — News-Driven Pilot", description: "Paper-trading pilot, 14–18 Dec 2026" };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (<html lang="en"><body>
    <nav><b>ANCHORLINE</b><a href="/karthik">Karthik</a><a href="/family">Family</a><a href="/anand">Mr Anand</a><span className="mut" style={{ marginLeft: "auto" }}>Paper account · no real money</span></nav>
    <div className="wrap">{children}</div></body></html>);
}
