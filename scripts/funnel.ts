import { q, pool } from "../lib/db";
(async () => {
  console.log("status:", await q("select status,count(*) n from pilot.news_items group by 1 order by 2 desc"));
  console.log("by source/status:", await q("select source,status,count(*) n from pilot.news_items group by 1,2 order by 1,3 desc"));
  console.log("nsyms dist (off_universe):", await q("select cardinality(symbols) c,count(*) n from pilot.news_items where status='off_universe' group by 1 order by 1"));
  console.log("sample no_symbol:", await q("select source,left(title,90) t from pilot.news_items where status='no_symbol' order by random() limit 6"));
  console.log("sample off_universe:", await q("select symbols,publisher,tier,left(title,70) t from pilot.news_items where status='off_universe' order by random() limit 8"));
  console.log("ai:", await q("select model,ok,count(*) n,sum(tokens_in) tin from pilot.ai_usage group by 1,2"));
  await pool().end();
})();
