import { useCallback, useEffect, useState } from 'react';
import { BookOpen, RotateCcw } from 'lucide-react';

const weekdays = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];

function formatIssueHeading(iso?: string) {
  if (!iso) return '今日早报';
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) return iso;
  const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.getMonth() + 1}月${d.getDate()}日 ${weekdays[d.getDay()]}`;
}
import { getBundle, getMeta, isStatic, message, readLive, topicOf, writeLive } from './api';
import {
  buckets,
  bucketNames,
  type Bucket,
  type Bundle,
  type Feedback,
  type FeedbackAction,
  type InboxItem,
  type Meta,
} from './types';
import TopBar from './components/TopBar';
import Sidebar from './components/Sidebar';
import BriefCardItem from './components/BriefCardItem';
import EventDrawer from './components/EventDrawer';
import InboxView from './components/InboxView';
import InboxModal from './components/InboxModal';
import TokenModal from './components/TokenModal';
import Toast from './components/Toast';

type Route = { date: string; inbox: boolean; event: string };
function locationRoute(): Route {
  const q = new URLSearchParams(
    location.protocol === 'file:' && location.hash.startsWith('#?')
      ? location.hash.slice(2)
      : location.search,
  );
  const pathId = location.pathname.match(/^\/events\/([^/]+)\/?$/)?.[1];
  let id = pathId || '';
  try {
    id = decodeURIComponent(id);
  } catch {
    /* Show the missing-event state for malformed links. */
  }
  return {
    date: q.get('date') || 'latest',
    inbox: !isStatic && (q.get('tab') === 'inbox' || /^\/inbox\/?$/.test(location.pathname)),
    event: q.get('event') || id,
  };
}
function navigate(next: Route) {
  const url = new URL(location.href);
  if (!isStatic) url.pathname = '/';
  for (const [k, v] of Object.entries({
    date: next.date === 'latest' ? '' : next.date,
    tab: next.inbox ? 'inbox' : '',
    event: next.event,
  })) {
    if (v) url.searchParams.set(k, v);
    else url.searchParams.delete(k);
  }
  if (url.protocol === 'file:') {
    // File origins can reject query changes via pushState. A fragment keeps the document loaded.
    const query = url.searchParams.toString();
    url.search = location.search;
    url.hash = '?' + query;
  }
  if (url.href !== location.href) history.pushState(null, '', url.href);
}
export default function App() {
  const [route, setRoute] = useState(locationRoute);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [issueError, setIssueError] = useState('');
  const [revision, setRevision] = useState(0);
  const [inboxRevision, setInboxRevision] = useState(0);
  const [inboxItems, setInboxItems] = useState<InboxItem[]>([]);
  const [inboxLoading, setInboxLoading] = useState(true);
  const [inboxError, setInboxError] = useState('');
  const [bucket, setBucket] = useState<Bucket | ''>('');
  const [topic, setTopic] = useState('');
  const [saved, setSaved] = useState(false);
  const [query, setQuery] = useState('');
  const [modal, setModal] = useState<'inbox' | 'token' | null>(null);
  const [toast, setToast] = useState('');
  const [running, setRunning] = useState(false);
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set());
  const [feedback, setFeedback] = useState<Record<string, Feedback>>({});
  const dismissToast = useCallback(() => setToast(''), []);
  const reset = useCallback(() => {
    setBucket('');
    setTopic('');
    setSaved(false);
    setQuery('');
  }, []);
  const openNew = useCallback(() => setModal('inbox'), []);
  useEffect(() => {
    function pop() {
      setRoute(locationRoute());
      setModal(null);
      reset();
    }
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, [reset]);
  useEffect(() => {
    if (isStatic) return;
    const ctl = new AbortController();
    getMeta(ctl.signal)
      .then(setMeta)
      .catch((e) => {
        if (!ctl.signal.aborted) setToast(message(e));
      });
    return () => ctl.abort();
  }, [revision]);
  useEffect(() => {
    const ctl = new AbortController();
    setIssueError('');
    setBundle(null);
    getBundle(route.date, ctl.signal)
      .then((b) => {
        if (!ctl.signal.aborted) {
          setBundle(b);
          setFeedback(b.feedback_map);
        }
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setIssueError(message(e));
      });
    return () => ctl.abort();
  }, [route.date, revision]);
  useEffect(() => {
    if (isStatic) return;
    const ctl = new AbortController();
    setInboxLoading(true);
    setInboxError('');
    readLive<{ items: InboxItem[] }>('inbox', ctl.signal)
      .then((r) => {
        if (!ctl.signal.aborted) setInboxItems(r.items);
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setInboxError(message(e));
      })
      .finally(() => {
        if (!ctl.signal.aborted) setInboxLoading(false);
      });
    return () => ctl.abort();
  }, [inboxRevision]);
  const issue = bundle?.issue;
  const items = issue?.items ?? [];
  const dates = bundle?.issue_dates ?? meta?.issue_dates ?? [];
  const tokenRequired = meta?.requires_token ?? true;
  function go(patch: Partial<Route>) {
    const next = { ...route, ...patch };
    if (next.date !== route.date || next.inbox !== route.inbox) reset();
    navigate(next);
    setRoute(next);
  }
  const openEvent = (id: string) => go({ event: id });
  const selectDate = (date: string) => {
    go({ date, event: '', inbox: false });
    window.scrollTo(0, 0);
  };
  async function run() {
    if (running) return;
    setRunning(true);
    try {
      const r = await writeLive<{ issue_date: string; status: string; cards: number }>(
        'runs/daily',
        { use_llm: false, force: true },
        tokenRequired,
      );
      selectDate(r.issue_date);
      setRevision((v) => v + 1);
      setToast(`已刷新 ${r.issue_date} 刊，共 ${r.cards} 则。`);
    } catch (e) {
      setToast(message(e));
    } finally {
      setRunning(false);
    }
  }
  async function reactTo(
    id: string,
    action: FeedbackAction,
    current = feedback[id] as Feedback | null | undefined,
  ) {
    if (busyIds.has(id)) return;
    setBusyIds((prev) => new Set(prev).add(id));
    const change =
      action === 'bookmark'
        ? { toggle_bookmark: true }
        : current?.vote === action
          ? { clear_vote: true }
          : { vote: action };
    try {
      const result = await writeLive<Feedback>('feedback', { event_id: id, ...change }, tokenRequired);
      setFeedback((prev) => ({ ...prev, [id]: result }));
      setToast('个人反馈已保存');
    } catch (e) {
      setToast(message(e));
    } finally {
      setBusyIds((prev) => {
        const copy = new Set(prev);
        copy.delete(id);
        return copy;
      });
    }
  }
  const q = query.trim().toLocaleLowerCase();
  const visible = items.filter(
    (c) =>
      (!bucket || c.bucket === bucket) &&
      (!topic || topicOf(c) === topic) &&
      (!saved || feedback[c.event_id]?.bookmarked) &&
      [
        c.title,
        c.what_happened,
        c.why_it_matters,
        topicOf(c),
        c.explore_question_label,
        c.contrast_note,
        c.whats_new,
      ]
        .join(' ')
        .toLocaleLowerCase()
        .includes(q),
  );
  const selected = items.find((c) => c.event_id === route.event);
  const selectedTopic = selected ? topicOf(selected) : undefined;
  const filtered = !!(bucket || topic || saved || query);
  return (
    <>
      <TopBar
        inbox={route.inbox}
        count={inboxItems.filter((i) => i.status === 'needs_context').length}
        query={query}
        requiresToken={meta?.requires_token === true}
        modalOpen={!!modal || !!route.event}
        onQuery={setQuery}
        onTab={(inbox) => {
          go({ inbox, event: '', date: inbox ? route.date : 'latest' });
          window.scrollTo(0, 0);
        }}
        onNew={openNew}
        onToken={() => setModal('token')}
      />
      {isStatic && (
        <div className="sample-note">
          <BookOpen size={14} />
          公开样刊 — 已自动隐藏私人收件箱摘录与个人反馈
        </div>
      )}
      {route.inbox ? (
        <InboxView
          items={inboxItems}
          query={query}
          loading={inboxLoading}
          error={inboxError}
          onRetry={() => setInboxRevision((v) => v + 1)}
          onNew={openNew}
          onClearQuery={() => setQuery('')}
          requiresToken={tokenRequired}
          onOpen={openEvent}
          onUpdate={(v) => {
            setInboxItems((prev) => prev.map((i) => (i.id === v.id ? v : i)));
            setToast('线索已更新');
          }}
        />
      ) : (
        <div className="page-grid">
          <Sidebar
            issue={issue}
            dates={dates}
            date={issue?.issue_date ?? route.date}
            bucket={bucket}
            topic={topic}
            saved={saved}
            running={running}
            onDate={selectDate}
            onBucket={setBucket}
            onTopic={setTopic}
            onSaved={() => setSaved(!saved)}
            onRun={run}
          />
          <main className="feed-main">
            <div className="mast">
              <div className="kicker">你的每日简报</div>
              <div className="mast-title">
                <h1>{formatIssueHeading(issue?.issue_date)}</h1>
                {issue?.issue_date && <span className="mast-date-sub">{issue.issue_date}</span>}
                {issue?.status && (
                  <span className="status">
                    <i />
                    {issue.status}
                  </span>
                )}
                {issue?.is_short_issue && <span className="tag">短刊</span>}
              </div>
              {issue && (
                <div className="issue-stats">
                  <strong>
                    共 <b>{items.length}</b> 则
                  </strong>
                  {buckets.map((b) => (
                    <span key={b}>
                      <i className={'dot ' + b} />
                      {bucketNames[b]} <b>{items.filter((c) => c.bucket === b).length}</b>
                    </span>
                  ))}
                  {filtered && (
                    <button className="text-action accent" onClick={reset}>
                      <RotateCcw size={13} />
                      清空筛选
                    </button>
                  )}
                </div>
              )}
            </div>
            {issueError ? (
              <div className="empty" role="alert">
                <h2>刊期读取失败</h2>
                <p>{issueError}</p>
                <button className="secondary" onClick={() => setRevision((v) => v + 1)}>
                  重新加载
                </button>
              </div>
            ) : !bundle ? (
              <div className="empty" role="status">
                正在读取刊期…
              </div>
            ) : !issue ? (
              <div className="empty">
                <h2>尚未生成早报</h2>
                {!isStatic && (
                  <>
                    <p>
                      在项目目录运行 <code>uv run su run --no-llm</code>，或直接生成今日刊。
                    </p>
                    <button className="primary" disabled={running} onClick={run}>
                      {running ? '正在出刊…' : '立即出刊'}
                    </button>
                  </>
                )}
              </div>
            ) : visible.length ? (
              <div className="cards-stack">
                {visible.map((c) => (
                  <BriefCardItem
                    key={c.event_id}
                    card={c}
                    onOpen={() => openEvent(c.event_id)}
                    feedback={feedback[c.event_id]}
                    busy={busyIds.has(c.event_id)}
                    onAction={(a) => void reactTo(c.event_id, a)}
                  />
                ))}
              </div>
            ) : (
              <div className="empty">
                <h2>{filtered ? '没有符合筛选条件的条目' : '本期暂无条目'}</h2>
                {filtered && (
                  <button className="secondary" onClick={reset}>
                    重置筛选
                  </button>
                )}
              </div>
            )}
            {isStatic && (
              <footer className="export-links">
                <a href="./feed.json">feed.json</a>
                <a href="./llms.txt">llms.txt</a>
              </footer>
            )}
          </main>
        </div>
      )}
      {route.event && (
        <EventDrawer
          key={route.event}
          id={route.event}
          topic={selectedTopic}
          feedback={feedback[route.event]}
          busy={busyIds.has(route.event)}
          toast={toast}
          onAction={(a, current) => void reactTo(route.event, a, current)}
          onClose={() => go({ event: '' })}
          onDate={selectDate}
        />
      )}
      {!isStatic && modal === 'inbox' && (
        <InboxModal
          requiresToken={tokenRequired}
          onClose={() => setModal(null)}
          onSaved={() => {
            setModal(null);
            setInboxRevision((v) => v + 1);
            setToast('线索已存入私人收件箱');
          }}
        />
      )}
      {!isStatic && modal === 'token' && (
        <TokenModal
          onClose={() => setModal(null)}
          onSaved={() => {
            setModal(null);
            setToast('Token 设置已保存');
          }}
        />
      )}
      {toast && <Toast text={toast} onDismiss={dismissToast} />}
    </>
  );
}
