-- Independent recurring trigger (free): Supabase pg_cron calls the Vercel poll function with a bearer secret kept in Supabase Vault.
-- Applied once (2026-12-11). The secret itself is never stored in the repo: vault.create_secret('<value>', 'anchorline_poll_secret', ...).
create extension if not exists pg_cron;
create extension if not exists pg_net;
-- poll: every 10 minutes 12:00-21:59 UTC on weekdays; the function applies the exchange calendar (09:00-16:30 New York) and skips the rest
select cron.schedule('anchorline-poll', '*/10 12-21 * * 1-5', $$select net.http_post(url:='https://anchorline-poll.vercel.app/api/poll',
  headers:=jsonb_build_object('Content-Type','application/json','x-trigger','pg_cron','Authorization','Bearer '||(select decrypted_secret from vault.decrypted_secrets where name='anchorline_poll_secret')),
  body:=jsonb_build_object('mode','poll','scheduled_for',date_trunc('minute',now())), timeout_milliseconds:=290000)$$);
-- read-only readiness check before the open (08:45 ET in summer and winter time); skipped by the function outside 08:30-09:30 ET
select cron.schedule('anchorline-ready', '45 12,13 * * 1-5', $$select net.http_post(url:='https://anchorline-poll.vercel.app/api/poll',
  headers:=jsonb_build_object('Content-Type','application/json','x-trigger','pg_cron','Authorization','Bearer '||(select decrypted_secret from vault.decrypted_secrets where name='anchorline_poll_secret')),
  body:=jsonb_build_object('mode','ready','scheduled_for',date_trunc('minute',now())), timeout_milliseconds:=60000)$$);
select cron.schedule('anchorline-cron-cleanup', '17 3 * * 0', $$delete from cron.job_run_details where end_time < now() - interval '21 days'$$);
-- dashboard (read-only role) may read the poll log
grant select on public.cloud_polls to anchorline_ro;
create policy ro_read on public.cloud_polls for select to anchorline_ro using (true);
