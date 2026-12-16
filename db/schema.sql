-- Anchorline pilot schema (schema: pilot). Idempotent; the app also applies this on first use.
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
alter table pilot.trades add column if not exists rubric text default 'V1';
alter table pilot.trades add column if not exists score numeric;
create table if not exists pilot.universe(symbol text primary key, eligible boolean, reason text, price numeric, adv_usd numeric, name text, checked_at timestamptz default now());
create table if not exists pilot.v2_candidates(
  id serial primary key, news_id text, symbol text, stage text, score numeric, components jsonb, risk numeric, risk_detail jsonb,
  original_score numeric, missing text, required text, size_pct numeric, reason text, mode text default 'shadow',
  created_at timestamptz default now(), last_eval timestamptz default now(), next_eval timestamptz, expires_at timestamptz, unique(news_id, symbol));
create table if not exists pilot.trust_history(id serial primary key, ts timestamptz default now(), publisher text, prev_trust numeric, new_trust numeric, trade_id int, n_closed int, avg_return numeric);
create table if not exists pilot.run_log(id serial primary key, ts timestamptz default now(), summary jsonb);
