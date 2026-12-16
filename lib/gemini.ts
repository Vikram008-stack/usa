import { q1, q, logError } from "./db";

export const MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"];
export const DAILY_AI_CAP = 60;
// Estimated list prices, USD per 1M tokens (flash-lite class). Shown as an estimate on the dashboard.
const PRICE = { in: 0.10, out: 0.40 };

export async function aiCallsToday() {
  return +((await q1<{ n: string }>("select count(*) n from pilot.ai_usage where day=current_date"))?.n ?? 0);
}

/** One structured-JSON call with fallback across models and a hard daily cap. */
export async function geminiJson<T>(purpose: string, system: string, user: string, schema: object): Promise<T | null> {
  if ((await aiCallsToday()) >= DAILY_AI_CAP) { await logError("gemini", "daily AI call cap reached"); return null; }
  for (const model of MODELS) {
    try {
      const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: "POST",
        headers: { "x-goog-api-key": process.env.GEMINI_API_KEY!, "Content-Type": "application/json" },
        body: JSON.stringify({
          systemInstruction: { parts: [{ text: system }] },
          contents: [{ role: "user", parts: [{ text: user }] }],
          generationConfig: { temperature: 0.1, responseMimeType: "application/json", responseSchema: schema },
        }),
        signal: AbortSignal.timeout(45000),
      });
      const j: any = await r.json().catch(() => ({}));
      const u = j.usageMetadata ?? {};
      const ti = u.promptTokenCount ?? 0, to = (u.candidatesTokenCount ?? 0) + (u.thoughtsTokenCount ?? 0);
      const cost = (ti * PRICE.in + to * PRICE.out) / 1e6;
      const text = j.candidates?.[0]?.content?.parts?.map((p: any) => p.text).join("") ?? "";
      const ok = r.ok && !!text;
      await q("insert into pilot.ai_usage(model,purpose,tokens_in,tokens_out,cost_usd,ok) values($1,$2,$3,$4,$5,$6)", [model, purpose, ti, to, cost, ok]);
      if (!ok) { if ([429, 500, 503, 404].includes(r.status) || !r.ok) continue; continue; }
      return JSON.parse(text) as T;
    } catch (e) {
      await q("insert into pilot.ai_usage(model,purpose,tokens_in,tokens_out,cost_usd,ok) values($1,$2,0,0,0,false)", [model, purpose]).catch(() => {});
      await logError("gemini:" + model, e);
    }
  }
  return null;
}
