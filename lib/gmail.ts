import { kvGet, kvSet } from "./db";

const SCOPES = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send";
let cache: { token: string; exp: number } | null = null;

export const gmailConfigured = () => !!process.env.GMAIL_CLIENT_ID && !!process.env.GMAIL_CLIENT_SECRET;
export const redirectUri = () => `${process.env.DASHBOARD_URL ?? "https://anchorline-pilot-three-rho.vercel.app"}/api/gmail/callback`;

export function authUrl(state: string) {
  const p = new URLSearchParams({ client_id: process.env.GMAIL_CLIENT_ID!, redirect_uri: redirectUri(), response_type: "code", scope: SCOPES, access_type: "offline", prompt: "consent", state });
  return "https://accounts.google.com/o/oauth2/v2/auth?" + p;
}
export async function exchangeCode(code: string) {
  const r = await fetch("https://oauth2.googleapis.com/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ code, client_id: process.env.GMAIL_CLIENT_ID!, client_secret: process.env.GMAIL_CLIENT_SECRET!, redirect_uri: redirectUri(), grant_type: "authorization_code" }) });
  const j: any = await r.json();
  if (!j.refresh_token) throw new Error("no refresh token returned: " + (j.error_description ?? j.error ?? r.status));
  await kvSet("gmail_refresh", j.refresh_token);
  cache = null;
  return j;
}
export async function gmailReady() {
  return gmailConfigured() && !!(process.env.GMAIL_REFRESH_TOKEN || (await kvGet<string>("gmail_refresh")));
}
async function token() {
  if (cache && cache.exp > Date.now() + 30000) return cache.token;
  const rt = process.env.GMAIL_REFRESH_TOKEN || (await kvGet<string>("gmail_refresh"));
  if (!rt) throw new Error("gmail not connected");
  const r = await fetch("https://oauth2.googleapis.com/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: process.env.GMAIL_CLIENT_ID!, client_secret: process.env.GMAIL_CLIENT_SECRET!, refresh_token: rt, grant_type: "refresh_token" }), signal: AbortSignal.timeout(15000) });
  const j: any = await r.json();
  if (!j.access_token) throw new Error("gmail token refresh failed: " + (j.error ?? r.status));
  cache = { token: j.access_token, exp: Date.now() + (j.expires_in ?? 3000) * 1000 };
  return cache.token;
}
async function api(path: string, init: RequestInit = {}) {
  const r = await fetch("https://gmail.googleapis.com/gmail/v1/users/me" + path, { ...init, headers: { Authorization: "Bearer " + (await token()), "Content-Type": "application/json" }, signal: AbortSignal.timeout(20000) });
  if (!r.ok) throw new Error(`gmail ${r.status} ${path}: ${(await r.text()).slice(0, 150)}`);
  return r.json();
}
export async function myAddress(): Promise<string> {
  const c = await kvGet<string>("gmail_address"); if (c) return c;
  const p = await api("/profile"); await kvSet("gmail_address", p.emailAddress); return p.emailAddress;
}
const b64u = (s: string) => Buffer.from(s, "utf8").toString("base64url");
const enc = (s: string) => (/^[\x20-\x7e]*$/.test(s) ? s : `=?UTF-8?B?${Buffer.from(s).toString("base64")}?=`);

export async function gmailSend(to: string, subject: string, html: string, text: string) {
  const from = await myAddress();
  const bnd = "b" + Math.random().toString(36).slice(2);
  const raw = [`From: Anchorline Capital Desk <${from}>`, `To: ${to}`, `Subject: ${enc(subject)}`, "MIME-Version: 1.0", `Content-Type: multipart/alternative; boundary="${bnd}"`, "",
    `--${bnd}`, 'Content-Type: text/plain; charset="UTF-8"', "Content-Transfer-Encoding: base64", "", Buffer.from(text, "utf8").toString("base64"),
    `--${bnd}`, 'Content-Type: text/html; charset="UTF-8"', "Content-Transfer-Encoding: base64", "", Buffer.from(html, "utf8").toString("base64"), `--${bnd}--`].join("\r\n");
  return api("/messages/send", { method: "POST", body: JSON.stringify({ raw: b64u(raw) }) });
}

function bodyText(payload: any): string {
  const parts: any[] = []; const walk = (p: any) => { if (!p) return; if (p.parts) p.parts.forEach(walk); else parts.push(p); }; walk(payload);
  const pick = parts.find((p) => p.mimeType === "text/plain" && p.body?.data) ?? parts.find((p) => p.mimeType === "text/html" && p.body?.data);
  return pick ? Buffer.from(pick.body.data, "base64url").toString("utf8") : "";
}
/** Recent inbox messages (not sent by us), full headers + text. */
export async function gmailInbox(max = 25) {
  const me = (await myAddress()).toLowerCase();
  const list = await api(`/messages?q=${encodeURIComponent("in:inbox newer_than:3d (squad_1 OR karthik OR anchorline)")}&maxResults=${max}`);
  const out: { id: string; from: string; subject: string; text: string; headers: Record<string, string> }[] = [];
  for (const m of list.messages ?? []) {
    const f = await api(`/messages/${m.id}?format=full`);
    const h: Record<string, string> = {};
    for (const x of f.payload?.headers ?? []) { const k = String(x.name).toLowerCase(); h[k] = h[k] ? h[k] + " " + x.value : x.value; }
    if ((h["from"] ?? "").toLowerCase().includes(me)) continue;
    out.push({ id: "gm-" + m.id, from: h["from"] ?? "", subject: h["subject"] ?? "", text: bodyText(f.payload) || f.snippet || "", headers: h });
  }
  return out;
}
