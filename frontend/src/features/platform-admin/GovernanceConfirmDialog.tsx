import React, { useEffect, useId, useRef, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';

interface GovernanceConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  confirmTone?: 'danger' | 'primary';
  busy?: boolean;
  initialReason?: string;
  children?: React.ReactNode;
  onCancel: () => void;
  onConfirm: (reason: string) => void | Promise<void>;
}

export const GovernanceConfirmDialog: React.FC<GovernanceConfirmDialogProps> = ({
  open,
  title,
  description,
  confirmLabel,
  confirmTone = 'primary',
  busy = false,
  initialReason = '',
  children,
  onCancel,
  onConfirm,
}) => {
  const titleId = useId();
  const reasonId = useId();
  const [reason, setReason] = useState(initialReason);
  const [validationError, setValidationError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (open) {
      setReason(initialReason);
      setValidationError(null);
      setTimeout(() => textareaRef.current?.focus(), 0);
    }
  }, [open, initialReason]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        onCancel();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, busy, onCancel]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const trimmed = reason.trim();
    if (!trimmed) {
      setValidationError('A non-blank governance reason is required for the audit trail.');
      textareaRef.current?.focus();
      return;
    }
    setValidationError(null);
    await onConfirm(trimmed);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-rail/60 backdrop-blur-[2px] p-4 r1-fade-in"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
    >
      <div className="r1-modal-in bg-white border border-stone-200 rounded-2xl shadow-popover max-w-lg w-full p-5 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <AlertTriangle
              className={`w-5 h-5 mt-0.5 shrink-0 ${
                confirmTone === 'danger' ? 'text-red-600' : 'text-brand-600'
              }`}
            />
            <div>
              <h3 id={titleId} className="text-base font-bold text-gray-900">
                {title}
              </h3>
              <p className="text-xs text-gray-600 mt-1">{description}</p>
            </div>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={onCancel}
            aria-label="Close dialog"
            className="p-1 text-gray-400 hover:text-gray-700 rounded disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          {children}

          <div>
            <label htmlFor={reasonId} className="block text-xs font-semibold text-gray-700 mb-1">
              Audit Reason <span className="text-red-600">*</span>
            </label>
            <textarea
              id={reasonId}
              ref={textareaRef}
              rows={3}
              required
              disabled={busy}
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
                if (validationError) setValidationError(null);
              }}
              placeholder="Provide a clear compliance or operational reason (recorded immutably)..."
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-brand-500 focus:border-brand-500"
            />
            {validationError && <p className="text-xs text-red-600 mt-1">{validationError}</p>}
          </div>

          <div className="flex justify-end gap-2 pt-2 border-t border-gray-100">
            <button
              type="button"
              disabled={busy}
              onClick={onCancel}
              className="px-3 py-1.5 border border-gray-300 text-gray-700 text-xs font-medium rounded-lg hover:bg-gray-50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className={`px-4 py-1.5 text-white text-xs font-semibold rounded-lg disabled:opacity-50 ${
                confirmTone === 'danger'
                  ? 'bg-red-600 hover:bg-red-700'
                  : 'bg-brand-600 hover:bg-brand-700'
              }`}
            >
              {busy ? 'Submitting...' : confirmLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
