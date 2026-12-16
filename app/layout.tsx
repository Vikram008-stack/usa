import type { Metadata } from "next";
import "./globals.css";
import ThemeToggle from "@/components/ThemeToggle";
export const metadata: Metadata = { title: "Anchorline Capital — News-Driven Pilot", description: "News-driven paper-trading pilot" };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (<html lang="en" suppressHydrationWarning><head><script dangerouslySetInnerHTML={{ __html: `try{var t=localStorage.getItem("theme")||(matchMedia("(prefers-color-scheme: light)").matches?"light":"dark");document.documentElement.dataset.theme=t}catch(e){}` }} /></head><body>
    <nav><a href="/" className="brand" style={{ padding: 0 }}>ANCHORLINE</a><a href="/karthik">Karthik</a><a href="/family">Family</a><a href="/anand">Mr Anand</a><span className="tag">● PAPER ACCOUNT</span><ThemeToggle /></nav>
    <div className="wrap">{children}</div></body></html>);
}
