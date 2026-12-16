import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = { title: "Anchorline Capital — News-Driven Pilot", description: "News-driven paper-trading pilot" };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (<html lang="en"><body>
    <nav><a href="/" className="brand" style={{ padding: 0 }}>ANCHORLINE</a><a href="/karthik">Karthik</a><a href="/family">Family</a><a href="/anand">Mr Anand</a><span className="tag">● PAPER ACCOUNT</span></nav>
    <div className="wrap">{children}</div></body></html>);
}
