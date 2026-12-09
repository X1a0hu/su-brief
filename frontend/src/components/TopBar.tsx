import { useEffect, useRef, useState } from 'react';
import { FileCode2, KeyRound, Moon, Plus, Search, Sun, X } from 'lucide-react';
import { isStatic } from '../api';

interface Props {
  inbox: boolean;
  count: number;
  query: string;
  requiresToken: boolean;
  modalOpen: boolean;
  onQuery: (q: string) => void;
  onTab: (inbox: boolean) => void;
  onNew: () => void;
  onToken: () => void;
}
export default function TopBar({
  inbox,
  count,
  query,
  requiresToken,
  modalOpen,
  onQuery,
  onTab,
  onNew,
  onToken,
}: Props) {
  const search = useRef<HTMLInputElement>(null);
  const [mobileSearch, setMobileSearch] = useState(false);
  const [dark, setDark] = useState(document.documentElement.classList.contains('dark'));
  function focusSearch() {
    setMobileSearch(true);
    requestAnimationFrame(() => search.current?.focus());
  }
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (
        modalOpen ||
        e.repeat ||
        e.isComposing ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        (e.target instanceof HTMLElement &&
          (e.target.isContentEditable || e.target.closest('input, textarea, select')))
      )
        return;
      if (e.key === '/') {
        e.preventDefault();
        focusSearch();
      }
      if (e.key === 'n' && !isStatic) {
        e.preventDefault();
        onNew();
      }
    }
    window.addEventListener('keydown', keys);
    return () => window.removeEventListener('keydown', keys);
  }, [modalOpen, onNew]);
  function theme() {
    document.documentElement.classList.toggle('dark', !dark);
    try {
      localStorage.setItem('su_theme', dark ? 'light' : 'dark');
    } catch {
      /* Storage may be disabled for local files. */
    }
    setDark(!dark);
  }
  return (
    <header className="topbar">
      <div className="top-inner">
        <button
          className="seal"
          title="返回今日早报"
          aria-label="溯，返回今日早报"
          onClick={() => onTab(false)}
        >
          溯
        </button>
        <nav className="nav-tabs" aria-label="主导航">
          <button aria-current={!inbox ? 'page' : undefined} onClick={() => onTab(false)}>
            今日早报
          </button>
          {!isStatic && (
            <button aria-current={inbox ? 'page' : undefined} onClick={() => onTab(true)}>
              收件箱{count > 0 && <small>{count}</small>}
            </button>
          )}
        </nav>
        <div className="top-tools">
          <button className="icon-button mobile-search-button" aria-label="打开搜索" onClick={focusSearch}>
            <Search size={18} />
          </button>
          <div className={'search-box' + (mobileSearch ? ' mobile-open' : '')}>
            <Search size={15} />
            <input
              ref={search}
              type="search"
              aria-label="搜索"
              placeholder={inbox ? '搜索收件箱' : '搜索本期早报'}
              value={query}
              onChange={(e) => onQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  setMobileSearch(false);
                  search.current?.blur();
                }
              }}
            />
            <kbd>/</kbd>
            <button
              className="icon-button close-search"
              aria-label="收起搜索"
              onClick={() => setMobileSearch(false)}
            >
              <X size={16} />
            </button>
          </div>
          {!isStatic && (
            <button className="primary compose" title="投喂线索 (N)" aria-label="投喂线索" onClick={onNew}>
              <Plus size={16} />
              <span>投喂线索</span>
            </button>
          )}
          <a
            className="llms"
            href={isStatic ? './llms.txt' : '/llms.txt'}
            title="给 Agent 读的纯文本接口"
            aria-label="llms.txt，给 Agent 读的纯文本接口"
          >
            <FileCode2 size={16} />
            <span>llms.txt</span>
          </a>
          {!isStatic && requiresToken && (
            <button
              className="icon-button"
              title="设置 API Token"
              aria-label="设置 API Token"
              onClick={onToken}
            >
              <KeyRound size={17} />
            </button>
          )}
          <button
            className="icon-button"
            aria-label={dark ? '切换亮色主题' : '切换暗色主题'}
            title={dark ? '切换亮色主题' : '切换暗色主题'}
            onClick={theme}
          >
            {dark ? <Sun size={18} /> : <Moon size={18} />}
          </button>
        </div>
      </div>
    </header>
  );
}
