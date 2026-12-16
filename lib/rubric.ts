import { kvGet } from "./db";

/** Versioned rubrics. V1 = production baseline (preserved for comparison/rollback). V2 = experimental opportunity rubric. */
export type RubricId = "ANCHORLINE_V1" | "ANCHORLINE_V2_OPPORTUNITY";

export const V2 = {
  id: "ANCHORLINE_V2_OPPORTUNITY" as RubricId,
  status: "EXPERIMENTAL — parameters are pilot hypotheses, not validated",
  max_age_hours: 24,
  max_symbols_per_article: 5,
  universe: { min_price: 5, min_adv_usd: 10_000_000, adv_days: 20 },
  weights: { importance: 0.25, source: 0.20, confidence: 0.15, relevance: 0.15, market: 0.15, freshness: 0.10 },
  market_weights: { relperf: 0.40, relvol: 0.35, stability: 0.25 },
  bands: { strong: 85, standard: 75, limited: 65, watch: 55 },
  min_relevance: 70, min_confidence: 0.60, min_importance: 5,
  alloc: {
    strong: { low: 0.075, moderate: 0.05 }, standard: { low: 0.05, moderate: 0.035 }, limited: { low: 0.025, moderate: 0.02 },
  } as Record<string, Record<string, number>>,
  risk_weights: { volatility: 0.25, liquidity: 0.20, company: 0.15, market: 0.15, concentration: 0.15, execution: 0.10 },
  risk_bands: { low: 25, moderate: 45, elevated: 60 },
  caps: { per_company: 0.10, cash_buffer: 0.05, per_sector: 0.25, max_positions: 10, max_spread_pct: 0.4, min_price: 5, max_quote_age_s: 180,
          max_new_per_day: 8, max_final_day_entries: 4, final_day_last_entry_et_min: 12 * 60 + 30, daily_loss_pct: 3, drawdown_pct: 6 },
  rank: { score: 0.70, inv_risk: 0.20, publisher: 0.10 },
  exits: { target: 0.02, stop: 0.01, breakeven_at: 0.01 }, // Strategy B + breakeven +1% (hypothesis; replay-unvalidated)
  watch: { reassess_minutes: 10, promote_score: 65, expire_hours: 24 },
};
export const V1 = {
  id: "ANCHORLINE_V1" as RubricId,
  status: "PRODUCTION BASELINE",
  max_age_hours: 18, max_symbols_per_article: 2, universe: "approved list ~90 names", min_confidence: 0.6, min_importance: 5,
  exits: { target: 0.06, stop: 0.03, breakeven_at: 0.015 }, base_size: 0.08, max_new_per_day: 4, max_positions: 8,
};
export function exitParams(id: RubricId) { return id === V2.id ? V2.exits : V1.exits; }

/** Active rubric: kv 'rubric_active' (set by operator), else env RUBRIC, else V1. */
export async function activeRubric(): Promise<RubricId> {
  const k = await kvGet<string>("rubric_active").catch(() => null);
  const v = (k || process.env.RUBRIC || "V1").toUpperCase();
  return v.includes("V2") ? V2.id : V1.id;
}
