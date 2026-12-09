import { useEffect, useState } from 'react';
import { getEvent, isStatic, message } from '../api';
import { bucketNames, type EventDetail, type Feedback, type FeedbackAction } from '../types';
import { Dialog, FeedbackButtons, SourceLink, timeText } from './Shared';

const roles = { primary: '主证据', supporting: '佐证', contrast: '对照', revision: '修订', inbox: '收件箱' };
interface Props {
  id: string;
  topic?: string;
  feedback?: Feedback;
  busy: boolean;
  toast: string;
  onAction: (a: FeedbackAction, current?: Feedback | null) => void;
  onClose: () => void;
  onDate: (d: string) => void;
}
export default function EventDrawer(p: Props) {
  const [detail, setDetail] = useState<EventDetail | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    setError('');
    getEvent(p.id, ctl.signal)
      .then((v) => {
        if (!ctl.signal.aborted) setDetail(v);
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setError(message(e));
      });
    return () => ctl.abort();
  }, [p.id, retry]);
  const e = detail?.event;
  const timeline = (detail?.evidences ?? [])
    .filter((v) => !isStatic || (v.visibility !== 'private' && v.role !== 'inbox'))
    .sort((a, b) => a.captured_at.localeCompare(b.captured_at));
  const feedback = p.feedback ?? detail?.feedback;
  return (
    <Dialog title="溯源详情" drawer onClose={p.onClose}>
      <div className="drawer-body">
        {error ? (
          <div className="notice" role="alert">
            {error}
            <button className="inline-action" onClick={() => setRetry(retry + 1)}>
              重试
            </button>
          </div>
        ) : !detail || !e ? (
          <p role="status">正在读取证据…</p>
        ) : (
          <>
            <div className="chips">
              <span className="tag">{e.primary_domain}</span>
              <span className="tag">
                {p.topic || e.public_topic_label || e.topic_label || (!isStatic && e.topic_id) || '未分类'}
              </span>
            </div>
            <h1>{e.title}</h1>
            <dl className="record-dates">
              <dt>首次发现</dt>
              <dd>{timeText(e.first_seen_at)}</dd>
              <dt>最近发现</dt>
              <dd>{timeText(e.last_seen_at)}</dd>
            </dl>
            <section>
              <h3>历史入刊记录</h3>
              <div className="chips">
                {detail.brief_appearances?.length ? (
                  detail.brief_appearances.map((a) => (
                    <button
                      key={a.issue_date + a.slot}
                      className="chip"
                      disabled={isStatic}
                      onClick={() => p.onDate(a.issue_date)}
                    >
                      {a.issue_date} / {bucketNames[a.bucket]} / 第 {a.slot} 则
                    </button>
                  ))
                ) : (
                  <p className="muted">暂无入刊记录</p>
                )}
              </div>
            </section>
            <section>
              <h3>
                证据版本时间线 <small>{timeline.length}</small>
              </h3>
              <ol className="timeline">
                {timeline.map((v) => (
                  <li key={v.id}>
                    <div className="line-meta">
                      <b>{roles[v.role]}</b>
                      <span>{v.source_name}</span>
                      <time>{timeText(v.captured_at)}</time>
                    </div>
                    <h4>{v.title}</h4>
                    {v.visibility === 'private' && (
                      <p className="private-label">用户提供的摘录 · 仅个人可见</p>
                    )}
                    {(v.quote || v.excerpt) && <blockquote>{v.quote || v.excerpt}</blockquote>}
                    {!!v.is_truncated && <p className="side-note">此版本仅留存部分正文</p>}
                    {v.body_text && (
                      <details>
                        <summary>展开留存正文</summary>
                        <p className="preserve">{v.body_text}</p>
                      </details>
                    )}
                    <SourceLink url={v.upstream_url || v.canonical_url} />
                  </li>
                ))}
              </ol>
              {!timeline.length && <p className="muted">暂无可展示的证据版本</p>}
            </section>
            <section>
              <h3>
                渠道发现记录 <small>{detail.discoveries.length}</small>
              </h3>
              {detail.discoveries.map((d) => (
                <div className="record" key={d.id}>
                  <strong>{d.source_id}</strong>
                  <div className="line-meta">
                    <span>{d.published_at ? `发布于 ${timeText(d.published_at)}` : '发布时间未知'}</span>
                    <span>抓取于 {timeText(d.fetched_at)}</span>
                  </div>
                  <SourceLink url={d.raw_url}>{d.title || '原始链接'}</SourceLink>
                </div>
              ))}
              {!detail.discoveries.length && <p className="muted">暂无渠道发现记录</p>}
            </section>
            {!isStatic && !!detail.inbox_items?.length && (
              <section>
                <h3>关联的私人收件箱摘录</h3>
                <p className="private-label">用户提供的摘录 · 仅个人可见</p>
                {detail.inbox_items.map((item) => (
                  <blockquote key={item.id}>{item.excerpt || item.raw_text}</blockquote>
                ))}
              </section>
            )}
          </>
        )}
      </div>
      {!isStatic && detail && (
        <div className="drawer-foot">
          <span role="status">{p.toast || '个人反馈'}</span>
          <FeedbackButtons feedback={feedback} busy={p.busy} onAction={(a) => p.onAction(a, feedback)} />
        </div>
      )}
    </Dialog>
  );
}
