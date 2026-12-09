import { useState } from 'react';
import { ArrowRight, GitBranch, Network } from 'lucide-react';
import { isStatic, topicOf } from '../api';
import { bucketNames, type Card } from '../types';
import { FeedbackButtons, SourceLink, type FeedbackProps } from './Shared';

export default function BriefCardItem({
  card: c,
  onOpen,
  ...feedback
}: FeedbackProps & { card: Card; onOpen: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const long = c.what_happened.length > 220;
  return (
    <article className="brief-card">
      <div className="card-meta">
        <span className="ordinal">{String(c.slot).padStart(2, '0')}</span>
        <span className={'bucket ' + c.bucket}>{bucketNames[c.bucket]}</span>
        <span className="topic">{topicOf(c)}</span>
        <time dateTime={c.published_at || undefined} title={c.published_at || undefined}>
          {c.published_at?.slice(0, 10) || '发布时间未知'}
        </time>
      </div>
      <h2>
        <button onClick={onOpen}>{c.title}</button>
      </h2>
      <p className="summary" aria-label="发生了什么">
        {long && !expanded ? c.what_happened.slice(0, 220) + '…' : c.what_happened}
        {long && (
          <button className="inline-action" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? '收起' : '展开全文'}
          </button>
        )}
      </p>
      {c.why_it_matters && (
        <div className="why">
          <strong>为什么值得看</strong>
          <p>{c.why_it_matters}</p>
        </div>
      )}
      {c.bucket === 'explore' && (c.explore_question_label || c.explore_quote) && (
        <div className="context-note">
          <strong>可迁移问题</strong> {c.explore_question_label}
          {c.explore_quote && <blockquote>{c.explore_quote}</blockquote>}
        </div>
      )}
      {c.bucket === 'contrast' && (c.contrast_note || c.is_divergent) && (
        <div className="context-note">
          {c.is_divergent && <span className="divergence">存在分歧</span>}
          {c.contrast_note}
        </div>
      )}
      {c.whats_new && (
        <div className="context-note">
          <strong>本次更新</strong> {c.whats_new}
        </div>
      )}
      {c.backfill_reason && <p className="side-note">{c.backfill_reason}</p>}
      <footer className="card-foot">
        <span className="evidence-count">
          <Network size={14} />
          {c.discovery_count} 个渠道
        </span>
        <span className="evidence-count">
          <GitBranch size={14} />
          {c.independent_source_count} 个独立出处
        </span>
        <SourceLink url={c.primary_url} />
        <button className="text-action accent" onClick={onOpen}>
          溯源详情
          <ArrowRight size={14} />
        </button>
        {!isStatic && <FeedbackButtons {...feedback} />}
      </footer>
    </article>
  );
}
