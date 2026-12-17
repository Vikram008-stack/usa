import { Pool } from "pg";

const g = globalThis as unknown as { _pool?: Pool; _migrated?: boolean };
export function pool(): Pool {
  if (!g._pool) {
    g._pool = new Pool({
      connectionString: process.env.DATABASE_URL,
      ssl: { rejectUnauthorized: false },
      max: 3,
    });
  }
  return g._pool;
}

export async function q<T = any>(sql: string, params: any[] = []): Promise<T[]> {
  await migrate();
  return (await pool().query(sql, params)).rows as T[];
}
export async function q1<T = any>(sql: string, params: any[] = []): Promise<T | null> {
  return (await q<T>(sql, params))[0] ?? null;
}

const SCHEMA = `
create schema if not exists pilot;
create table if not exists pilot.rules_versions(
  version serial primary key, created_at timestamptz default now(),
  source text not null, summary text not null, rules jsonb not null);
create table if not exists pilot.news_items(
  id text primary key, source text, publisher text, tier int, url text, title text,
  body text, published_at timestamptz, fetched_at timestamptz default now(),
  symbols text[], status text default 'new', flag text, link_ok boolean, dup_of text);
create table if not exists pilot.signals(
  id serial primary key, news_id text references pilot.news_items(id), symbol text,
  direction text, confidence real, importance int, reason text, quote text,
  quote_ok boolean, created_at timestamptz default now(), unique(news_id, symbol));
create table if not exists pilot.decisions(
  id serial primary key, ts timestamptz default now(), symbol text, action text,
  accepted boolean, reason text, news_id text, detail jsonb);
create table if not exists pilot.trades(
  id serial primary key, symbol text, status text default 'open', news_id text,
  publisher text, news_url text, reason text, memo text, qty numeric, entry_price numeric,
  stop_price numeric, target_price numeric, opened_at timestamptz default now(),
  closed_at timestamptz, exit_price numeric, exit_reason text, pnl numeric,
  buy_order_id text, sell_order_id text, high_water numeric, rules_version int);
create table if not exists pilot.equity_snapshots(
  ts timestamptz default now(), equity numeric, cash numeric, positions jsonb);
create table if not exists pilot.publisher_trust(
  publisher text primary key, score real default 0.5, n_closed int default 0,
  n_open_signal real default 0, wins int default 0, blocked boolean default false, updated_at timestamptz default now());
create table if not exists pilot.emails(
  id serial primary key, ts timestamptz default now(), direction text, from_addr text,
  to_addr text, subject text, body text, auth text, klass text, outcome text,
  message_id text unique);
create table if not exists pilot.ai_usage(
  id serial primary key, ts timestamptz default now(), day date default current_date,
  model text, purpose text, tokens_in int, tokens_out int, cost_usd numeric, ok boolean);
create table if not exists pilot.locks(name text primary key, until_ts timestamptz, holder text);
create table if not exists pilot.kv(k text primary key, v jsonb, updated_at timestamptz default now());
create table if not exists pilot.reports(day date primary key, sent_at timestamptz default now(), kind text, ok boolean);
create table if not exists pilot.errors(id serial primary key, ts timestamptz default now(), where_ text, msg text);
create table if not exists pilot.exec_tests(id serial primary key, ts timestamptz default now(), symbol text, side text, qty numeric, order_id text, client_order_id text, status text, fill_price numeric, filled_at timestamptz, submitted_at timestamptz, note text);
alter table pilot.signals add column if not exists detail jsonb;
alter table pilot.news_items add column if not exists evidence_url text;
alter table pilot.v2_candidates add column if not exists rubric text default 'V2';
alter table pilot.v2_candidates drop constraint if exists v2_candidates_news_id_symbol_key;
create unique index if not exists v2_cand_uq on pilot.v2_candidates(news_id, symbol, rubric);
alter table pilot.publisher_trust add column if not exists avg_return numeric;
alter table pilot.trades add column if not exists rubric text default 'V1';
alter table pilot.trades add column if not exists score numeric;
create table if not exists pilot.universe(symbol text primary key, eligible boolean, reason text, price numeric, adv_usd numeric, name text, checked_at timestamptz default now());
create table if not exists pilot.v2_candidates(
  id serial primary key, news_id text, symbol text, stage text, score numeric, components jsonb, risk numeric, risk_detail jsonb,
  original_score numeric, missing text, required text, size_pct numeric, reason text, mode text default 'shadow',
  created_at timestamptz default now(), last_eval timestamptz default now(), next_eval timestamptz, expires_at timestamptz, unique(news_id, symbol));
create table if not exists pilot.trust_history(id serial primary key, ts timestamptz default now(), publisher text, prev_trust numeric, new_trust numeric, trade_id int, n_closed int, avg_return numeric);
create table if not exists pilot.run_log(id serial primary key, ts timestamptz default now(), summary jsonb);
`;

export async function migrate() {
  if (g._migrated) return;
  g._migrated = true;
  try {
    await pool().query(SCHEMA);
  } catch (e) {
    g._migrated = false;
    throw e;
  }
}

export async function logError(where: string, e: unknown) {
  try {
    await q("insert into pilot.errors(where_,msg) values($1,$2)", [where, String((e as any)?.message ?? e).slice(0, 500)]);
  } catch {}
}

export async function kvGet<T = any>(k: string): Promise<T | null> {
  const r = await q1<{ v: T }>("select v from pilot.kv where k=$1", [k]);
  return r ? r.v : null;
}
export async function kvSet(k: string, v: any) {
  await q("insert into pilot.kv(k,v) values($1,$2) on conflict(k) do update set v=$2, updated_at=now()", [k, JSON.stringify(v)]);
}

/** Lease lock: returns true if acquired. Safe for overlapping runs. */
export async function acquireLock(name: string, holder: string, seconds: number) {
  const r = await q(
    `insert into pilot.locks(name,until_ts,holder) values($1, now()+($3||' seconds')::interval, $2)
     on conflict(name) do update set until_ts=excluded.until_ts, holder=excluded.holder
     where pilot.locks.until_ts < now() returning name`,
    [name, holder, String(seconds)]
  );
  return r.length > 0;
}
export async function releaseLock(name: string, holder: string) {
  await q("update pilot.locks set until_ts=now() where name=$1 and holder=$2", [name, holder]);
}
