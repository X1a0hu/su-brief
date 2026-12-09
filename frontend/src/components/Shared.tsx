import { useEffect, useRef, type ReactNode } from 'react';
import { ArrowUpRight, Bookmark, Sparkles, ThumbsDown, ThumbsUp, X } from 'lucide-react';
import type { Feedback, FeedbackAction } from '../types';

export function SourceLink({ url, children = '查看原文' }: { url?: string | null; children?: ReactNode }) {
  if (!url || !/^https?:\/\//i.test(url)) return null;
  return (
    <a className="text-action" href={url} target="_blank" rel="noopener noreferrer">
      {children}
      <ArrowUpRight size={14} />
    </a>
  );
}
export function timeText(value?: string | null) {
  if (!value) return '时间未知';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour12: false,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      });
}
const actions = [
  ['useful', '有用', ThumbsUp],
  ['noise', '噪声', ThumbsDown],
  ['serendipity', '惊喜', Sparkles],
  ['bookmark', '收藏', Bookmark],
] as const;
export interface FeedbackProps {
  feedback?: Feedback | null;
  busy: boolean;
  onAction: (action: FeedbackAction) => void;
}
export function FeedbackButtons({ feedback, busy, onAction }: FeedbackProps) {
  return (
    <div className="feedback" aria-label="个人反馈">
      {actions.map(([value, label, Icon]) => (
        <button
          key={value}
          className="icon-button"
          title={label}
          aria-label={label}
          aria-pressed={value === 'bookmark' ? !!feedback?.bookmarked : feedback?.vote === value}
          disabled={busy}
          onClick={() => onAction(value)}
        >
          <Icon size={16} />
        </button>
      ))}
    </div>
  );
}
export function Dialog({
  title,
  drawer,
  onClose,
  children,
}: {
  title: string;
  drawer?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      dialog.close();
      document.body.style.overflow = previous;
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={drawer ? 'drawer' : 'modal'}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target !== e.currentTarget) return;
        const r = e.currentTarget.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) onClose();
      }}
    >
      <div className="dialog-head">
        <h2>{title}</h2>
        <button className="icon-button" aria-label="关闭" onClick={onClose}>
          <X size={19} />
        </button>
      </div>
      {children}
    </dialog>
  );
}
