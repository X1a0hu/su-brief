import base64
import hashlib
import hmac
import time
from contextlib import nullcontext
from typing import Any
from urllib.parse import quote

import httpx

from .db import Database
from .models import BriefIssue, DeliveryResult, Settings


def build_feishu_card(issue: BriefIssue, *, public_base_url: str = 'http://127.0.0.1:8000',
                      public_labels: bool = False) -> dict[str, Any]:
    labels = {'core': '核心', 'explore': '跨界', 'contrast': '对照'}
    counts = ' · '.join(f'{label} {sum(c.bucket == b for c in issue.items)}' for b, label in labels.items())
    elements = [{'tag': 'markdown', 'content': counts + (' · 短刊' if issue.is_short_issue else '')}]
    for card in issue.items:
        topic = card.public_topic_label if public_labels else card.topic_label
        heading = ' · '.join(filter(None, (labels[card.bucket], topic)))
        url = quote(card.primary_url, safe=':/?&=#%+;,@')
        elements.append({'tag': 'markdown', 'content': f'**{card.slot}. {heading}｜{card.title}**\n'
                         f'{card.what_happened[:240]}\n[查看原文]({url})'})
    elements.append({'tag': 'action', 'actions': [{'tag': 'button', 'type': 'primary',
        'text': {'tag': 'plain_text', 'content': '查看完整日刊'},
        'url': f'{public_base_url.rstrip("/")}/?date={issue.issue_date}'}]})
    return {'msg_type': 'interactive', 'card': {'header': {'title': {'tag': 'plain_text',
            'content': f'溯 · {issue.issue_date}'}}, 'elements': elements}}


def send_brief(issue: BriefIssue, settings: Settings, db: Database, *, channel: str = 'feishu',
               dry_run: bool = False, force: bool = False, client: httpx.Client | None = None) -> DeliveryResult:
    if channel != 'feishu':
        raise ValueError(f'不支持的投递渠道 {channel}')
    payload = build_feishu_card(issue, public_base_url=settings.public_base_url, public_labels=True)
    result = DeliveryResult(channel=channel, issue_date=issue.issue_date, status='dry_run', payload=payload)
    if dry_run or not settings.feishu_webhook_url:
        return result
    key = f'push:{channel}:{issue.issue_date}'
    claim = db.claim_delivery(key, force)
    if claim != 'running':
        result.status = claim
        if claim == 'uncertain':
            result.error = '上次投递尚未确认，请核对飞书群，确认未收到可加 --force 重发。'
        return result
    if settings.feishu_webhook_secret:
        ts = str(int(time.time()))
        signature = hmac.digest(f'{ts}\n{settings.feishu_webhook_secret}'.encode(), b'', hashlib.sha256)
        payload.update(timestamp=ts, sign=base64.b64encode(signature).decode())
    try:
        with (nullcontext(client) if client is not None else httpx.Client()) as http:
            response = http.post(settings.feishu_webhook_url, json=payload)
        result.http_status = response.status_code
        data = response.json() if response.status_code == 200 else {}
        if isinstance(data, dict) and (data.get('code') == 0 or data.get('StatusCode') == 0):
            result.status = 'done'
        else:
            result.status = 'failed'
            result.error = f'飞书返回 HTTP {response.status_code}，{str(data)[:300]}'
    except httpx.TimeoutException:
        result.status, result.error = 'uncertain', '投递超时，请核对飞书群，确认未收到可加 --force 重发。'
    except (httpx.HTTPError, ValueError) as exc:
        result.status, result.error = 'failed', f'飞书请求失败（{type(exc).__name__}）'
    db.upsert_job(idempotency_key=key, task_type='feishu_push', status=result.status, last_error=result.error)
    return result
