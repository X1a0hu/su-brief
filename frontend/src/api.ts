import type { Bundle, Card, EventDetail, Issue, Meta } from './types';

declare global {
  interface Window {
    __SU_STATIC__?: boolean;
  }
}
export const isStatic = window.__SU_STATIC__ === true;
export const topicOf = (card: Card) => (isStatic ? card.public_topic_label : card.topic_label) || '未分类';
export function message(error: unknown) {
  return error instanceof Error ? error.message : '请求失败，请重试。';
}
export function readSetting(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    if (response.status === 401) throw new Error('Token 无效或尚未设置，请点击顶栏钥匙设置 Token 后重试。');
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string' ? body.detail : `请求失败（HTTP ${response.status}）`);
  }
  return response.json() as Promise<T>;
}
function inline<T>(id: string): T | undefined {
  const script = document.getElementById(id);
  return script ? (JSON.parse(script.textContent ?? '') as T) : undefined;
}
export function readLive<T>(path: string, signal?: AbortSignal) {
  if (isStatic) throw new Error('公开样刊仅供阅读。');
  return json<T>(`/api/${path}`, { signal });
}
export async function writeLive<T>(path: string, body: unknown, requiresToken: boolean, key?: string) {
  if (isStatic) throw new Error('公开样刊仅供阅读。');
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const token = requiresToken && readSetting('su_api_token');
  if (token) headers['X-API-Token'] = token;
  if (key) headers['Idempotency-Key'] = key;
  return json<T>(`/api/${path}`, { method: 'POST', headers, body: JSON.stringify(body) });
}
export const getMeta = (signal: AbortSignal) => readLive<Meta>('meta', signal);
export async function getBundle(date: string, signal: AbortSignal): Promise<Bundle> {
  if (!isStatic) return readLive<Bundle>(`issues/${encodeURIComponent(date)}/bundle`, signal);
  const issue = inline<Issue>('su-static-feed') ?? (await json<Issue>('./feed.json', { signal }));
  return { issue, issue_dates: [issue.issue_date], counts: {}, feedback_map: {} };
}
export async function getEvent(id: string, signal: AbortSignal) {
  if (!isStatic) return readLive<EventDetail>(`events/${encodeURIComponent(id)}`, signal);
  const events = inline<Record<string, EventDetail>>('su-static-events');
  if (!events) return json<EventDetail>(`./events/${encodeURIComponent(id)}.json`, { signal });
  if (!Object.hasOwn(events, id)) throw new Error('此事件未收录在本期公开样刊中。');
  return events[id];
}
