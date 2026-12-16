import { runCycle } from "../lib/cycle";
import { q, pool } from "../lib/db";
(async () => {
  console.log(JSON.stringify(await runCycle(), null, 1));
  console.log("2nd (lock/overlap/idempotent):", JSON.stringify(await runCycle()).slice(0, 200));
  console.log(await q("select status,count(*) from pilot.news_items group by 1"));
  console.log(await q("select * from pilot.errors order by id desc limit 5"));
  console.log(await q("select version,summary from pilot.rules_versions"));
  await pool().end();
})();
