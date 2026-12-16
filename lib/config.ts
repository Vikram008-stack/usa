// FIXED RULES — enforced in code. Email rule changes can only move inside these bounds.
export const FIXED = {
  PAPER_BASE: "https://paper-api.alpaca.markets",
  DATA_BASE: "https://data.alpaca.markets",
  MAX_POSITION_PCT: 0.10,
  MAX_HOLD_TRADING_DAYS: 3,
  // Pilot window is CONFIGURABLE (env PILOT_DAYS = comma-separated YYYY-MM-DD, or "ALL" for any weekday;
  // env PILOT_LAST_DAY = final liquidation day, defaults to the last listed day, none if ALL).
  get PILOT_DAYS(): string[] | "ALL" { return parsePilotDays(); },
  get LAST_DAY(): string | null { return parseLastDay(); },
  MIN_CASH_BUFFER_PCT: 0.05,
  MIN_PRICE: 5,
  NEWS_MAX_AGE_HOURS: 24,      // intake window (V2); V1 buy path still applies V1_MAX_AGE_HOURS
  V1_MAX_AGE_HOURS: 18,
  KARTHIK: "squad_1@pg27.mesaschool.co",
};

const DEFAULT_PILOT_DAYS = "2026-12-14,2026-12-15,2026-12-16,2026-12-17,2026-12-18"; // original brief; window currently UNCONFIRMED
function parsePilotDays(): string[] | "ALL" {
  const v = (process.env.PILOT_DAYS ?? DEFAULT_PILOT_DAYS).trim();
  if (v.toUpperCase() === "ALL") return "ALL";
  return v.split(",").map((x) => x.trim()).filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)).sort();
}
function parseLastDay(): string | null {
  const e = (process.env.PILOT_LAST_DAY ?? "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(e)) return e;
  const d = parsePilotDays();
  return d === "ALL" ? null : d[d.length - 1] ?? null;
}
export function isPilotDay(day: string): boolean {
  const d = parsePilotDays();
  if (d === "ALL") { const wd = new Date(day + "T12:00:00Z").getUTCDay(); return wd >= 1 && wd <= 5; }
  return d.includes(day);
}

export type Rules = {
  paused: boolean;
  position_pct: number;       // target size, <= 10%
  max_hold_days: number;      // <= 3
  stop_pct: number;
  target_pct: number;
  min_confidence: number;
  min_importance: number;
  max_new_trades_per_day: number;
  max_open_positions: number;
  cash_buffer_pct: number;    // >= 5%
  max_day_move_pct: number;
  max_spread_pct: number;
  banned_symbols: string[];
  banned_sectors: string[];
  sell_all_requested: boolean;
};

export const DEFAULT_RULES: Rules = {
  paused: false,
  position_pct: 0.08,
  max_hold_days: 3,
  stop_pct: 0.03,
  target_pct: 0.06,
  min_confidence: 0.6,
  min_importance: 5,
  max_new_trades_per_day: 4,
  max_open_positions: 8,
  cash_buffer_pct: 0.05,
  max_day_move_pct: 4,
  max_spread_pct: 0.4,
  banned_symbols: [],
  banned_sectors: [],
  sell_all_requested: false,
};

/** Clamp any proposed rules to the fixed limits. Returns clamped rules + notes of what was limited. */
export function clampRules(r: Rules): { rules: Rules; limited: string[] } {
  const limited: string[] = [];
  const out = { ...r };
  if (out.position_pct > FIXED.MAX_POSITION_PCT) { out.position_pct = FIXED.MAX_POSITION_PCT; limited.push("position size limited to the fixed 10% cap"); }
  if (out.position_pct <= 0) out.position_pct = 0.01;
  if (out.max_hold_days > FIXED.MAX_HOLD_TRADING_DAYS) { out.max_hold_days = FIXED.MAX_HOLD_TRADING_DAYS; limited.push("hold limited to the fixed 3 trading days"); }
  if (out.max_hold_days < 1) out.max_hold_days = 1;
  if (out.cash_buffer_pct < FIXED.MIN_CASH_BUFFER_PCT) { out.cash_buffer_pct = FIXED.MIN_CASH_BUFFER_PCT; limited.push("cash buffer kept at the fixed 5% minimum"); }
  out.stop_pct = Math.min(Math.max(out.stop_pct, 0.005), 0.1);
  out.target_pct = Math.min(Math.max(out.target_pct, 0.01), 0.3);
  out.min_confidence = Math.min(Math.max(out.min_confidence, 0), 1);
  return { rules: out, limited };
}

// Liquid, approved universe (all well-known, liquid US names; price floor also enforced).
export const SECTORS: Record<string, string> = {
  AAPL: "tech", MSFT: "tech", NVDA: "semis", AMD: "semis", AVGO: "semis", INTC: "semis", QCOM: "semis", MU: "semis", TSM: "semis",
  GOOGL: "tech", GOOG: "tech", META: "tech", AMZN: "consumer", TSLA: "auto", NFLX: "media", ORCL: "tech", CRM: "tech", ADBE: "tech", CSCO: "tech", IBM: "tech", PLTR: "tech", UBER: "tech",
  JPM: "banks", BAC: "banks", WFC: "banks", C: "banks", GS: "banks", MS: "banks", V: "payments", MA: "payments", PYPL: "payments", COIN: "crypto", BRK_B: "financial",
  JNJ: "pharma", PFE: "pharma", MRK: "pharma", LLY: "pharma", ABBV: "pharma", BMY: "pharma", AMGN: "pharma", GILD: "pharma", UNH: "health", MRNA: "pharma", REGN: "pharma", VRTX: "pharma",
  XOM: "energy", CVX: "energy", COP: "energy", OXY: "energy", SLB: "energy",
  WMT: "retail", COST: "retail", HD: "retail", TGT: "retail", NKE: "consumer", SBUX: "consumer", MCD: "consumer", KO: "staples", PEP: "staples", PG: "staples", DIS: "media",
  BA: "industrial", CAT: "industrial", GE: "industrial", LMT: "defense", RTX: "defense", F: "auto", GM: "auto", DAL: "airlines", UAL: "airlines", T: "telecom", VZ: "telecom",
};
export const UNIVERSE = Object.keys(SECTORS).filter((s) => !s.includes("_"));
