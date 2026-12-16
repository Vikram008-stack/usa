"use client";
import { useEffect, useState } from "react";
export default function ThemeToggle() {
  const [t, setT] = useState("dark");
  useEffect(() => { setT(document.documentElement.dataset.theme || "dark"); }, []);
  const flip = () => { const n = t === "dark" ? "light" : "dark"; setT(n); document.documentElement.dataset.theme = n; try { localStorage.setItem("theme", n); } catch {} };
  return <button className="themebtn" onClick={flip} aria-label="Switch between dark and light mode">{t === "dark" ? "☀ Light" : "☾ Dark"}</button>;
}
