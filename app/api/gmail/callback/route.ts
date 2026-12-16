import { exchangeCode, myAddress } from "@/lib/gmail";
import { kvGet, kvSet } from "@/lib/db";
export const dynamic = "force-dynamic";
export async function GET(req: Request) {
  const u = new URL(req.url);
  const st = await kvGet<{ state: string; at: number }>("gmail_state");
  if (!st || u.searchParams.get("state") !== st.state || Date.now() - st.at > 15 * 60 * 1000) return new Response("invalid or expired state", { status: 400 });
  await kvSet("gmail_state", null);
  const code = u.searchParams.get("code");
  if (!code) return new Response("authorisation denied", { status: 400 });
  try {
    await exchangeCode(code); await kvSet("gmail_address", null);
    const a = await myAddress();
    return new Response(`Gmail connected as ${a}. You can close this tab.`, { headers: { "Content-Type": "text/plain" } });
  } catch (e: any) { return new Response("connect failed: " + String(e.message).slice(0, 200), { status: 500 }); }
}
