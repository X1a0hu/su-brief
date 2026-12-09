import { useState } from 'react';
import { readSetting } from '../api';
import { Dialog } from './Shared';
export default function TokenModal({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [token, setToken] = useState(() => readSetting('su_api_token') ?? '');
  const [error, setError] = useState('');
  return (
    <Dialog title="设置 API Token" onClose={onClose}>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          try {
            localStorage.setItem('su_api_token', token.trim());
            onSaved();
          } catch {
            setError('浏览器禁止本地存储，无法保存 Token。');
          }
        }}
      >
        <label>
          API Token
          <input
            autoFocus
            type="password"
            autoComplete="off"
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </label>
        <p className="side-note">Token 仅保存在当前浏览器，用于投喂、反馈和出刊。</p>
        {error && <p role="alert">{error}</p>}
        <div className="form-actions">
          <button type="button" className="secondary" onClick={onClose}>
            取消
          </button>
          <button className="primary">保存设置</button>
        </div>
      </form>
    </Dialog>
  );
}
