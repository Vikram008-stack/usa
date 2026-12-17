import { kvGet } from "./db";

/** Versioned rubrics. V1 = production baseline (preserved for comparison/rollback). V2 = experimental opportunity rubric. */
export type RubricId = "ANCHORLINE_V1" | "ANCHORLINE_V2_OPPORTUNITY" | "ANCHORLINE_V3_LENIENT";

export const V2 = { // live opportunity-engine config (V2 or V3 parameter set, see SETS)
  id: "ANCHORLINE_V3_LENIENT" as RubricId,
  status: "EXPERIMENTAL — parameters are pilot hypotheses, not validated",
  allow_mixed: false,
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
/** Versioned parameter sets for the opportunity engine. The live config object `V2` is overwritten with one of these at the start of every
 *  cycle (see loadProfile). Safety rules (universe checks, source/quote verification, spread, price, quote age, 10% company, 25% sector,
 *  5% cash, 10 positions, 8 new/day, loss/drawdown pauses, 3-day and final-day exits) are NOT in the sets: they are identical in all versions. */
export const SETS = {
  v2: {
    id: "ANCHORLINE_V2_OPPORTUNITY", label: "V2",
    min_relevance: 70, min_confidence: 0.60, min_importance: 5,
    weights: { importance: 0.25, source: 0.20, confidence: 0.15, relevance: 0.15, market: 0.15, freshness: 0.10 },
    bands: { strong: 85, standard: 75, limited: 65, watch: 55 }, promote: 65,
    alloc: { strong: { low: 0.075, moderate: 0.05 }, standard: { low: 0.05, moderate: 0.035 }, limited: { low: 0.025, moderate: 0.02 } },
    rank: { score: 0.70, inv_risk: 0.20, publisher: 0.10 }, allow_mixed: false,
  },
  v3: {
    id: "ANCHORLINE_V3_LENIENT", label: "V3",
    min_relevance: 60, min_confidence: 0.55, min_importance: 4,
    weights: { importance: 0.25, source: 0.20, confidence: 0.10, relevance: 0.20, market: 0.15, freshness: 0.10 },
    bands: { strong: 80, standard: 70, limited: 60, watch: 50 }, promote: 60,
    alloc: { strong: { low: 0.05, moderate: 0.04 }, standard: { low: 0.035, moderate: 0.025 }, limited: { low: 0.02, moderate: 0.015 } },
    rank: { score: 0.75, inv_risk: 0.15, publisher: 0.10 }, allow_mixed: true,
  },
};
export type SetName = keyof typeof SETS;
export const profile = { name: "v3" as SetName, label: "V3" };
export function applyProfile(name: string) {
  const n: SetName = name === "v2" ? "v2" : "v3"; const p = SETS[n];
  profile.name = n; profile.label = p.label;
  V2.id = p.id as RubricId; V2.min_relevance = p.min_relevance; V2.min_confidence = p.min_confidence; V2.min_importance = p.min_importance;
  V2.weights = { ...p.weights }; V2.bands = { ...p.bands }; V2.watch.promote_score = p.promote;
  V2.alloc = JSON.parse(JSON.stringify(p.alloc)); V2.rank = { ...p.rank }; V2.allow_mixed = p.allow_mixed;
}
/** Config used by the engine: the ACTIVE rubric if it is V2/V3, otherwise (V1 live) the newest experimental version runs in SHADOW. */
export async function loadProfile() { const a = await activeRubric(); applyProfile(a === "ANCHORLINE_V2_OPPORTUNITY" ? "v2" : "v3"); return profile.name; }

export const V1 = {
  id: "ANCHORLINE_V1" as RubricId,
  status: "PRODUCTION BASELINE",
  max_age_hours: 18, max_symbols_per_article: 2, universe: "approved list ~90 names", min_confidence: 0.6, min_importance: 5,
  exits: { target: 0.06, stop: 0.03, breakeven_at: 0.015 }, base_size: 0.08, max_new_per_day: 4, max_positions: 8,
};
export function exitParams(id: RubricId) { return id === V1.id ? V1.exits : V2.exits; }
/** Exit strategies compared in replay (target / stop). Live default for V2 and V3 is B; breakeven at +1% is tested on top. */
export const EXIT_STRATEGIES: [string, number, number][] = [["A", 0.015, 0.0075], ["B", 0.02, 0.01], ["C", 0.03, 0.015]];

/** Active rubric: kv 'rubric_active' (set by operator), else env RUBRIC, else V1. */
export async function activeRubric(): Promise<RubricId> {
  const k = await kvGet<string>("rubric_active").catch(() => null);
  const v = (k || process.env.RUBRIC || "V1").toUpperCase();
  return v.includes("V3") ? "ANCHORLINE_V3_LENIENT" : v.includes("V2") ? "ANCHORLINE_V2_OPPORTUNITY" : V1.id;
}
