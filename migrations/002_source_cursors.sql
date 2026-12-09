-- 记录各数据源增量抓取水位（例如 X API v2 的 since_id，避免重复拉取与重复计费）

CREATE TABLE IF NOT EXISTS source_cursors (
    source_id TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
