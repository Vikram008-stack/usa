CREATE TABLE IF NOT EXISTS config_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, version INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('draft','active','archived')),
  created_at TEXT NOT NULL, author TEXT NOT NULL, note TEXT, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS change_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, version INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS engine_state(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS news_events(
  event_id TEXT PRIMARY KEY, article_id TEXT, symbol TEXT, headline TEXT, source TEXT, url TEXT, published_at TEXT, received_at TEXT,
  category TEXT, subcategory TEXT, sentiment TEXT, credibility REAL, materiality REAL, confidence REAL, news_score REAL,
  stage TEXT, status TEXT, decision TEXT, config_version INTEGER, journey TEXT);
CREATE INDEX IF NOT EXISTS ix_news_pub ON news_events(published_at);
CREATE TABLE IF NOT EXISTS positions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT, symbol TEXT, mode TEXT, kind TEXT NOT NULL CHECK(kind IN ('shadow','engineering_test','strategy_paper')),
  status TEXT NOT NULL, qty REAL, entry_price REAL, entry_time TEXT, target_price REAL, stop_price REAL, deadline TEXT,
  exit_price REAL, exit_time TEXT, exit_reason TEXT, pnl REAL, last_price REAL, last_price_time TEXT, exit_score REAL, broker_order_id TEXT, client_order_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS orders(
  client_order_id TEXT PRIMARY KEY, broker_order_id TEXT, symbol TEXT, side TEXT, qty REAL, kind TEXT, status TEXT, submitted_at TEXT,
  updated_at TEXT, filled_qty REAL, filled_avg_price REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS ingestion_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, source TEXT NOT NULL, ok INTEGER NOT NULL, rows INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS api_errors(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, source TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS worker_heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), ts TEXT NOT NULL, detail TEXT);
