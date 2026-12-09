import { useState } from 'react';
import { ChevronRight, Globe } from 'lucide-react';
import { isStatic, topicOf } from '../api';
import { bucketNames, type Card } from '../types';
import { FeedbackButtons, SourceLink, type FeedbackProps } from './Shared';

function normalize(text: string) {
  return text.replace(/\s+/g, ' ').trim().toLocaleLowerCase();
}

function sourceLabel(card: Card) {
  try {
    return new URL(card.primary_url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

export default function BriefCardItem({
  card: c,
  onOpen,
  ...feedback
}: FeedbackProps & { card: Card; onOpen: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const rawSummary = (c.what_happened || '').trim();
  const isDuplicateOrUrl =
    !rawSummary ||
    normalize(rawSummary) === normalize(c.title) ||
    /^https?:\/\/\S+$/i.test(rawSummary);
  const long = rawSummary.length > 155;
  const origin = sourceLabel(c);
  const topic = topicOf(c);
  const showExploreQuote =
    c.explore_quote && normalize(c.explore_quote) !== normalize(c.title);

  return (
    <article className="brief-card">
      <div className="card-meta">
        <span className="ordinal">{String(c.slot).padStart(2, '0')}</span>
        {origin && (
          <span className="source-origin">
            <Globe size={13} />
            {origin}
          </span>
        )}
        <span className={'bucket ' + c.bucket}>{bucketNames[c.bucket]}</span>
        {topic && topic !== '未分类' && <span className="topic">{topic}</span>}
        <time dateTime={c.published_at || undefined} title={c.published_at || undefined}>
          {c.published_at?.slice(0, 10) || '时间未知'}
        </time>
      </div>

      <h2>
        <button onClick={onOpen}>{c.title}</button>
      </h2>

      {!isDuplicateOrUrl && (
        <p className="summary" aria-label="发生了什么">
          {long && !expanded ? rawSummary.slice(0, 155).trimEnd() + '…' : rawSummary}
          {long && (
            <button className="inline-action" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
              {expanded ? '收起' : '展开'}
            </button>
          )}
        </p>
      )}

      {c.why_it_matters && (
        <div className="why">
          <strong>看点</strong>
          <p>{c.why_it_matters}</p>
        </div>
      )}

      {c.bucket === 'explore' && (c.explore_question_label || showExploreQuote) && (
        <div className="context-note is-explore">
          <strong>跨界问题</strong>
          <span>{c.explore_question_label}</span>
          {showExploreQuote && <blockquote>{c.explore_quote}</blockquote>}
        </div>
      )}

      {c.bucket === 'contrast' && (c.contrast_note || c.is_divergent) && (
        <div className="context-note is-contrast">
          {c.is_divergent && <span className="divergence">存在分歧</span>}
          {c.contrast_note}
        </div>
      )}

      {c.whats_new && (
        <div className="context-note">
          <strong>本次更新</strong>
          {c.whats_new}
        </div>
      )}

      {c.backfill_reason && <p className="card-backfill">{c.backfill_reason}</p>}

      <footer className="card-foot">
        <span className="evidence-count">
          {c.discovery_count} 渠道 / {c.independent_source_count} 独立出处
        </span>
        <div className="card-actions">
          <SourceLink url={c.primary_url}>原文</SourceLink>
          <button className="text-action accent" onClick={onOpen}>
            溯源
            <ChevronRight size={15} />
          </button>
          {!isStatic && <FeedbackButtons {...feedback} />}
        </div>
      </footer>
    </article>
  );
}
