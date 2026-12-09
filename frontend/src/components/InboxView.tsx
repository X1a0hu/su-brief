import { useState, type FormEvent } from 'react';
import { Inbox, Link2, Plus, Unlink2 } from 'lucide-react';
import { message, writeLive } from '../api';
import type { InboxItem } from '../types';
import { PrivacyNote } from './InboxModal';
import { SourceLink, timeText } from './Shared';

const platforms: Record<string, string> = {
  x: 'X',
  xiaohongshu: '小红书',
  jike: '即刻',
  linuxdo: 'Linux.do',
  github: 'GitHub',
  bilibili: 'B站',
  web: 'Web',
};
const statuses = { all: '全部', needs_context: '待补看点', ready: '已就绪' };
interface Actions {
  requiresToken: boolean;
  onUpdate: (item: InboxItem) => void;
  onOpen: (id: string) => void;
}
function InboxCard({ item, requiresToken, onUpdate, onOpen }: Actions & { item: InboxItem }) {
  const [edit, setEdit] = useState<'excerpt' | 'link' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function save(path: 'excerpt' | 'link', value: string | null) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const record = await writeLive<InboxItem>(
        `inbox/${encodeURIComponent(item.id)}/${path}`,
        path === 'link' ? { event_id: value } : { excerpt: value },
        requiresToken,
      );
      onUpdate(record);
      setEdit(null);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const value = String(new FormData(e.currentTarget).get('value') || '').trim();
    if (edit && value) void save(edit, value);
    else setError('请先填写内容。');
  }
  return (
    <article className="brief-card inbox-card">
      <div className="card-meta">
        <span className="tag">{platforms[item.platform_hint] || 'Web'}</span>
        <span className={'bucket ' + (item.status === 'ready' ? 'contrast' : 'explore')}>
          {statuses[item.status]}
        </span>
        <time>{timeText(item.created_at)}</time>
      </div>
      <h2>{item.title_candidate || item.raw_text.slice(0, 80)}</h2>
      <SourceLink url={item.source_url || item.canonical_url} />
      <details>
        <summary>原始分享文本</summary>
        <p className="preserve">{item.raw_text}</p>
      </details>
      {item.excerpt && <blockquote>{item.excerpt}</blockquote>}
      <div className="inbox-actions">
        <button
          className="text-action"
          disabled={busy}
          onClick={() => setEdit(edit === 'excerpt' ? null : 'excerpt')}
        >
          <Plus size={14} />
          {item.excerpt ? '追加摘录' : '补写看点'}
        </button>
        {item.event_id ? (
          <>
            <button className="text-action accent" onClick={() => onOpen(item.event_id!)}>
              <Link2 size={14} />
              {item.event_id}
            </button>
            <button className="text-action" disabled={busy} onClick={() => void save('link', null)}>
              <Unlink2 size={14} />
              解除关联
            </button>
          </>
        ) : (
          <button
            className="text-action"
            disabled={busy}
            onClick={() => setEdit(edit === 'link' ? null : 'link')}
          >
            <Link2 size={14} />
            关联事件
          </button>
        )}
      </div>
      {edit && (
        <form key={edit} className="inline-form" onSubmit={submit}>
          <label>
            {edit === 'link' ? '关联事件 ID' : '新增摘录'}
            {edit === 'link' ? (
              <input autoFocus required name="value" placeholder="evt_…" />
            ) : (
              <textarea autoFocus required maxLength={10000} rows={3} name="value" />
            )}
          </label>
          <div className="form-actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => setEdit(null)}>
              取消
            </button>
            <button className="primary" disabled={busy}>
              {busy ? '正在保存…' : '保存'}
            </button>
          </div>
        </form>
      )}
      {error && (
        <p className="danger" role="alert">
          {error}
        </p>
      )}
    </article>
  );
}
interface Props extends Actions {
  items: InboxItem[];
  query: string;
  loading: boolean;
  error: string;
  onRetry: () => void;
  onNew: () => void;
  onClearQuery: () => void;
}
export default function InboxView({
  items,
  query,
  loading,
  error,
  onRetry,
  onNew,
  onClearQuery,
  ...actions
}: Props) {
  const [status, setStatus] = useState<keyof typeof statuses>('all');
  const q = query.trim().toLocaleLowerCase();
  const visible = items.filter(
    (i) =>
      (status === 'all' || i.status === status) &&
      [i.raw_text, i.excerpt, i.title_candidate, i.event_id, platforms[i.platform_hint]]
        .join(' ')
        .toLocaleLowerCase()
        .includes(q),
  );
  return (
    <main className="inbox-page">
      <div className="mast">
        <div className="kicker">
          <Inbox size={14} />
          私人线索
        </div>
        <h1>收件箱</h1>
      </div>
      <PrivacyNote />
      <div className="filter-tabs">
        {(Object.keys(statuses) as (keyof typeof statuses)[]).map((k) => (
          <button key={k} aria-pressed={status === k} onClick={() => setStatus(k)}>
            {statuses[k]}{' '}
            <small>{k === 'all' ? items.length : items.filter((i) => i.status === k).length}</small>
          </button>
        ))}
      </div>
      {error ? (
        <div className="empty">
          <p>{error}</p>
          <button className="secondary" onClick={onRetry}>
            重新加载
          </button>
        </div>
      ) : loading ? (
        <p role="status">正在读取线索…</p>
      ) : visible.length ? (
        visible.map((item) => <InboxCard key={item.id} item={item} {...actions} />)
      ) : (
        <div className="empty">
          <h2>{items.length ? '没有匹配的线索' : '收件箱还没有线索'}</h2>
          <button
            className="secondary"
            onClick={
              items.length
                ? () => {
                    setStatus('all');
                    onClearQuery();
                  }
                : onNew
            }
          >
            {items.length ? '重置筛选' : '投喂第一条线索'}
          </button>
        </div>
      )}
    </main>
  );
}
