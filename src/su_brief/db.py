from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import (BriefCard, BriefIssue, EvidenceRole, FeedbackRecord, FeedbackRequest,
                     FetchedItem, InboxCreateRequest, InboxItemRecord, RunStatus)


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    userinfo, sep, host = parts.netloc.rpartition('@')
    tracking = {'spm_id_from', 'ref', 'from', 'vd_source', 'fbclid', 'gclid'}
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in tracking and not k.lower().startswith('utm_')]
    return urlunsplit((parts.scheme, userinfo + sep + host.lower(), parts.path.rstrip('/'),
                       urlencode(query), ''))


def now_iso_utc() -> str:
    return datetime.now(UTC).isoformat(timespec='seconds')


def today_issue_date(tz_name: str = 'Asia/Shanghai') -> str:
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name not in ('Asia/Shanghai', 'UTC'):
            raise
        tz = timezone(timedelta(hours=8)) if tz_name == 'Asia/Shanghai' else UTC
    return datetime.now(tz).date().isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def evidence_signature(ids) -> str:
    return sha256_text('|'.join(sorted(ids)))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


_URL = re.compile(r'''https?://[^\s<>"'，。！？、（）【】]+''', re.I)


def _platform(url: str) -> str:
    host = urlsplit(url).hostname or ''
    for platform, domains in {
        'x': ('x.com', 'twitter.com', 't.co'), 'xiaohongshu': ('xiaohongshu.com', 'xhslink.com'),
        'jike': ('okjike.com', 'jike.city'), 'linuxdo': ('linux.do',), 'github': ('github.com',),
        'bilibili': ('bilibili.com', 'b23.tv'),
    }.items():
        if any(host == d or host.endswith('.' + d) for d in domains):
            return platform
    return 'web'


class Database:
    def __init__(self, db_path: Path, migrations_dir: Path | None = None):
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.migrations_dir = migrations_dir or Path(__file__).resolve().parents[2] / 'migrations'
        self.conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self._lock = RLock()

    @contextmanager
    def _write(self):
        with self._lock, self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            yield self.conn

    def _rows(self, sql, args=()):
        with self._lock:
            return [dict(row) for row in self.conn.execute(sql, args)]

    def _one(self, sql, args=()):
        with self._lock:
            row = self.conn.execute(sql, args).fetchone()
            return dict(row) if row is not None else None

    def init_schema(self) -> None:
        with self._lock:
            self.conn.execute('PRAGMA journal_mode=WAL')
            self.conn.execute('PRAGMA foreign_keys=ON')
        with self._write() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)')
            for path in sorted(self.migrations_dir.glob('*.sql')):
                if self._one('SELECT version FROM schema_migrations WHERE version=?', (path.name,)):
                    continue
                # executescript commits an existing transaction. Execute complete statements in-place.
                statement = ''
                for line in path.read_text(encoding='utf-8').splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        conn.execute(statement)
                        statement = ''
                if statement.strip():
                    conn.execute(statement)
                conn.execute('INSERT INTO schema_migrations VALUES (?,?)', (path.name, now_iso_utc()))

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def get_source_cursors(self) -> dict[str, str]:
        return {r['source_id']: r['cursor'] for r in self._rows('SELECT source_id,cursor FROM source_cursors')}

    def set_source_cursor(self, source_id: str, cursor: str) -> None:
        with self._write() as conn:
            conn.execute('''INSERT INTO source_cursors (source_id,cursor,updated_at) VALUES (?,?,?)
                ON CONFLICT(source_id) DO UPDATE SET cursor=excluded.cursor,updated_at=excluded.updated_at''',
                (source_id, cursor, now_iso_utc()))

    def record_fetched_item(self, item: FetchedItem) -> tuple[str, bool, bool]:
        url = normalize_url(item.canonical_url)
        with self._write() as conn:
            existing = self._one('SELECT id,visibility FROM evidence_versions WHERE canonical_url=? AND content_hash=?',
                                 (url, item.content_hash))
            evidence_id = existing['id'] if existing else 'ev_' + sha256_text(url + '\n' + item.content_hash)[:12]
            if not existing:
                conn.execute('''INSERT INTO evidence_versions (id,canonical_url,upstream_url,source_name,title,
                    content_hash,excerpt,body_text,outbound_links_json,captured_at,visibility) VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
                    (evidence_id, url, normalize_url(item.upstream_url) if item.upstream_url else None,
                     item.source_name, item.title, item.content_hash, item.excerpt, item.body_text,
                     _json(item.outbound_links), item.fetched_at, item.visibility))
            elif existing['visibility'] == 'private' and item.visibility == 'public':
                conn.execute('''UPDATE evidence_versions SET visibility='public', source_name=?,title=?,excerpt=?,
                    body_text=?,outbound_links_json=?,upstream_url=? WHERE id=?''', (item.source_name, item.title,
                    item.excerpt, item.body_text, _json(item.outbound_links),
                    normalize_url(item.upstream_url) if item.upstream_url else None, evidence_id))
            metrics = dict(item.metrics)
            if item.visibility == 'private':
                metrics['_private_discovery'] = True
            inserted = conn.execute('''INSERT INTO discoveries (source_id,external_id,raw_url,canonical_url,
                title,domain,published_at,fetched_at,metrics_json,evidence_version_id) VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source_id,external_id) DO NOTHING''',
                (item.source_id, item.external_id, item.raw_url, url, item.title, item.domain,
                 item.published_at, item.fetched_at, _json(metrics), evidence_id)).rowcount
            return evidence_id, existing is None, bool(inserted)

    def upsert_event_for_evidence(self, *, canonical_key: str | None, title: str, primary_domain: str,
                                  topic_id: str | None, evidence_version_id: str, role: EvidenceRole,
                                  seen_at: str, note: str = '') -> tuple[str, bool, bool]:
        with self._write() as conn:
            event = self._one('SELECT id FROM events WHERE canonical_key=?', (canonical_key,)) if canonical_key else None
            if event:
                event_id = event['id']
                conn.execute('''UPDATE events SET last_seen_at=max(last_seen_at,?),topic_id=coalesce(topic_id,?)
                    WHERE id=?''', (seen_at, topic_id, event_id))
                previous = self._one('''SELECT v.id FROM event_evidence ee JOIN evidence_versions v
                    ON v.id=ee.evidence_version_id WHERE ee.event_id=? AND v.id<>? AND v.canonical_url=
                    (SELECT canonical_url FROM evidence_versions WHERE id=?) LIMIT 1''',
                    (event_id, evidence_version_id, evidence_version_id))
                if previous:
                    role = 'revision'
                    note = f'{note} 同一 URL 的新内容版本，前版 {previous["id"]}。'.strip()
            else:
                event_id = 'evt_' + sha256_text(canonical_key or uuid4().hex)[:12]
                conn.execute('''INSERT INTO events (id,canonical_key,title,primary_domain,topic_id,first_seen_at,
                    last_seen_at) VALUES (?,?,?,?,?,?,?)''',
                    (event_id, canonical_key or None, title, primary_domain, topic_id, seen_at, seen_at))
            inserted = conn.execute('''INSERT INTO event_evidence (event_id,evidence_version_id,role,note,added_at)
                VALUES (?,?,?,?,?) ON CONFLICT(event_id,evidence_version_id) DO NOTHING''',
                (event_id, evidence_version_id, role, note, seen_at)).rowcount
            return event_id, event is None, bool(inserted)

    def _materials(self, event_id, include_private):
        visibility = '' if include_private else " AND v.visibility='public'"
        joined = ''' FROM event_evidence ee JOIN evidence_versions v ON v.id=ee.evidence_version_id'''
        evidences = self._rows('SELECT v.*,ee.role,ee.note,ee.added_at' + joined + ' WHERE ee.event_id=?'
                               + visibility + ' ORDER BY ee.id', (event_id,))
        for ev in evidences:
            ev['outbound_links'] = json.loads(ev['outbound_links_json'])
        discoveries = self._rows('SELECT d.*' + joined + ''' JOIN discoveries d ON d.evidence_version_id=v.id
            WHERE ee.event_id=?''' + visibility + ('' if include_private else
            " AND coalesce(json_extract(d.metrics_json,'$._private_discovery'),0)=0") + ' ORDER BY d.id', (event_id,))
        for d in discoveries:
            d['metrics'] = json.loads(d['metrics_json'])
        return evidences, discoveries

    def get_active_events_with_evidence(self, *, limit: int = 200) -> list[dict[str, Any]]:
        result = []
        for event in self._rows("SELECT * FROM events WHERE status='active' ORDER BY last_seen_at DESC,id LIMIT ?", (limit,)):
            evidences, discoveries = self._materials(event['id'], True)
            origins = {urlsplit(e['upstream_url'] or e['canonical_url']).hostname for e in evidences
                       if e['visibility'] == 'public'}
            result.append(dict(event=event, evidences=evidences, discoveries=discoveries,
                               discovery_count=len(discoveries), independent_source_count=len(origins - {None})))
        return result

    def get_event_detail(self, event_id: str, *, include_private: bool = True) -> dict[str, Any] | None:
        event = self._one('SELECT * FROM events WHERE id=?', (event_id,))
        if not event:
            return None
        evidences, discoveries = self._materials(event_id, include_private)
        inbox = self._rows('SELECT * FROM inbox_items WHERE event_id=? ORDER BY created_at DESC', (event_id,)) if include_private else []
        appearances = self._rows('''SELECT issue_date,slot,bucket,intended_bucket,backfill_reason FROM brief_items
                                   WHERE event_id=? ORDER BY issue_date DESC''', (event_id,))
        return dict(event=event, evidences=evidences, discoveries=discoveries,
                    inbox_items=[InboxItemRecord(**r) for r in inbox], brief_appearances=appearances,
                    feedback=self.get_feedback_map([event_id]).get(event_id) if include_private else None)

    def get_recent_topic_counts(self, *, before_issue_date: str, window_issues: int) -> dict[str, int]:
        dates = [d for d in self.list_issue_dates(-1) if d < before_issue_date][:window_issues]
        rows = self._rows('''SELECT topic_id,count(*) AS n FROM brief_items WHERE topic_id IS NOT NULL
                          AND issue_date IN (SELECT value FROM json_each(?)) GROUP BY topic_id''', (_json(dates),))
        return {r['topic_id']: r['n'] for r in rows}

    def get_all_feedback(self) -> list[FeedbackRecord]:
        return [FeedbackRecord(**r) for r in self._rows('SELECT * FROM feedback')]

    def get_feedback_map(self, event_ids: list[str]) -> dict[str, FeedbackRecord]:
        rows = self._rows('SELECT * FROM feedback WHERE event_id IN (SELECT value FROM json_each(?))', (_json(event_ids),))
        return {r['event_id']: FeedbackRecord(**r) for r in rows}

    def upsert_feedback(self, req: FeedbackRequest) -> FeedbackRecord:
        with self._write() as conn:
            current = self.get_feedback_map([req.event_id]).get(req.event_id) or FeedbackRecord(event_id=req.event_id)
            event = self._one('SELECT * FROM events WHERE id=?', (req.event_id,))
            if not event:
                raise ValueError('事件不存在')
            last = self._one('SELECT * FROM brief_items WHERE event_id=? ORDER BY issue_date DESC LIMIT 1', (req.event_id,)) or {}
            vote = current.vote
            if req.clear_vote or (req.vote is not None and req.vote == vote):
                vote = None
            elif req.vote is not None:
                vote = req.vote
            record = FeedbackRecord(event_id=req.event_id, vote=vote, bookmarked=current.bookmarked ^ req.toggle_bookmark,
                                    bucket=last.get('bucket'), topic_id=last.get('topic_id') or event['topic_id'],
                                    primary_domain=json.loads(last['card_json'])['primary_domain'] if last else event['primary_domain'],
                                    explore_question_id=last.get('explore_question_id'),
                                    updated_at=now_iso_utc())
            conn.execute('''INSERT OR REPLACE INTO feedback (event_id,vote,bookmarked,bucket,topic_id,primary_domain,
                explore_question_id,updated_at) VALUES (:event_id,:vote,:bookmarked,:bucket,:topic_id,:primary_domain,
                :explore_question_id,:updated_at)''', record.model_dump())
            return record

    def save_issue(self, issue: BriefIssue, *, force: bool = False) -> bool:
        with self._write() as conn:
            if self.get_issue(issue.issue_date) is not None and not force:
                return False
            removed = self._rows('SELECT event_id FROM brief_items WHERE issue_date=?', (issue.issue_date,))
            conn.execute('DELETE FROM brief_items WHERE issue_date=?', (issue.issue_date,))
            for card in issue.items:
                conn.execute('''INSERT INTO brief_items (issue_date,slot,event_id,bucket,intended_bucket,backfill_reason,
                    topic_id,explore_question_id,score,is_divergent,card_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (issue.issue_date, card.slot, card.event_id, card.bucket, card.intended_bucket, card.backfill_reason,
                     card.topic_id, card.explore_question_id, card.score, card.is_divergent, card.model_dump_json(), issue.generated_at))
                ids = conn.execute('SELECT evidence_version_id FROM event_evidence WHERE event_id=?', (card.event_id,))
                conn.execute('''UPDATE events SET last_published_issue=?,last_published_sig=? WHERE id=?
                              AND (last_published_issue IS NULL OR last_published_issue<=?)''',
                             (issue.issue_date, evidence_signature(r[0] for r in ids), card.event_id, issue.issue_date))
            for event_id in {r['event_id'] for r in removed} - {c.event_id for c in issue.items}:
                last = self._one('SELECT issue_date,card_json FROM brief_items WHERE event_id=? ORDER BY issue_date DESC LIMIT 1', (event_id,))
                sig = evidence_signature(r.evidence_id for r in BriefCard.model_validate_json(last['card_json']).evidence_refs) if last else None
                conn.execute('UPDATE events SET last_published_issue=?,last_published_sig=? WHERE id=? AND last_published_issue=?',
                             (last['issue_date'] if last else None, sig, event_id, issue.issue_date))
            # Persist issue-level metadata atomically, including legitimate zero-card issues.
            self._put_job(f'daily:{issue.issue_date}', 'daily_run', 'done', issue.model_dump(exclude={'items'}), None, False)
            return True

    def get_issue(self, issue_date: str) -> BriefIssue | None:
        rows = self._rows('SELECT card_json,created_at FROM brief_items WHERE issue_date=? ORDER BY slot', (issue_date,))
        job = self.get_job_by_key(f'daily:{issue_date}')
        metadata = json.loads(job['payload_json']) if job and job['status'] == 'done' else {}
        if not rows and not metadata:
            return None
        last = self._one('''SELECT * FROM runs WHERE kind='daily' AND issue_date=? AND finished_at IS NOT NULL
                         AND status IN ('live','degraded','replay') ORDER BY rowid DESC LIMIT 1''', (issue_date,))
        if last:
            summary = json.loads(last['summary_json'])
            for key in ('source_results', 'llm_used', 'generated_at'):
                if key in summary:
                    metadata.setdefault(key, summary[key])
            metadata.setdefault('status', last['status'])
            metadata.setdefault('generated_at', last['finished_at'])
        cards = [BriefCard.model_validate_json(r['card_json']) for r in rows]
        metadata.setdefault('generated_at', rows[0]['created_at'] if rows else now_iso_utc())
        metadata.setdefault('bucket_counts', {b: sum(c.bucket == b for c in cards) for b in ('core', 'explore', 'contrast')})
        metadata.setdefault('is_short_issue', len(cards) < 8)
        metadata['issue_date'] = issue_date
        return BriefIssue(**metadata, items=cards)

    def get_latest_issue_date(self) -> str | None:
        return next(iter(self.list_issue_dates(1)), None)

    def list_issue_dates(self, limit: int = 30) -> list[str]:
        return [r['issue_date'] for r in self._rows('''SELECT issue_date FROM brief_items UNION SELECT
            json_extract(payload_json,'$.issue_date') FROM jobs WHERE task_type='daily_run' AND status='done'
            AND idempotency_key LIKE 'daily:%' ORDER BY 1 DESC LIMIT ?''', (limit,))]

    def create_inbox_item(self, req: InboxCreateRequest, *, no_fetch_domains: list[str],
                          idempotency_key: str | None = None) -> tuple[InboxItemRecord, bool]:
        with self._write() as conn:
            if idempotency_key:
                prior = self._one('SELECT * FROM inbox_items WHERE idempotency_key=?', (idempotency_key,))
                if prior:
                    return InboxItemRecord(**prior), False
            match = _URL.search(req.source_url or '') or _URL.search(req.raw_text)
            url = match[0].rstrip('.,;!?)）]') if match else None
            canonical = normalize_url(url) if url else None
            title_text = re.split(r'复制(?:本条|这条|此条|后|链接).*?(?:小红书|即刻)|打开(?:小红书|即刻)',
                                  _URL.sub('', req.raw_text), maxsplit=1)[0].strip()
            title = next((line.strip()[:60] for line in title_text.splitlines() if line.strip()), None)
            event = self._one('SELECT id FROM events WHERE id=?', (req.event_id,))
            if not event and canonical:
                event = self._one('SELECT id FROM events WHERE canonical_key=?', (canonical,))
            item_id, now = 'in_' + uuid4().hex[:12], now_iso_utc()
            conn.execute('''INSERT INTO inbox_items (id,idempotency_key,raw_text,source_url,canonical_url,title_candidate,
                platform_hint,status,event_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'needs_context',?,?,?)''',
                (item_id, idempotency_key or None, req.raw_text, url, canonical, title, _platform(url or ''),
                 event['id'] if event else None, now, now))
            record = self.get_inbox_item(item_id)
            return (self._set_excerpt(record, req.excerpt.strip()) if req.excerpt and req.excerpt.strip() else record), True

    def _detach_inbox(self, record):
        self.conn.execute('''DELETE FROM event_evidence WHERE event_id=? AND evidence_version_id=? AND role='inbox'
            AND NOT EXISTS (SELECT 1 FROM inbox_items WHERE id<>? AND event_id=? AND evidence_version_id=?)''',
            (record.event_id, record.evidence_version_id, record.id, record.event_id, record.evidence_version_id))

    def _attach_inbox(self, event_id, evidence_id, now):
        if event_id and evidence_id:
            self.conn.execute('''INSERT INTO event_evidence (event_id,evidence_version_id,role,added_at)
                VALUES (?,?,'inbox',?) ON CONFLICT(event_id,evidence_version_id) DO NOTHING''', (event_id, evidence_id, now))

    def _set_excerpt(self, record, text):
        now = now_iso_utc()
        url = record.canonical_url or 'inbox:' + record.id
        title = record.title_candidate or text[:60]
        digest = sha256_text('private\n' + title + '\n' + text)
        evidence_id = 'ev_' + sha256_text(url + '\n' + digest)[:12]
        self.conn.execute('''INSERT INTO evidence_versions (id,canonical_url,source_name,title,content_hash,excerpt,
            body_text,visibility,captured_at) VALUES (?,?,?,?,?,?,?,'private',?) ON CONFLICT(canonical_url,content_hash)
            DO NOTHING''', (evidence_id, url, 'inbox:' + record.platform_hint, title, digest, text, text, now))
        self._detach_inbox(record)
        self.conn.execute('''UPDATE inbox_items SET excerpt=?,status='ready',evidence_version_id=?,updated_at=?
                            WHERE id=?''', (text, evidence_id, now, record.id))
        self._attach_inbox(record.event_id, evidence_id, now)
        return self.get_inbox_item(record.id)

    def append_inbox_excerpt(self, item_id: str, excerpt: str) -> InboxItemRecord | None:
        with self._write():
            record = self.get_inbox_item(item_id)
            if not record or not excerpt.strip():
                return record
            return self._set_excerpt(record, '\n'.join(filter(None, (record.excerpt, excerpt.strip()))))

    def link_inbox_to_event(self, item_id: str, event_id: str | None) -> InboxItemRecord | None:
        with self._write() as conn:
            record = self.get_inbox_item(item_id)
            if not record:
                return None
            self._detach_inbox(record)
            now = now_iso_utc()
            conn.execute('UPDATE inbox_items SET event_id=?,updated_at=? WHERE id=?', (event_id, now, item_id))
            self._attach_inbox(event_id, record.evidence_version_id, now)
            return self.get_inbox_item(item_id)

    def list_inbox_items(self, limit: int = 100) -> list[InboxItemRecord]:
        return [InboxItemRecord(**r) for r in self._rows('SELECT * FROM inbox_items ORDER BY created_at DESC,rowid DESC LIMIT ?', (limit,))]

    def get_inbox_item(self, item_id: str) -> InboxItemRecord | None:
        row = self._one('SELECT * FROM inbox_items WHERE id=?', (item_id,))
        return InboxItemRecord(**row) if row else None

    def start_run(self, *, kind: str, issue_date: str | None = None) -> str:
        run_id = uuid4().hex
        with self._write() as conn:
            conn.execute("INSERT INTO runs (id,kind,issue_date,status,started_at) VALUES (?,?,?,'live',?)",
                         (run_id, kind, issue_date, now_iso_utc()))
        return run_id

    def finish_run(self, run_id: str, *, status: RunStatus, duration_ms: int, usage: dict[str, Any] | None = None,
                   summary: dict[str, Any] | None = None, trace: dict[str, Any] | None = None) -> None:
        with self._write() as conn:
            conn.execute('''UPDATE runs SET status=?,finished_at=?,duration_ms=?,usage_json=?,summary_json=?,trace_json=?
                WHERE id=?''', (status, now_iso_utc(), duration_ms, _json(usage or {}), _json(summary or {}), _json(trace or {}), run_id))

    def get_latest_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._rows('SELECT * FROM runs ORDER BY started_at DESC,rowid DESC LIMIT ?', (limit,))
        for row in rows:
            for key in ('trace', 'summary', 'usage'):
                row[key] = json.loads(row[key + '_json'])
        return rows

    def get_job_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        return self._one('SELECT * FROM jobs WHERE idempotency_key=?', (idempotency_key,))

    def _put_job(self, key, task, status, payload, error, increment):
        now = now_iso_utc()
        self.conn.execute('''INSERT INTO jobs (id,idempotency_key,task_type,status,payload_json,last_error,attempts,
            created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(idempotency_key) DO UPDATE SET
            status=excluded.status,payload_json=coalesce(?,jobs.payload_json),last_error=excluded.last_error,
            attempts=jobs.attempts+excluded.attempts,updated_at=excluded.updated_at''',
            (uuid4().hex, key, task, status, _json(payload or {}), error, int(increment), now, now,
             _json(payload) if payload is not None else None))

    def upsert_job(self, *, idempotency_key: str, task_type: str, status: str, payload: dict[str, Any] | None = None,
                   last_error: str | None = None, increment_attempts: bool = False) -> dict[str, Any]:
        with self._write():
            self._put_job(idempotency_key, task_type, status, payload, last_error, increment_attempts)
            return self.get_job_by_key(idempotency_key)

    def claim_delivery(self, key: str, force: bool) -> str:
        with self._write():
            job = self.get_job_by_key(key)
            if job and job['status'] in ('done', 'uncertain', 'running') and not force:
                return 'skipped_duplicate' if job['status'] == 'done' else 'uncertain'
            self._put_job(key, 'feishu_push', 'running', None, None, True)
            return 'running'

    def get_counts(self) -> dict[str, int]:
        counts = {t: self._one(f'SELECT count(*) AS n FROM {t}')["n"] for t in
                  ('discoveries', 'evidence_versions', 'events', 'inbox_items')}
        return dict(counts, issues=len(self.list_issue_dates(-1)), bookmarks=self._one('SELECT count(*) AS n FROM feedback WHERE bookmarked=1')['n'])
