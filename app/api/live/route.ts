import { alpaca } from "@/lib/alpaca";
import { UNIVERSE } from "@/lib/config";
export const dynamic = "force-dynamic";
export async function GET(req: Request) {
  const syms = (new URL(req.url).searchParams.get("s") ?? "").split(",").map((s) => s.trim().toUpperCase()).filter((s) => /^[A-Z]{1,5}$/.test(s)).slice(0, 12);
  const prices: Record<string, number> = {};
  await Promise.all(syms.map(async (s) => { try { prices[s] = (await alpaca.quote(s)).last; } catch {} }));
  return Response.json({ prices });
}
