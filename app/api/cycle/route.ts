import { runCycle } from "@/lib/cycle";
export const maxDuration = 120;
export const dynamic = "force-dynamic";

function authorised(req: Request) {
  const s = process.env.CRON_SECRET;
  if (!s) return true; // test build: no secret configured
  const h = req.headers.get("authorization") ?? "";
  return h === `Bearer ${s}` || new URL(req.url).searchParams.get("key") === s;
}
export async function GET(req: Request) {
  if (!authorised(req)) return new Response("unauthorised", { status: 401 });
  return Response.json(await runCycle());
}
export const POST = GET;
