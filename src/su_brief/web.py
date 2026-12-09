"""溯的本地早报、私人收件箱与 HTTP 接口。"""

from contextlib import closing
from datetime import date as Date
from functools import lru_cache
from hmac import compare_digest
from pathlib import Path
from sqlite3 import IntegrityError
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from .db import Database
from .export import PACKAGE_DIR, build_llms_txt, build_public_feed, private_source_ids, public_issue, templates
from .models import (
    FeedbackRequest, InboxAppendExcerptRequest, InboxCreateRequest, Settings,
    load_profile_config, load_settings, load_sources_config,
)


class InboxLink(BaseModel):
    event_id: str | None


class DailyOptions(BaseModel):
    use_llm: bool = True
    force: bool = False
    issue_date: Date | None = None


def read_payload(model: type[BaseModel]):
    async def read(request: Request):
        media_type = request.headers.get("Content-Type", "").partition(";")[0].lower()
        if media_type in {"application/x-www-form-urlencoded", "multipart/form-data"}:
            async with request.form() as form:
                data = dict(form)
        elif not await request.body():
            data = {}
        elif media_type == "application/json":
            try:
                data = await request.json()
            except ValueError as exc:
                raise HTTPException(422, "无效的 JSON") from exc
        else:
            raise HTTPException(415, "请提交 JSON 或表单")
        if model is DailyOptions and isinstance(data, dict):
            data = {**request.query_params, **data}
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors()) from exc
    return read


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


def create_app(settings: Settings | None = None, *, frontend_dist: Path | None = None) -> FastAPI:
    settings = settings or load_settings()
    profile = load_profile_config(settings.project_root)
    sources = load_sources_config(settings.project_root)
    with closing(Database(settings.db_path)) as db:
        db.init_schema()

    app = FastAPI(title=profile.brand_name)
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    dist_dir = frontend_dist if frontend_dist is not None else settings.project_root / "frontend" / "dist"
    if (dist_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist_dir / "assets"), name="assets")

    def serve_spa() -> HTMLResponse | None:
        index = dist_dir / "index.html"
        if index.is_file():
            html = index.read_text(encoding="utf-8")
            return HTMLResponse(html.replace('="./assets/', '="/assets/').replace("='./assets/", "='/assets/"))
        return None

    def render(request: Request, name: str, **context):
        return templates.TemplateResponse(request=request, name=name, context={
            "profile": profile, "is_static": False, "asset_prefix": "/static", "root_prefix": "",
            "event_href": lambda event_id: f"/events/{quote(event_id, safe='')}",
            "requires_token": bool(settings.api_token), **context,
        })

    def authorize(request: Request):
        if settings.api_token:
            scheme, _, bearer = request.headers.get("Authorization", "").partition(" ")
            tokens = [request.headers.get("X-API-Token", "")]
            if scheme.lower() == "bearer":
                tokens.append(bearer)
            if not any(compare_digest(t.encode(), settings.api_token.encode()) for t in tokens):
                raise HTTPException(401, "写入需要有效的 API Token", headers={"WWW-Authenticate": "Bearer"})

    write = [Depends(authorize)]

    @app.exception_handler(IntegrityError)
    async def invalid_relation(request: Request, exc: IntegrityError):
        return JSONResponse({"detail": "记录关联冲突，请核对事件 ID"}, status_code=409)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, date: Date | None = None):
        if request.query_params.get("ssr") != "1" and (spa := serve_spa()) is not None:
            return spa
        with closing(Database(settings.db_path)) as db:
            selected = date.isoformat() if date else db.get_latest_issue_date()
            issue = db.get_issue(selected) if selected else None
            feedback = db.get_feedback_map([card.event_id for card in issue.items]) if issue else {}
            return render(request, "index.html", issue=issue, selected=selected, issue_dates=db.list_issue_dates(),
                          feedback_map=feedback, counts=db.get_counts())

    @app.get("/events/{event_id}", response_class=HTMLResponse)
    def event(request: Request, event_id: str):
        with closing(Database(settings.db_path)) as db:
            detail = db.get_event_detail(event_id, include_private=True)
            if detail is None:
                raise HTTPException(404, "找不到这个事件")
            if request.query_params.get("ssr") != "1" and (spa := serve_spa()) is not None:
                return spa
            return render(request, "event.html", detail=detail)

    @app.get("/inbox", response_class=HTMLResponse)
    def inbox(request: Request):
        if request.query_params.get("ssr") != "1" and (spa := serve_spa()) is not None:
            return spa
        with closing(Database(settings.db_path)) as db:
            return render(request, "inbox.html", items=db.list_inbox_items())

    @app.get("/api/meta")
    def meta():
        with closing(Database(settings.db_path)) as db:
            return {
                "brand_name": profile.brand_name, "tagline": profile.tagline, "requires_token": bool(settings.api_token),
                "latest_issue_date": db.get_latest_issue_date(), "issue_dates": db.list_issue_dates(),
                "counts": db.get_counts(),
                "interests": [i.model_dump(include={"id", "label", "public_label"}) for i in profile.interests],
                "explore_questions": [q.model_dump(include={"id", "label", "description"}) for q in profile.explore_questions],
                "sources": [s.model_dump(include={"id", "name", "domain", "enabled"}) for s in sources.sources],
                "no_fetch_domains": sources.no_fetch_domains,
            }

    @app.get("/api/issues")
    def list_issues():
        with closing(Database(settings.db_path)) as db:
            return {"dates": db.list_issue_dates(), "latest": db.get_latest_issue_date()}

    @app.get("/api/issues/{issue_date}/bundle")
    def issue_bundle(issue_date: str):
        with closing(Database(settings.db_path)) as db:
            date = db.get_latest_issue_date() if issue_date == "latest" else issue_date
            issue = db.get_issue(date) if date else None
            if date is not None and issue is None:
                raise HTTPException(404, "找不到这个刊期")
            return {"issue": issue,
                    "feedback_map": db.get_feedback_map([card.event_id for card in issue.items]) if issue else {},
                    "issue_dates": db.list_issue_dates(), "counts": db.get_counts()}

    @app.get("/api/events/{event_id}")
    def get_event(event_id: str):
        with closing(Database(settings.db_path)) as db:
            detail = db.get_event_detail(event_id, include_private=True)
            if detail is None:
                raise HTTPException(404, "找不到这个事件")
            return detail

    @app.get("/api/inbox")
    def get_inbox():
        with closing(Database(settings.db_path)) as db:
            return {"items": db.list_inbox_items()}

    def latest_issue():
        with closing(Database(settings.db_path)) as db:
            date = db.get_latest_issue_date()
            return db.get_issue(date) if date else None

    @app.get("/llms.txt", response_class=PlainTextResponse)
    def llms_txt():
        return PlainTextResponse(build_llms_txt(latest_issue(), profile, base_url=settings.public_base_url),
                                 media_type="text/plain; charset=utf-8")

    @app.get("/feed.json")
    def feed():
        issue = latest_issue()
        if issue is None:
            raise HTTPException(404, "找不到这个刊期")
        return build_public_feed(issue, hidden_source_ids=private_source_ids(settings.project_root))

    @app.get("/api/issues/{issue_date}")
    def get_issue(issue_date: str):
        with closing(Database(settings.db_path)) as db:
            date = db.get_latest_issue_date() if issue_date == "latest" else issue_date
            issue = db.get_issue(date) if date else None
            if issue is None:
                raise HTTPException(404, "找不到这个刊期")
            return public_issue(issue, public_labels=False, hidden_source_ids=private_source_ids(settings.project_root))

    def inbox_list(request: Request, db: Database, notice: str):
        return render(request, "partials/inbox_list.html", items=db.list_inbox_items(), notice=notice)

    @app.post("/api/inbox", dependencies=write)
    def create_item(request: Request, payload: InboxCreateRequest = Depends(read_payload(InboxCreateRequest))):
        with closing(Database(settings.db_path)) as db:
            item, created = db.create_inbox_item(payload, no_fetch_domains=sources.no_fetch_domains,
                                                idempotency_key=request.headers.get("Idempotency-Key"))
            if is_htmx(request):
                notice = "已保存，可补一句看点" if item.status == "needs_context" else "已保存摘录"
                return inbox_list(request, db, notice if created else "这条内容已经保存")
            result = item.model_dump(include={"id", "status", "event_id", "platform_hint", "title_candidate"})
            return JSONResponse({**result, "created": created}, status_code=201 if created else 200)

    @app.post("/api/inbox/{item_id}/excerpt", dependencies=write)
    def append_excerpt(request: Request, item_id: str,
                       payload: InboxAppendExcerptRequest = Depends(read_payload(InboxAppendExcerptRequest))):
        if not payload.excerpt.strip():
            raise HTTPException(422, "请填写摘录")
        with closing(Database(settings.db_path)) as db:
            item = db.append_inbox_excerpt(item_id, payload.excerpt)
            if item is None:
                raise HTTPException(404, "找不到收件箱条目")
            return inbox_list(request, db, "已补充摘录") if is_htmx(request) else item

    @app.post("/api/inbox/{item_id}/link", dependencies=write)
    def link_item(request: Request, item_id: str, payload: InboxLink = Depends(read_payload(InboxLink))):
        event_id = (payload.event_id or "").strip() or None
        with closing(Database(settings.db_path)) as db:
            if event_id and db.get_event_detail(event_id, include_private=False) is None:
                raise HTTPException(404, "找不到这个事件")
            item = db.link_inbox_to_event(item_id, event_id)
            if item is None:
                raise HTTPException(404, "找不到收件箱条目")
            return inbox_list(request, db, "已更新事件关联") if is_htmx(request) else item

    @app.post("/api/feedback", dependencies=write)
    def feedback(request: Request, payload: FeedbackRequest = Depends(read_payload(FeedbackRequest))):
        with closing(Database(settings.db_path)) as db:
            try:
                record = db.upsert_feedback(payload)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        if is_htmx(request):
            return render(request, "partials/feedback_bar.html", feedback=record, event_id=payload.event_id)
        return record

    @app.post("/api/runs/daily", dependencies=write)
    def run_daily(options: DailyOptions = Depends(read_payload(DailyOptions))):
        from .pipeline import run_daily_pipeline

        date = options.issue_date.isoformat() if options.issue_date else None
        issue, run_id, _ = run_daily_pipeline(settings, issue_date=date, use_llm=options.use_llm, force=options.force)
        return {"issue_date": issue.issue_date, "status": issue.status, "cards": len(issue.items), "run_id": run_id}

    @app.get("/health")
    def health():
        with closing(Database(settings.db_path)) as db:
            return {"ok": True, "counts": db.get_counts()}

    return app


@lru_cache(maxsize=1)
def __getattr__(name: str):
    # uvicorn su_brief.web:app 首次访问时才初始化默认数据库。
    if name == "app":
        return create_app()
    raise AttributeError(name)
