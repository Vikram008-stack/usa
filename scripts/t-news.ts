import { scanNews } from "../lib/news";
import { q, pool } from "../lib/db";
(async () => {
  console.log(await scanNews());
  console.log(await q("select status,tier,count(*) from pilot.news_items group by 1,2 order by 1,2"));
  console.log(await q("select source,publisher,tier,status,symbols,left(title,70) t from pilot.news_items where status='new' limit 8"));
  console.log(await q("select where_,msg from pilot.errors order by id desc limit 5"));
  await pool().end();
})();
