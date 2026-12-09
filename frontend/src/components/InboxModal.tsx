import { useRef, useState, type FormEvent } from 'react';
import { LockKeyhole } from 'lucide-react';
import { message, writeLive } from '../api';
import { Dialog } from './Shared';

export function PrivacyNote() {
  return (
    <p className="privacy">
      <LockKeyhole size={16} />
      <span>
        X / 小红书 / 即刻 / L 站链接绝不自动发起网络请求，也不展开短链；离线即可保存，默认仅个人可见。
      </span>
    </p>
  );
}
export default function InboxModal({
  requiresToken,
  onClose,
  onSaved,
}: {
  requiresToken: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const key = useRef('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const data = new FormData(e.currentTarget);
    const text = (name: string) => String(data.get(name) ?? '').trim();
    if (!text('raw_text')) {
      setError('请填写原始分享文本或链接。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      key.current ||= crypto.randomUUID();
      await writeLive(
        'inbox',
        {
          raw_text: text('raw_text'),
          excerpt: text('excerpt') || undefined,
          event_id: text('event_id') || undefined,
        },
        requiresToken,
        key.current,
      );
      onSaved();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      title="投喂线索"
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form
        className="form"
        onSubmit={submit}
        onChange={() => {
          key.current = '';
        }}
      >
        <PrivacyNote />
        <fieldset disabled={busy}>
          <label>
            原始文本或链接
            <textarea
              autoFocus
              required
              maxLength={20000}
              rows={5}
              name="raw_text"
              placeholder="粘贴分享文本、链接或口令"
            />
          </label>
          <label>
            摘录或看点 <small>选填</small>
            <textarea maxLength={10000} rows={3} name="excerpt" placeholder="哪一句值得留住？" />
          </label>
          <label>
            关联事件 ID <small>选填</small>
            <input name="event_id" placeholder="evt_…" />
          </label>
        </fieldset>
        {error && (
          <p className="danger" role="alert">
            {error}
          </p>
        )}
        <div className="form-actions">
          <button type="button" className="secondary" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button className="primary" disabled={busy}>
            {busy ? '正在保存…' : '保存到收件箱'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
