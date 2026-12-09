"""从冻结刊期生成可离线阅读的公开样刊。"""

import json
import re
from base64 import b64encode
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from typing import Any, Literal
from urllib.parse import quote

from fastapi.templating import Jinja2Templates

from .db import Database
from .models import BriefIssue, ProfileConfig, Settings, load_profile_config, load_sources_config

PACKAGE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")
BUCKET_LABELS = {
    "contrast": "视角对照", "explore": "跨界破茧", "core": "核心定制",
}
templates.env.globals["bucket_labels"] = BUCKET_LABELS


def private_source_ids(project_root: Path) -> set[str]:
    return {s.id for s in load_sources_config(project_root).sources if s.effective_visibility == "private"}


def public_issue(
    issue: BriefIssue,
    *,
    public_labels: bool = True,
    drop_private_only: bool = True,
    hidden_source_ids: set[str] | frozenset[str] = frozenset(),
) -> BriefIssue:
    result = issue.model_copy(deep=True)
    kept = []
    for card in result.items:
        private_refs = [ref for ref in card.evidence_refs if ref.visibility == "private"]
        card.evidence_refs = [ref for ref in card.evidence_refs if ref.visibility == "public"]
        if drop_private_only and private_refs and not card.evidence_refs:
            continue
        kept.append(card)
        if public_labels:
            private_label = card.topic_label
            if private_label and card.public_topic_label and private_label != card.public_topic_label:
                card.why_it_matters = card.why_it_matters.replace(private_label, card.public_topic_label)
            card.topic_label = card.public_topic_label
        if private_refs:
            if card.evidence_refs:
                # Frozen prose, including model summaries and contrast notes, can cite either source.
                primary = card.evidence_refs[0]
                card.title, card.what_happened = primary.title, primary.quote
                card.primary_url = primary.url
                card.why_it_matters = f"可从《{primary.title}》核对原文。"
                card.whats_new = card.contrast_note = None
                card.is_divergent = False
                card.unresolved = []
            else:
                card.primary_url = ""
            if card.explore_quote and not any(card.explore_quote in ref.quote for ref in card.evidence_refs):
                card.explore_quote = None
    if drop_private_only:
        result.items = kept
        result.source_results = [
            r for r in result.source_results if r.visibility == "public" and r.source_id not in hidden_source_ids
        ]
        for slot, card in enumerate(kept, 1):
            card.slot = slot
        result.bucket_counts = {b: sum(c.bucket == b for c in kept) for b in ("contrast", "explore", "core")}
        if len(kept) < len(issue.items):
            result.is_short_issue = True
    return result


def build_public_feed(issue: BriefIssue, *, hidden_source_ids: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    issue = public_issue(issue, hidden_source_ids=hidden_source_ids)
    public_fields = {
        "slot", "event_id", "bucket", "title", "what_happened", "why_it_matters", "whats_new",
        "primary_domain", "public_topic_label", "topic_label", "explore_question_label", "explore_quote",
        "is_divergent", "contrast_note", "discovery_count", "independent_source_count", "primary_url",
        "published_at", "evidence_refs",
    }
    feed = issue.model_dump(include={"brand_name", "tagline", "issue_date", "generated_at", "status",
                                    "bucket_counts", "backfill_notes", "is_short_issue", "source_results"})
    feed["items"] = [card.model_dump(include=public_fields) for card in issue.items]
    return feed


def build_llms_txt(issue: BriefIssue | None, profile: ProfileConfig, *, base_url: str = "") -> str:
    base = base_url.rstrip("/")
    lines = [f"# {profile.brand_name}", "", f"> {profile.tagline}", "", "## 只读接口", "",
             f"- [最新刊期]({base}/api/issues/latest)", f"- [公开订阅源]({base}/feed.json)",
             f"- [早报阅读索引]({base}/llms.txt)"]
    if issue:
        lines.extend(["", f"## {issue.issue_date} 早报", ""])
        for n, card in enumerate(public_issue(issue).items[:8], 1):
            lines.extend([f"{n}. **{card.title}** · {BUCKET_LABELS[card.bucket]} · {card.topic_label}",
                          f"   - 发生了什么：{card.what_happened}", f"   - 为何重要：{card.why_it_matters}"])
            if card.primary_url:
                lines.append(f"   - [原文]({card.primary_url})")
    return "\n".join(lines) + "\n"


def sanitize_public_event_detail(detail: dict[str, Any], profile: ProfileConfig) -> dict[str, Any]:
    event = dict(detail["event"])
    event["topic_label"] = profile.topic_label(event.pop("topic_id", None), public=True)
    evidence = [dict(row) for row in detail["evidences"] if row["visibility"] == "public"]
    public_ids = {row["id"] for row in evidence}
    for row in evidence:
        if any(version not in public_ids for version in re.findall(r'\bev_[0-9a-f]{12}\b', row['note'])):
            row['note'] = ''
    return {"event": event, "evidences": evidence,
            "discoveries": [row for row in detail["discoveries"] if row["evidence_version_id"] in public_ids
                            and not row["metrics"].get("_private_discovery")],
            "brief_appearances": detail["brief_appearances"], "inbox_items": [], "feedback": None}


def _inline_json(name: str, data: dict[str, Any]) -> str:
    text = json.dumps(data, ensure_ascii=False).replace("</", r"<\/").replace("<!--", r"\u003c!--")
    return f'<script id="{name}" type="application/json">{text}</script>'


def export_public_site(settings: Settings, out_dir: Path, *, issue_date: str | None = None,
                       format: Literal["auto", "spa", "html"] = "auto",
                       frontend_dist: Path | None = None) -> dict[str, Any]:
    dist_dir = frontend_dist or settings.project_root / "frontend" / "dist"
    index = dist_dir / "index.html"
    resolved = "spa" if format == "spa" or (format == "auto" and index.is_file()) else "html"
    if resolved == "spa" and not index.is_file():
        raise FileNotFoundError("未找到 frontend/dist/index.html，请先在 frontend/ 执行 npm run build")
    profile = load_profile_config(settings.project_root)
    pages = {}
    events = {}
    with closing(Database(settings.db_path)) as db:
        db.init_schema()
        date = issue_date or db.get_latest_issue_date()
        issue = db.get_issue(date) if date else None
        if issue is None:
            raise ValueError("尚无已生成的刊期可导出")
        issue = public_issue(issue, hidden_source_ids=private_source_ids(settings.project_root))
        context = {"is_static": True, "profile": profile, "issue": issue}
        for card in issue.items:
            event_id = card.event_id
            if not event_id or any(char in event_id for char in '/\\:*?"<>|\0'):
                raise ValueError(f"事件 ID 无法用作文件名：{event_id!r}")
            detail = db.get_event_detail(event_id, include_private=False)
            if detail is None:
                raise ValueError(f"找不到本期事件：{event_id}")
            # The event's original title may have come from its first, private discovery.
            detail["event"]["title"] = card.title
            events[event_id] = sanitize_public_event_detail(detail, profile)
            if resolved == "html":
                pages[f"events/{event_id}.html"] = templates.get_template("event.html").render(
                    **context, asset_prefix="..", root_prefix="..", detail=detail,
                )

    feed = build_public_feed(issue)
    for event_id, detail in events.items():
        pages[f"events/{event_id}.json"] = json.dumps(detail, ensure_ascii=False, indent=2) + "\n"
    pages["feed.json"] = json.dumps(feed, ensure_ascii=False, indent=2) + "\n"
    pages["llms.txt"] = build_llms_txt(issue, profile, base_url=settings.public_base_url)
    (out_dir / "events").mkdir(parents=True, exist_ok=True)
    for path in (out_dir / "events").iterdir():
        if (re.fullmatch(r"evt_[0-9a-f]{12}\.(json|html)", path.name) and path.is_file()
                and f"events/{path.name}" not in pages):
            path.unlink()
    files = []
    if resolved == "spa":
        html = index.read_text(encoding="utf-8").replace(" crossorigin ", " ")
        for source in sorted(dist_dir.rglob("*")):
            if source.is_file() and source != index:
                relative = source.relative_to(dist_dir)
                (out_dir / relative).parent.mkdir(parents=True, exist_ok=True)
                copyfile(source, out_dir / relative)
                files.append(relative.as_posix())
                # file:// 页面无法跨源加载 Vite 的 ES 模块，将入口随页面一起交付。
                if source.suffix == ".js":
                    for delimiter in ('"', "'"):
                        src = f"src={delimiter}./{relative.as_posix()}{delimiter}"
                        if src in html:
                            encoded = b64encode(source.read_bytes()).decode("ascii")
                            html = html.replace(src, f'src="data:text/javascript;base64,{encoded}"')
        scripts = '\n'.join(["<script>window.__SU_STATIC__ = true;</script>",
                             _inline_json("su-static-feed", feed), _inline_json("su-static-events", events)])
        pages["index.html"] = html.replace("</head>", scripts + "\n</head>", 1)
    else:
        pages["index.html"] = templates.get_template("index.html").render(
            **context, asset_prefix=".", root_prefix=".",
            event_href=lambda event_id: f"./events/{quote(event_id, safe='')}.html",
        )
        copyfile(PACKAGE_DIR / "static/style.css", out_dir / "style.css")
        files.append("style.css")
    for name, text in pages.items():
        (out_dir / name).write_text(text, encoding="utf-8")
    return {"issue_date": issue.issue_date, "format": resolved, "out_dir": str(out_dir),
            "cards": len(issue.items), "files": [*files, *pages]}
