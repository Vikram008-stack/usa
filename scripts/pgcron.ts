import { pool } from "../lib/db";
(async () => {
  const c = pool();
  console.log((await c.query("select extname from pg_extension where extname in ('pg_cron','pg_net')")).rows);
  const url = "https://anchorline-pilot-three-rho.vercel.app/api/cycle";
  const sql = `select net.http_get(url:='${url}', headers:=jsonb_build_object('Authorization','Bearer ${process.env.CRON_SECRET}'), timeout_milliseconds:=120000)`;
  await c.query("select cron.unschedule(jobid) from cron.job where jobname='anchorline-pilot-cycle'");
  console.log((await c.query("select cron.schedule('anchorline-pilot-cycle','*/15 * * * *',$1)", [sql])).rows);
  console.log((await c.query("select jobname,schedule,active from cron.job")).rows);
  await c.end();
})().catch((e) => console.log("ERR", e.message));
