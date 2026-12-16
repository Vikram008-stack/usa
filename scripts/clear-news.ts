import { q, pool } from "../lib/db";
(async () => { await q("truncate pilot.news_items cascade"); console.log("cleared"); await pool().end(); })();
