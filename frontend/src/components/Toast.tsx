import { useEffect } from 'react';
import { Info } from 'lucide-react';
export default function Toast({ text, onDismiss }: { text: string; onDismiss: () => void }) {
  useEffect(() => {
    const timer = window.setTimeout(onDismiss, 5000);
    return () => clearTimeout(timer);
  }, [text, onDismiss]);
  return (
    <div className="toast" role="status">
      <Info size={16} />
      {text}
    </div>
  );
}
