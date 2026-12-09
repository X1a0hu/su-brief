"""共享 Pydantic v2 数据模型与配置加载（所有模块统一依赖此契约）。"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Bucket = Literal["core", "explore", "contrast"]
Visibility = Literal["public", "private"]
InboxStatus = Literal["needs_context", "ready"]
VoteKind = Literal["useful", "noise", "serendipity"]
EvidenceRole = Literal["primary", "supporting", "contrast", "revision", "inbox"]
RunStatus = Literal["live", "degraded", "replay", "dry_run", "done", "uncertain", "failed"]


# ---- 配置模型 ----

class SourceConfig(BaseModel):
    id: str
    name: str
    adapter: Literal["rss", "hn", "imap", "x"]
    url: str = ""
    domain: str = "general"
    enabled: bool = True
    max_items: int = 25
    timeout_seconds: float = 12.0
    visibility: Visibility | None = None
    options: dict[str, Any] = Field(default_factory=dict)

    @property
    def effective_visibility(self) -> Visibility:
        if self.visibility is not None:
            return self.visibility
        return "private" if self.adapter in ("imap", "x") else "public"


class SourcesFileConfig(BaseModel):
    stale_days: int = 14
    default_timeout_seconds: float = 12.0
    default_max_items: int = 30
    no_fetch_domains: list[str] = Field(default_factory=list)
    sources: list[SourceConfig] = Field(default_factory=list)


class QuotaConfig(BaseModel):
    total: int = 8
    contrast: int = 1
    explore: int = 2
    core: int = 5


class SaturationConfig(BaseModel):
    event_cooldown_days: int = 7
    topic_window_issues: int = 3
    topic_decay_factor: float = 0.8
    max_per_topic_per_issue: int = 2
    max_per_source_per_issue: int | None = None


class FeedbackConfig(BaseModel):
    useful_delta: float = 1.0
    noise_delta: float = -1.0
    serendipity_delta: float = 2.0
    max_adjust_ratio: float = 0.20
    half_life_days: float = 30.0


class InterestConfig(BaseModel):
    id: str
    label: str
    public_label: str
    weight: float = 1.0
    domains: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class ExploreQuestionConfig(BaseModel):
    id: str
    label: str
    description: str
    keywords: list[str] = Field(default_factory=list)


class ProfileConfig(BaseModel):
    brand_name: str = "溯"
    tagline: str = "定制热点 · 破茧视角 · 原文可溯"
    timezone: str = "Asia/Shanghai"
    quota: QuotaConfig = Field(default_factory=QuotaConfig)
    saturation: SaturationConfig = Field(default_factory=SaturationConfig)
    feedback: FeedbackConfig = Field(default_factory=FeedbackConfig)
    muted_keywords: list[str] = Field(default_factory=list)
    interests: list[InterestConfig] = Field(default_factory=list)
    explore_questions: list[ExploreQuestionConfig] = Field(default_factory=list)

    def topic_label(self, topic_id: str | None, *, public: bool = False) -> str:
        if not topic_id:
            return "未分类"
        for item in self.interests:
            if item.id == topic_id:
                return item.public_label if public else item.label
        return topic_id

    def explore_label(self, question_id: str | None) -> str:
        if not question_id:
            return ""
        for item in self.explore_questions:
            if item.id == question_id:
                return item.label
        return question_id


class Settings(BaseModel):
    project_root: Path
    db_path: Path
    timezone: str = "Asia/Shanghai"
    api_token: str = ""
    feishu_webhook_url: str = ""
    feishu_webhook_secret: str = ""
    public_base_url: str = "http://127.0.0.1:8000"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1-mini"
    openai_api_mode: Literal["responses", "chat"] = "responses"
    openai_timeout_seconds: float = 45.0


# ---- 采集与运行契约 ----

class FetchedItem(BaseModel):
    source_id: str
    source_name: str
    external_id: str
    domain: str
    title: str
    raw_url: str
    canonical_url: str
    upstream_url: str | None = None
    published_at: str | None = None  # 未知时必须为 None
    fetched_at: str
    excerpt: str
    body_text: str
    content_hash: str
    outbound_links: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    visibility: Visibility = "public"


class SourceFetchResult(BaseModel):
    source_id: str
    source_name: str
    ok: bool
    fetched_count: int = 0
    kept_count: int = 0
    stale_filtered: int = 0
    duration_ms: int = 0
    error: str | None = None
    visibility: Visibility = "public"


class SnapshotFile(BaseModel):
    captured_at: str
    issue_date: str
    source_results: list[SourceFetchResult] = Field(default_factory=list)
    items: list[FetchedItem] = Field(default_factory=list)


# ---- 卡片与 API 契约 ----

class EvidenceRef(BaseModel):
    evidence_id: str
    source_name: str
    url: str
    title: str
    quote: str
    visibility: Visibility = "public"
    role: EvidenceRole = "primary"
    captured_at: str


class BriefCard(BaseModel):
    """冻结在 brief_items.card_json 中的展示快照。"""

    event_id: str
    slot: int
    bucket: Bucket
    intended_bucket: Bucket
    backfill_reason: str | None = None
    title: str
    what_happened: str
    why_it_matters: str
    whats_new: str | None = None  # 若为重入/更新事件，标明上次刊后新增
    primary_domain: str
    topic_id: str | None = None
    topic_label: str = ""
    public_topic_label: str = ""
    explore_question_id: str | None = None
    explore_question_label: str | None = None
    explore_quote: str | None = None
    is_divergent: bool = False
    contrast_note: str | None = None
    discovery_count: int = 1
    independent_source_count: int = 1
    score: float = 0.0
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    primary_url: str
    published_at: str | None = None


class BriefIssue(BaseModel):
    issue_date: str
    brand_name: str = "溯"
    tagline: str = ""
    generated_at: str
    status: RunStatus = "live"
    source_results: list[SourceFetchResult] = Field(default_factory=list)
    items: list[BriefCard] = Field(default_factory=list)
    bucket_counts: dict[str, int] = Field(default_factory=dict)
    backfill_notes: list[str] = Field(default_factory=list)
    is_short_issue: bool = False
    llm_used: bool = False


class LLMCardSummary(BaseModel):
    """卡片润色结果的结构校验模型。"""

    model_config = ConfigDict(extra="forbid")

    title_zh: str
    what_happened: str
    why_it_matters: str
    evidence_ids: list[str]
    quote: str
    unresolved: list[str]


class InboxCreateRequest(BaseModel):
    raw_text: str = Field(min_length=1, max_length=20_000)
    excerpt: str | None = Field(default=None, max_length=10_000)
    source_url: str | None = Field(default=None, max_length=2048)
    event_id: str | None = None


class InboxAppendExcerptRequest(BaseModel):
    excerpt: str = Field(min_length=1, max_length=10_000)


class InboxItemRecord(BaseModel):
    id: str
    idempotency_key: str | None = None
    raw_text: str
    excerpt: str | None = None
    source_url: str | None = None
    canonical_url: str | None = None
    title_candidate: str | None = None
    platform_hint: str = "web"
    status: InboxStatus
    event_id: str | None = None
    evidence_version_id: str | None = None
    visibility: Visibility = "private"
    created_at: str
    updated_at: str


class FeedbackRequest(BaseModel):
    event_id: str
    vote: VoteKind | None = None
    toggle_bookmark: bool = False
    clear_vote: bool = False


class FeedbackRecord(BaseModel):
    event_id: str
    vote: VoteKind | None = None
    bookmarked: bool = False
    bucket: str | None = None
    topic_id: str | None = None
    primary_domain: str | None = None
    explore_question_id: str | None = None
    updated_at: str = ""


class DeliveryResult(BaseModel):
    channel: str
    issue_date: str
    status: Literal["done", "dry_run", "skipped_duplicate", "uncertain", "failed"]
    payload: dict[str, Any] = Field(default_factory=dict)
    http_status: int | None = None
    error: str | None = None


# ---- 配置加载辅助 ----

def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        k = key.strip()
        v = val.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def find_project_root(start: Path | None = None) -> Path:
    base = (start or Path(__file__).resolve().parent.parent.parent).resolve()
    return base


def load_settings(project_root: Path | None = None) -> Settings:
    root = find_project_root(project_root)
    load_dotenv(root / ".env")
    raw_db = os.environ.get("SU_DB_PATH", "data/su.db").strip() or "data/su.db"
    db_path = Path(raw_db) if Path(raw_db).is_absolute() else (root / raw_db)
    return Settings(
        project_root=root,
        db_path=db_path,
        timezone=os.environ.get("SU_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai",
        api_token=os.environ.get("SU_API_TOKEN", "").strip(),
        feishu_webhook_url=os.environ.get("FEISHU_WEBHOOK_URL", "").strip(),
        feishu_webhook_secret=os.environ.get("FEISHU_WEBHOOK_SECRET", "").strip(),
        public_base_url=os.environ.get("SU_PUBLIC_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/"),
        openai_api_key=os.environ.get("OPENAI_API_KEY", "").strip(),
        openai_base_url=os.environ.get("OPENAI_BASE_URL", "").strip().rstrip("/") or "https://api.openai.com/v1",
        openai_model=os.environ.get("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini",
        openai_api_mode=os.environ.get("OPENAI_API_MODE", "responses").strip().lower() or "responses",
        openai_timeout_seconds=float(os.environ.get("OPENAI_TIMEOUT_SECONDS", "45") or 45),
    )


def load_sources_config(project_root: Path, *, include_local: bool = True) -> SourcesFileConfig:
    base_data = tomllib.loads((project_root / "config" / "sources.toml").read_text(encoding="utf-8"))
    base_cfg = SourcesFileConfig.model_validate(base_data)
    local_path = project_root / "config" / "sources.local.toml"
    if not include_local or not local_path.exists():
        return base_cfg

    local_data = tomllib.loads(local_path.read_text(encoding="utf-8"))
    merged_sources: dict[str, SourceConfig] = {s.id: s for s in base_cfg.sources}
    for raw_src in local_data.get("sources", []):
        src = SourceConfig.model_validate(raw_src)
        merged_sources[src.id] = src

    no_fetch = list(dict.fromkeys([*base_cfg.no_fetch_domains, *local_data.get("no_fetch_domains", [])]))
    return SourcesFileConfig(
        stale_days=int(local_data.get("stale_days", base_cfg.stale_days)),
        default_timeout_seconds=float(local_data.get("default_timeout_seconds", base_cfg.default_timeout_seconds)),
        default_max_items=int(local_data.get("default_max_items", base_cfg.default_max_items)),
        no_fetch_domains=no_fetch,
        sources=list(merged_sources.values()),
    )


def load_profile_config(project_root: Path) -> ProfileConfig:
    data = tomllib.loads((project_root / "config" / "profile.toml").read_text(encoding="utf-8"))
    return ProfileConfig.model_validate(data)
