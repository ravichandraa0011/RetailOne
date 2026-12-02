import React from 'react';
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import { ToastTone, useToastStore } from './useToastStore';

const TONE_STYLE: Record<ToastTone, { container: string; icon: React.ReactNode }> = {
  success: {
    container: 'bg-white border-emerald-200 text-ink-900',
    icon: <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />,
  },
  error: {
    container: 'bg-white border-rose-200 text-ink-900',
    icon: <XCircle className="w-4 h-4 text-rose-600 shrink-0" />,
  },
  warning: {
    container: 'bg-white border-amber-200 text-ink-900',
    icon: <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />,
  },
  info: {
    container: 'bg-white border-sky-200 text-ink-900',
    icon: <Info className="w-4 h-4 text-sky-600 shrink-0" />,
  },
};

export const ToastViewport: React.FC = () => {
  const { toasts, dismiss } = useToastStore();

  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      aria-label="Status notifications"
      className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 w-full max-w-sm pointer-events-none px-4 sm:px-0"
    >
      {toasts.map((toast) => {
        const style = TONE_STYLE[toast.tone];
        return (
          <div
            key={toast.id}
            className={`r1-toast-in pointer-events-auto flex items-start gap-3 p-3.5 rounded-xl border shadow-popover ${style.container}`}
          >
            <div className="mt-0.5">{style.icon}</div>
            <div className="flex-1 min-w-0">
              <div className="text-xs font-semibold text-ink-900">{toast.title}</div>
              {toast.description && (
                <div className="text-xs text-ink-500 mt-0.5 leading-snug">{toast.description}</div>
              )}
            </div>
            <button
              type="button"
              onClick={() => dismiss(toast.id)}
              aria-label="Dismiss notification"
              className="p-1 text-ink-400 hover:text-ink-900 rounded-md hover:bg-stone-100 transition-colors"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
};
