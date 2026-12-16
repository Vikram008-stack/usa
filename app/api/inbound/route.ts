import { processInbound, verifySvix } from "@/lib/mail";
import { logError } from "@/lib/db";
export const maxDuration = 60;
export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const body = await req.text();
  if (!verifySvix(body, req.headers)) return new Response("bad signature", { status: 401 });
  try {
    const ev = JSON.parse(body);
    const d = ev.data ?? ev;
    let m = { id: d.email_id ?? d.id, from: d.from, subject: d.subject, text: d.text ?? d.html ?? "", headers: d.headers ?? {} };
    if (!m.text && m.id && process.env.RESEND_API_KEY) {
      const r = await fetch(`https://api.resend.com/emails/receiving/${m.id}`, { headers: { Authorization: `Bearer ${process.env.RESEND_API_KEY}` } });
      if (r.ok) { const f = await r.json(); m = { ...m, from: f.from ?? m.from, subject: f.subject ?? m.subject, text: f.text ?? f.html ?? "", headers: f.headers ?? m.headers }; }
    }
    if (!m.id || !m.from) return Response.json({ ok: false });
    return Response.json({ ok: true, ...(await processInbound(m)) });
  } catch (e) { await logError("inbound", e); return Response.json({ ok: false }); }
}
