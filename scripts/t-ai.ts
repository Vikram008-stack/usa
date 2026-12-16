import { analyzeNew } from "../lib/signals";
import { q, pool } from "../lib/db";
(async () => {
  console.log(await analyzeNew(12));
  console.log(await q("select s.symbol,s.direction,s.confidence,s.importance,s.quote_ok,left(s.reason,110) r,n.publisher from pilot.signals s join pilot.news_items n on n.id=s.news_id"));
  console.log(await q("select model,purpose,tokens_in,tokens_out,ok from pilot.ai_usage order by id desc limit 5"));
  await pool().end();
})();
