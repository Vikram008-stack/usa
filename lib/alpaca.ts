import { FIXED } from "./config";

const KEY = () => process.env.ALPACA_API_KEY!;
const SEC = () => process.env.ALPACA_SECRET_KEY!;

function assertPaper() {
  // Hard guard: only the paper endpoint is ever used. Env override is ignored unless identical.
  const b = process.env.ALPACA_BASE_URL;
  if (b && b.replace(/\/$/, "") !== FIXED.PAPER_BASE) throw new Error("REFUSED: non-paper broker endpoint");
  if (!KEY() || !SEC()) throw new Error("Alpaca keys missing");
}

async function call(base: string, path: string, init: RequestInit = {}, tries = 2): Promise<any> {
  assertPaper();
  let last: any;
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(base + path, {
        ...init,
        headers: { "APCA-API-KEY-ID": KEY(), "APCA-API-SECRET-KEY": SEC(), "Content-Type": "application/json", ...(init.headers || {}) },
        cache: "no-store",
        signal: AbortSignal.timeout(12000),
      });
      const t = await r.text();
      if (!r.ok) { const e: any = new Error(`alpaca ${r.status} ${path}: ${t.slice(0, 200)}`); e.status = r.status; e.body = t; throw e; }
      return t ? JSON.parse(t) : null;
    } catch (e: any) {
      last = e;
      if (e.status && e.status < 500 && e.status !== 429) throw e;
    }
  }
  throw last;
}
const T = (p: string, init?: RequestInit) => call(FIXED.PAPER_BASE, p, init);
const D = (p: string) => call(FIXED.DATA_BASE, p);

export type Position = { symbol: string; qty: number; avg_entry_price: number; market_value: number; current_price: number; unrealized_pl: number };

export const alpaca = {
  account: async () => {
    const a = await T("/v2/account");
    if (a.account_number && a.status !== "ACTIVE") throw new Error("account not active");
    return { equity: +a.equity, cash: +a.cash, buying_power: +a.buying_power, last_equity: +a.last_equity, status: a.status as string, multiplier: a.multiplier as string };
  },
  positions: async (): Promise<Position[]> =>
    (await T("/v2/positions")).map((p: any) => ({
      symbol: p.symbol, qty: +p.qty, avg_entry_price: +p.avg_entry_price, market_value: +p.market_value,
      current_price: +p.current_price, unrealized_pl: +p.unrealized_pl,
    })),
  clock: () => T("/v2/clock") as Promise<{ is_open: boolean; timestamp: string; next_open: string; next_close: string }>,
  calendar: (start: string, end: string) => T(`/v2/calendar?start=${start}&end=${end}`) as Promise<{ date: string; open: string; close: string }[]>,
  openOrders: () => T("/v2/orders?status=open&limit=100&nested=true"),
  order: (id: string) => T(`/v2/orders/${id}`),
  orderByClientId: async (cid: string) => { try { return await T(`/v2/orders:by_client_order_id?client_order_id=${encodeURIComponent(cid)}`); } catch (e: any) { if (e.status === 404) return null; throw e; } },
  cancelOrder: async (id: string) => { try { await T(`/v2/orders/${id}`, { method: "DELETE" }); } catch (e: any) { if (![404, 422].includes(e.status)) throw e; } },
  asset: async (s: string) => { try { return await T(`/v2/assets/${s}`); } catch { return null; } },
  quote: async (s: string) => {
    const r = await D(`/v2/stocks/${s}/quotes/latest?feed=iex`);
    const t = await D(`/v2/stocks/${s}/trades/latest?feed=iex`);
    const bid = +r.quote.bp, ask = +r.quote.ap, last = +t.trade.p;
    return { bid, ask, last, quoteTs: r.quote.t as string, tradeTs: t.trade.t as string };
  },
  snapshot: async (s: string) => D(`/v2/stocks/${s}/snapshot?feed=iex`),
  bars: async (s: string, tf: string, start: string, limit = 500) =>
    (await D(`/v2/stocks/${s}/bars?timeframe=${tf}&start=${encodeURIComponent(start)}&limit=${limit}&feed=iex&adjustment=raw`)).bars ?? [],
  barsRange: async (s: string, tf: string, start: string, end: string, feed = "iex", limit = 1000) =>
    (await D(`/v2/stocks/${s}/bars?timeframe=${tf}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&limit=${limit}&feed=${feed}&adjustment=raw`)).bars ?? [],
  news: async (limit = 50, start?: string) =>
    (await D(`/v1beta1/news?limit=${limit}&sort=desc&include_content=false${start ? `&start=${encodeURIComponent(start)}` : ""}`)).news ?? [],

  /** Plain idempotent market order (used only by the isolated execution test). */
  async marketOrder(symbol: string, qty: number, side: "buy" | "sell", cid: string) {
    const existing = await this.orderByClientId(cid);
    if (existing) return existing;
    return T("/v2/orders", { method: "POST", body: JSON.stringify({ symbol, qty: String(qty), side, type: "market", time_in_force: "day", client_order_id: cid }) });
  },
  /** Idempotent bracket buy: same client_order_id can never create a second order. */
  async buyBracket(symbol: string, qty: number, stop: number, target: number, cid: string) {
    const existing = await this.orderByClientId(cid);
    if (existing) return existing;
    return T("/v2/orders", {
      method: "POST",
      body: JSON.stringify({
        symbol, qty: String(qty), side: "buy", type: "market", time_in_force: "gtc", order_class: "bracket",
        stop_loss: { stop_price: stop.toFixed(2) }, take_profit: { limit_price: target.toFixed(2) }, client_order_id: cid,
      }),
    });
  },
  /** Idempotent market sell of a position; cancels protective legs first so shares are free. */
  async sellAll(symbol: string, qty: number, cid: string) {
    const existing = await this.orderByClientId(cid);
    if (existing) return existing;
    const open = await T(`/v2/orders?status=open&symbols=${symbol}&nested=true&limit=50`);
    for (const o of open) await this.cancelOrder(o.id);
    await new Promise((r) => setTimeout(r, 800));
    return T("/v2/orders", {
      method: "POST",
      body: JSON.stringify({ symbol, qty: String(qty), side: "sell", type: "market", time_in_force: "day", client_order_id: cid }),
    });
  },
  /** Replace the stop leg price (breakeven ratchet). */
  async replaceStop(orderId: string, stop: number) {
    return T(`/v2/orders/${orderId}`, { method: "PATCH", body: JSON.stringify({ stop_price: stop.toFixed(2) }) });
  },
};
