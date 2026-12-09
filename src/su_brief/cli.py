"""su 命令行入口。"""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import httpx
import uvicorn

from .db import Database
from .delivery import send_brief
from .export import export_public_site
from .models import load_settings
from .web import create_app


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="su", description="溯 · 个人早报")
    commands = cli.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="运行每日排刊")
    push = commands.add_parser("push", help="推送指定或最新刊期")
    export = commands.add_parser("export", help="导出公开静态样刊")
    serve = commands.add_parser("serve", help="启动本地 Web 站")
    commands.add_parser("status", help="查看数据库与最近运行")
    for command in (run, push, export):
        command.add_argument("--date", type=date.fromisoformat, metavar="YYYY-MM-DD", help="刊期日期")
    for command in (run, push):
        command.add_argument("--force", action="store_true", help="强制重新执行")
        command.add_argument("--dry-run", action="store_true", help="生成推送卡片并跳过实际发送")
    run.add_argument("--replay", type=Path, metavar="PATH", help="从采集快照回放")
    run.add_argument("--no-llm", action="store_true", help="使用离线摘要")
    run.add_argument("--push", action="store_true", help="出刊后推送到飞书")
    push.add_argument("--channel", choices=["feishu"], default="feishu")
    push.add_argument("--out", type=Path, metavar="PATH", help="写出飞书卡片 JSON")
    export.add_argument("--out-dir", type=Path, default=Path("site"), help="样刊输出目录")
    export.add_argument("--format", choices=("auto", "spa", "html"), default="auto", help="样刊导出格式")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    return cli


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as exc:
        return 1 if exc.code else 0
    try:
        settings = load_settings()
        if args.command == "serve":
            uvicorn.run(create_app(settings), host=args.host, port=args.port)
            return 0
        if args.command == "status":
            with closing(Database(settings.db_path)) as db:
                db.init_schema()
                print(json.dumps({"db_path": str(settings.db_path), "counts": db.get_counts(),
                                  "latest_issue_date": db.get_latest_issue_date(), "runs": db.get_latest_runs(limit=5)},
                                 ensure_ascii=False, indent=2))
            return 0

        issue_date = args.date.isoformat() if args.date else None
        if args.command == "export":
            result = export_public_site(settings, args.out_dir, issue_date=issue_date, format=args.format)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "run":
            from .pipeline import run_daily_pipeline

            issue, run_id, snapshot = run_daily_pipeline(settings, issue_date=issue_date, replay_path=args.replay,
                                                         use_llm=not args.no_llm, force=args.force)
            print(f"刊期 {issue.issue_date} · {len(issue.items)} 则 · {issue.status} · 运行 {run_id}")
            if snapshot:
                print(f"采集快照 {snapshot}")
            if not args.push:
                return 0

        with closing(Database(settings.db_path)) as db:
            db.init_schema()
            if args.command == "push":
                selected = issue_date or db.get_latest_issue_date()
                issue = db.get_issue(selected) if selected else None
                if issue is None:
                    raise ValueError("找不到可推送的刊期，请先运行 su run")
            delivery = send_brief(issue, settings, db, channel=getattr(args, "channel", "feishu"),
                                  dry_run=args.dry_run, force=args.force)
        if args.command == "push" and args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(delivery.payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{delivery.channel} · {delivery.issue_date} · {delivery.status}")
        if delivery.error:
            print(delivery.error, file=sys.stderr)
        return int(delivery.status in {"failed", "uncertain"})
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, sqlite3.Error, httpx.HTTPError) as exc:
        print(f"su：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
