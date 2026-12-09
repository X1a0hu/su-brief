export type Bucket = 'contrast' | 'explore' | 'core';
export const bucketNames: Record<Bucket, string> = {
  contrast: '视角对照',
  explore: '跨界破茧',
  core: '核心定制',
};
export const buckets: Bucket[] = ['contrast', 'explore', 'core'];
export type Vote = 'useful' | 'noise' | 'serendipity';
export type FeedbackAction = Vote | 'bookmark';
export interface Feedback {
  event_id: string;
  vote: Vote | null;
  bookmarked: boolean;
}
export interface Card {
  event_id: string;
  slot: number;
  bucket: Bucket;
  title: string;
  what_happened: string;
  why_it_matters: string;
  primary_domain: string;
  topic_label?: string;
  public_topic_label?: string;
  explore_question_label?: string | null;
  explore_quote?: string | null;
  is_divergent?: boolean;
  contrast_note?: string | null;
  whats_new?: string | null;
  backfill_reason?: string | null;
  discovery_count: number;
  independent_source_count: number;
  primary_url: string;
  published_at: string | null;
}
export interface SourceResult {
  source_id: string;
  source_name: string;
  kept_count: number;
  stale_filtered: number;
  ok: boolean;
  error?: string | null;
}
export interface Issue {
  issue_date: string;
  generated_at: string;
  brand_name: string;
  status?: string;
  items: Card[];
  source_results?: SourceResult[];
  backfill_notes?: string[];
  is_short_issue?: boolean;
}
export interface Bundle {
  issue: Issue | null;
  issue_dates: string[];
  feedback_map: Record<string, Feedback>;
  counts: Record<string, number>;
}
export interface Meta {
  requires_token: boolean;
  issue_dates: string[];
  interests: { id: string; label: string }[];
}
export interface InboxItem {
  id: string;
  raw_text: string;
  excerpt: string | null;
  source_url: string | null;
  canonical_url: string | null;
  title_candidate: string | null;
  platform_hint: string;
  status: 'needs_context' | 'ready';
  event_id: string | null;
  created_at: string;
}
export interface Evidence {
  id: string;
  role: 'primary' | 'supporting' | 'contrast' | 'revision' | 'inbox';
  source_name: string;
  captured_at: string;
  visibility?: string;
  title: string;
  excerpt?: string;
  quote?: string;
  body_text?: string;
  is_truncated?: boolean | number;
  canonical_url: string;
  upstream_url?: string | null;
}
export interface EventDetail {
  event: {
    id: string;
    title: string;
    primary_domain: string;
    topic_id?: string | null;
    public_topic_label?: string;
    topic_label?: string;
    first_seen_at: string;
    last_seen_at: string;
  };
  evidences: Evidence[];
  discoveries: {
    id: number;
    source_id: string;
    published_at: string | null;
    fetched_at: string;
    raw_url: string;
    title: string;
  }[];
  inbox_items?: InboxItem[];
  feedback?: Feedback | null;
  brief_appearances?: { issue_date: string; slot: number; bucket: Bucket }[];
}
