import crypto from "crypto";
import { authUrl, gmailConfigured } from "@/lib/gmail";
import { kvSet } from "@/lib/db";
export const dynamic = "force-dynamic";
export async function GET(req: Request) {
  // Only the owner (holder of CRON_SECRET) may (re)link the mailbox.
  if (new URL(req.url).searchParams.get("key") !== process.env.CRON_SECRET) return new Response("unauthorised", { status: 401 });
  if (!gmailConfigured()) return new Response("GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET not set", { status: 400 });
  const state = crypto.randomBytes(16).toString("hex");
  await kvSet("gmail_state", { state, at: Date.now() });
  return Response.redirect(authUrl(state), 302);
}
