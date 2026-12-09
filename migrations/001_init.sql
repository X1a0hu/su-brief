-- 溯 (su-brief) v0.1 SQLite Schema (WAL mode enabled in db.py)

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- 1. 渠道发现记录：保留每次在不同渠道看到某个 URL 的事实
CREATE TABLE IF NOT EXISTS discoveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    raw_url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'general',
    published_at TEXT,              -- 无法确定时必须为 NULL，禁止用 fetched_at 冒充
    fetched_at TEXT NOT NULL,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    evidence_version_id TEXT NOT NULL,
    UNIQUE(source_id, external_id),
    FOREIGN KEY(evidence_version_id) REFERENCES evidence_versions(id)
);

-- 2. 证据版本：同 URL 内容变更保留新版本；多渠道完全相同内容共享版本
CREATE TABLE IF NOT EXISTS evidence_versions (
    id TEXT PRIMARY KEY,
    canonical_url TEXT NOT NULL,
    upstream_url TEXT,              -- 若明确指向一手原文（如 HN 外链），记录在此
    source_name TEXT NOT NULL,
    title TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    body_text TEXT NOT NULL,
    outbound_links_json TEXT NOT NULL DEFAULT '[]',
    visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public', 'private')),
    is_truncated INTEGER NOT NULL DEFAULT 0,
    captured_at TEXT NOT NULL,
    UNIQUE(canonical_url, content_hash)
);

-- 3. 稳定事件与演化关联
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    canonical_key TEXT,             -- 明确事件标识（如一手 URL 规范值或 repo:release），可为空
    title TEXT NOT NULL,
    primary_domain TEXT NOT NULL DEFAULT 'general',
    topic_id TEXT,                  -- 命中的细主题 id（如 agent_coding / ai_deals）
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_published_issue TEXT,      -- 最近一次入刊日期 YYYY-MM-DD
    last_published_sig TEXT,        -- 最近入刊时的证据版本集合签名（判断有无实质新增）
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS event_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    evidence_version_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'primary'
        CHECK(role IN ('primary', 'supporting', 'contrast', 'revision', 'inbox')),
    note TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL,
    UNIQUE(event_id, evidence_version_id),
    FOREIGN KEY(event_id) REFERENCES events(id),
    FOREIGN KEY(evidence_version_id) REFERENCES evidence_versions(id)
);

-- 4. 个人社媒/碎片收件箱（X / 小红书 / 即刻 / L 站等，保存不依赖目标站点在线）
CREATE TABLE IF NOT EXISTS inbox_items (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    raw_text TEXT NOT NULL,
    excerpt TEXT,
    source_url TEXT,
    canonical_url TEXT,
    title_candidate TEXT,
    platform_hint TEXT NOT NULL DEFAULT 'web',
    status TEXT NOT NULL CHECK(status IN ('needs_context', 'ready')),
    event_id TEXT,
    evidence_version_id TEXT,
    visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('public', 'private')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(event_id) REFERENCES events(id),
    FOREIGN KEY(evidence_version_id) REFERENCES evidence_versions(id)
);

-- 5. 冻结日刊条目（历史刊期可复现）
CREATE TABLE IF NOT EXISTS brief_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_date TEXT NOT NULL,       -- YYYY-MM-DD (Asia/Shanghai)
    slot INTEGER NOT NULL,          -- 1..8
    event_id TEXT NOT NULL,
    bucket TEXT NOT NULL CHECK(bucket IN ('core', 'explore', 'contrast')),
    intended_bucket TEXT NOT NULL CHECK(intended_bucket IN ('core', 'explore', 'contrast')),
    backfill_reason TEXT,
    topic_id TEXT,
    explore_question_id TEXT,
    score REAL NOT NULL,
    is_divergent INTEGER NOT NULL DEFAULT 0, -- 仅对同一可核查命题有不相容判断时为 1
    card_json TEXT NOT NULL,        -- 冻结的展示快照 BriefCard JSON
    created_at TEXT NOT NULL,
    UNIQUE(issue_date, slot),
    UNIQUE(issue_date, event_id),
    FOREIGN KEY(event_id) REFERENCES events(id)
);

-- 6. 单用户反馈（可撤销/改选，收藏独立）
CREATE TABLE IF NOT EXISTS feedback (
    event_id TEXT PRIMARY KEY,
    vote TEXT CHECK(vote IN ('useful', 'noise', 'serendipity') OR vote IS NULL),
    bookmarked INTEGER NOT NULL DEFAULT 0,
    bucket TEXT,
    topic_id TEXT,
    primary_domain TEXT,
    explore_question_id TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(event_id) REFERENCES events(id)
);

-- 7. 可恢复任务与投递状态 + 运行追踪
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE NOT NULL,
    task_type TEXT NOT NULL,        -- 'daily_run' | 'feishu_push' | 'deep_dive'
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'done', 'uncertain', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,             -- 'daily' | 'push' | 'export'
    issue_date TEXT,
    status TEXT NOT NULL CHECK(status IN ('live', 'degraded', 'replay', 'dry_run', 'done', 'uncertain', 'failed')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    usage_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT NOT NULL DEFAULT '{}',
    trace_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_discoveries_canon ON discoveries(canonical_url);
CREATE INDEX IF NOT EXISTS idx_evidence_canon ON evidence_versions(canonical_url);
CREATE INDEX IF NOT EXISTS idx_evidence_upstream ON evidence_versions(upstream_url);
CREATE INDEX IF NOT EXISTS idx_events_canon_key ON events(canonical_key);
CREATE INDEX IF NOT EXISTS idx_brief_issue ON brief_items(issue_date, slot);
CREATE INDEX IF NOT EXISTS idx_inbox_created ON inbox_items(created_at DESC);
