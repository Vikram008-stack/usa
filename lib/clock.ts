import { alpaca } from "./alpaca";
import { FIXED, isPilotDay } from "./config";
import { kvGet, kvSet } from "./db";

export function nyDate(d = new Date()) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(d); // YYYY-MM-DD
}
export function nyMinutes(d = new Date()) {
  const p = new Intl.DateTimeFormat("en-GB", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(d);
  return +p.find((x) => x.type === "hour")!.value * 60 + +p.find((x) => x.type === "minute")!.value;
}

/** Trading days (NY dates) between two dates inclusive, from the broker calendar. Cached. */
export async function tradingDays(from: string, to: string): Promise<string[]> {
  const key = `cal:${from}:${to}`;
  const c = await kvGet<string[]>(key);
  if (c) return c;
  const cal = await alpaca.calendar(from, to);
  const days = cal.map((x) => x.date);
  await kvSet(key, days);
  return days;
}
/** How many trading days have elapsed since the buy date (0 on the buy day). */
export async function tradingDaysHeld(openedIso: string, today = nyDate()) {
  const from = nyDate(new Date(openedIso));
  const days = await tradingDays(from, today);
  return Math.max(0, days.length - 1);
}
export const isLastDay = (today = nyDate()) => FIXED.LAST_DAY !== null && today === FIXED.LAST_DAY;
export const inPilot = (today = nyDate()) => isPilotDay(today);
