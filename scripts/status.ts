import { q, pool } from "../lib/db";
(async () => {
  console.log(await q("select ts, summary->'broker' b, summary->'buys' buys, summary->'news' ->>'stored' news, summary->'signals' sig, summary->'report' rep from pilot.run_log order by id desc limit 8"));
  console.log(await q("select cron_job from (select 1 cron_job) x"));
  console.log(await q("select jobid, status, start_time from cron.job_run_details order by start_time desc limit 4").catch(e=>[e.message]));
  console.log(await q("select ts,symbol,action,accepted,left(reason,100) r from pilot.decisions order by id desc limit 10"));
  console.log(await q("select id,symbol,status,qty,entry_price,stop_price,target_price from pilot.trades"));
  console.log(await q("select where_,left(msg,100) m,ts from pilot.errors order by id desc limit 6"));
  await pool().end();
})();
