// Dynamic daily purchase target. PLANNING AND DISCOVERY ONLY: it never lowers a threshold, forces a purchase or bypasses a safety rule.
import { q, q1 } from "./db";
import { FIXED } from "./config";
import { nyDate, nyMinutes, tradingDays } from "./clock";

export const TARGET = { objective: 20, max_daily: 8, max_final_day: 4, max_positions: 10, pace_min: 5, pace_max: 7 };

export type TargetState = {
  objective: number; completed: number; open: number; pending: number; required: number;
  today: string; sessions: { date: string; cap: number; target: number; final: boolean }[];
  today_target: number; today_actual: number; today_remaining: number;
  sessions_left: number; max_achievable: number; position_room: number;
  feasibility: "ACHIEVED" | "ON TRACK" | "STRETCH" | "NOT ACHIEVABLE WITHIN CAPS";
  feasibility_note: string; behind_pace: boolean;
};

/** Remaining trading sessions inside the pilot window (today counts until its regular session has closed). */
async function sessionsLeft(): Promise<string[]> {
  const today = nyDate(), afterClose = nyMinutes() >= 16 * 60;
  const pd = FIXED.PILOT_DAYS;
  let days: string[];
  if (pd === "ALL") days = await tradingDays(today, FIXED.LAST_DAY ?? today).catch(() => [today]);
  else days = pd.filter((d) => d >= today && (!FIXED.LAST_DAY || d <= FIXED.LAST_DAY));
  if (afterClose) days = days.filter((d) => d > today);
  return days;
}

export async function dailyTarget(): Promise<TargetState> {
  const c = await q1<any>(`select count(*) filter (where status='closed') done, count(*) filter (where status in ('open','closing')) opn, count(*) filter (where status='pending') pend,
      count(*) filter (where status<>'failed' and (opened_at at time zone 'America/New_York')::date = (now() at time zone 'America/New_York')::date) today from pilot.trades`);
  const completed = +c.done, open = +c.opn, pending = +c.pend, todayActual = +c.today;
  const today = nyDate(), days = await sessionsLeft();
  const required = Math.max(0, TARGET.objective - completed - open - pending); // purchases still needed so completed + in-flight reaches 20
  const caps = days.map((d) => ({ date: d, final: FIXED.LAST_DAY === d, cap: (FIXED.LAST_DAY === d ? TARGET.max_final_day : TARGET.max_daily) - (d === today ? todayActual : 0) }));
  caps.forEach((s) => { s.cap = Math.max(0, s.cap); });
  const maxAchievable = caps.reduce((a, s) => a + s.cap, 0);
  // Session pacing: aim for 5-7 qualified purchases per session (final session at most 4), earliest sessions first so entries have time
  // to exit within three trading days. Pass 1 fills each session to 5, pass 2 to 7, pass 3 up to the hard cap (8; final 4).
  const n = caps.length; const tgt = new Array(n).fill(0); let left = Math.min(required, maxAchievable);
  for (const level of [TARGET.pace_min, TARGET.pace_max, TARGET.max_daily]) {
    for (let i = 0; i < n && left > 0; i++) { const lim = Math.min(caps[i].cap, caps[i].final ? TARGET.max_final_day : level); const add = Math.min(left, Math.max(0, lim - tgt[i])); tgt[i] += add; left -= add; }
  }
  const sessions = caps.map((s, i) => ({ date: s.date, cap: s.cap, target: tgt[i], final: s.final }));
  const isToday = days[0] === today;
  const todayRemaining = isToday ? tgt[0] : 0;
  const positionRoom = Math.max(0, TARGET.max_positions - open - pending);
  let feasibility: TargetState["feasibility"], note: string;
  if (completed >= TARGET.objective) { feasibility = "ACHIEVED"; note = "20 completed trades reached."; }
  else if (required > maxAchievable) { feasibility = "NOT ACHIEVABLE WITHIN CAPS"; note = `Even at maximum activity at most ${completed + open + pending + maxAchievable} trades can be completed (${maxAchievable} more purchases fit under the daily caps). The objective is not forced.`; }
  else if (n && required / n > TARGET.pace_max) { feasibility = "STRETCH"; note = `Needs about ${(required / n).toFixed(1)} qualified purchases per remaining session; only possible if enough opportunities pass every rule.`; }
  else { feasibility = "ON TRACK"; note = n ? `About ${(required / n).toFixed(1)} purchases per remaining session, if enough opportunities qualify.` : "No sessions left."; }
  return { objective: TARGET.objective, completed, open, pending, required, today, sessions, today_target: todayActual + todayRemaining, today_actual: todayActual, today_remaining: todayRemaining,
    sessions_left: n, max_achievable: maxAchievable, position_room: positionRoom, feasibility, feasibility_note: note, behind_pace: todayRemaining > 0 };
}
