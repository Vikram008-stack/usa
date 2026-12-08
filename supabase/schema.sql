-- ANCHORLINE read-model in Supabase Postgres. Written ONLY by the local worker (server-side DATABASE_URL).
-- RLS is enabled with NO policies: the public anon/authenticated keys can read nothing. The browser never talks to Supabase.
create table if not exists news_events(
  event_id text primary key, article_id text, symbol text, headline text, source text, url text, published_at text, received_at text,
  category text, subcategory text, sentiment text, credibility double precision, materiality double precision, confidence double precision,
  news_score double precision, stage text, status text, decision text, config_version integer, journey jsonb);
create index if not exists ix_news_received on news_events(received_at desc);
create table if not exists positions(
  id integer primary key, event_id text, symbol text, mode text, kind text not null, status text not null, qty double precision,
  entry_price double precision, entry_time text, target_price double precision, stop_price double precision, deadline text,
  exit_price double precision, exit_time text, exit_reason text, pnl double precision, last_price double precision, last_price_time text,
  exit_score double precision, broker_order_id text, client_order_id text);
create table if not exists orders(
  client_order_id text primary key, broker_order_id text, symbol text, side text, qty double precision, kind text, status text,
  submitted_at text, updated_at text, filled_qty double precision, filled_avg_price double precision, detail text);
create table if not exists change_log(id integer primary key, ts text, actor text, action text, version integer, detail text);
create table if not exists config_versions(id integer primary key, version integer, status text, created_at text, author text, note text, body jsonb);
create table if not exists ingestion_log(id integer primary key, ts text, source text, ok integer, rows integer, detail text);
create table if not exists api_errors(id integer primary key, ts text, source text, message text);
create table if not exists engine_state(key text primary key, value text, updated_at text);
create table if not exists worker_heartbeat(id integer primary key, ts text, detail text);

alter table news_events enable row level security;
alter table positions enable row level security;
alter table orders enable row level security;
alter table change_log enable row level security;
alter table config_versions enable row level security;
alter table ingestion_log enable row level security;
alter table api_errors enable row level security;
alter table engine_state enable row level security;
alter table worker_heartbeat enable row level security;
