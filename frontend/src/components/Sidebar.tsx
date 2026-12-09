import { useState } from 'react';
import {
  Bookmark,
  CalendarDays,
  Check,
  ChevronDown,
  CircleAlert,
  Layers3,
  RefreshCw,
  SlidersHorizontal,
} from 'lucide-react';
import { isStatic, topicOf } from '../api';
import { buckets, bucketNames, type Bucket, type Issue } from '../types';

interface Props {
  issue?: Issue | null;
  dates: string[];
  date: string;
  bucket: Bucket | '';
  topic: string;
  saved: boolean;
  running: boolean;
  onDate: (d: string) => void;
  onBucket: (b: Bucket | '') => void;
  onTopic: (t: string) => void;
  onSaved: () => void;
  onRun: () => void;
}
export default function Sidebar(p: Props) {
  const [open, setOpen] = useState(false);
  const items = p.issue?.items ?? [];
  const topics = [...new Set(items.map(topicOf))];
  return (
    <aside className="sidebar">
      <button className="mobile-filter" aria-expanded={open} onClick={() => setOpen(!open)}>
        <SlidersHorizontal size={16} />
        刊期与筛选<span>{p.bucket ? bucketNames[p.bucket] : '全部版面'}</span>
        <ChevronDown size={14} />
      </button>
      <div className={'side-inner' + (open ? ' opened' : '')}>
        <section>
          <h2>
            <CalendarDays size={14} />
            刊期归档
          </h2>
          <div className="date-list">
            {p.dates.map((d, i) => (
              <button
                key={d}
                className={'side-row date-row' + (p.date === d ? ' selected' : '')}
                onClick={() => {
                  p.onDate(d);
                  setOpen(false);
                }}
              >
                <span>{d}</span>
                {i === 0 && <small>最新</small>}
              </button>
            ))}
          </div>
          {!isStatic && (
            <button className="run-button" disabled={p.running} onClick={p.onRun}>
              <RefreshCw size={14} className={p.running ? 'spin' : ''} />
              {p.running ? '正在出刊…' : '刷新今日刊'}
            </button>
          )}
        </section>
        <section>
          <h2>
            <Layers3 size={14} />
            版面筛选
          </h2>
          {(['', ...buckets] as const).map((b) => (
            <button
              key={b}
              className={'side-row' + (p.bucket === b ? ' selected' : '')}
              aria-pressed={p.bucket === b}
              onClick={() => {
                p.onBucket(b);
                setOpen(false);
              }}
            >
              {b && <i className={'dot ' + b} />}
              {b ? bucketNames[b] : '全部'}
              <span className="count">{b ? items.filter((c) => c.bucket === b).length : items.length}</span>
            </button>
          ))}
          {p.issue?.backfill_notes?.map((note) => (
            <p className="side-note" key={note}>
              {note}
            </p>
          ))}
        </section>
        <section>
          <h2>兴趣主题</h2>
          <div className="chips">
            {topics.map((t) => (
              <button
                className="chip"
                aria-pressed={p.topic === t}
                key={t}
                onClick={() => {
                  p.onTopic(p.topic === t ? '' : t);
                  setOpen(false);
                }}
              >
                {t}
              </button>
            ))}
          </div>
          {!isStatic && (
            <button className="bookmark-filter" aria-pressed={p.saved} onClick={p.onSaved}>
              <Bookmark size={14} />
              已收藏
            </button>
          )}
        </section>
        <section>
          <h2>信源状态</h2>
          {p.issue?.source_results?.length ? (
            p.issue.source_results.map((s) => (
              <div className="source-row" key={s.source_id}>
                <div>
                  {s.ok ? (
                    <Check size={13} className="accent" aria-label="成功" />
                  ) : (
                    <CircleAlert size={13} className="danger" aria-label="异常" />
                  )}
                  <span>{s.source_name}</span>
                </div>
                <small>
                  留存 {s.kept_count} / 过期 {s.stale_filtered}
                </small>
                {!s.ok && <small className="danger">{s.error || '采集异常'}</small>}
              </div>
            ))
          ) : (
            <p className="side-note">暂无信源统计</p>
          )}
        </section>
      </div>
    </aside>
  );
}
