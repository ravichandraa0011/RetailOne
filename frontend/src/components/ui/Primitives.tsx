import React from 'react';

type BadgeTone = 'emerald' | 'amber' | 'sky' | 'rose' | 'indigo' | 'slate';

const STATUS_TONE_MAP: Record<string, BadgeTone> = {
  ACTIVE: 'emerald',
  PUBLISHED: 'emerald',
  COMPLETED: 'emerald',
  APPROVED: 'emerald',
  RECEIVED: 'emerald',
  DELIVERED: 'emerald',
  CAPTURED: 'emerald',
  SETTLED: 'emerald',
  IN_STOCK: 'emerald',
  RESTOCK_SELLABLE: 'emerald',
  ONLINE: 'emerald',

  PENDING_SETUP: 'amber',
  PENDING: 'amber',
  PENDING_KYC: 'amber',
  NEEDS_CLARIFICATION: 'amber',
  DRAFT: 'amber',
  PARTIALLY_RECEIVED: 'amber',
  PAST_DUE: 'amber',
  RESERVED: 'amber',
  LOW_STOCK: 'amber',
  UNSUBSCRIBED: 'amber',
  QUOTED: 'amber',
  PENDING_INSPECTION: 'amber',

  DISPATCHED: 'sky',
  SUBMITTED: 'sky',
  CONFIRMED: 'sky',
  PACKED: 'sky',
  READY_FOR_PICKUP: 'sky',
  TRIALING: 'sky',
  MAINTENANCE: 'sky',
  OPEN: 'sky',
  INITIATED: 'sky',

  SOLD: 'indigo',
  PAUSED: 'indigo',
  RETURNED: 'indigo',

  SUSPENDED: 'rose',
  CANCELLED: 'rose',
  REJECTED: 'rose',
  FAILED: 'rose',
  DAMAGED: 'rose',
  LOSS: 'rose',
  TERMINATED: 'rose',
  OUT_OF_STOCK: 'rose',

  INACTIVE: 'slate',
  ARCHIVED: 'slate',
  EXPIRED: 'slate',
  VACATED: 'slate',
  CLOSED_SHORT: 'slate',
};

const TONE_CLASSES: Record<BadgeTone, { wrap: string; dot: string }> = {
  emerald: {
    wrap: 'bg-emerald-50 text-emerald-800 border-emerald-200/80',
    dot: 'bg-emerald-500',
  },
  amber: {
    wrap: 'bg-amber-50 text-amber-800 border-amber-200/80',
    dot: 'bg-amber-500',
  },
  sky: {
    wrap: 'bg-sky-50 text-sky-800 border-sky-200/80',
    dot: 'bg-sky-500',
  },
  indigo: {
    wrap: 'bg-indigo-50 text-indigo-800 border-indigo-200/80',
    dot: 'bg-indigo-500',
  },
  rose: {
    wrap: 'bg-rose-50 text-rose-800 border-rose-200/80',
    dot: 'bg-rose-500',
  },
  slate: {
    wrap: 'bg-stone-100 text-stone-700 border-stone-300/80',
    dot: 'bg-stone-400',
  },
};

interface StatusBadgeProps {
  status: string;
  label?: string;
  dot?: boolean;
  className?: string;
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  status,
  label,
  dot = true,
  className = '',
}) => {
  const key = (status || '').toUpperCase();
  const tone = STATUS_TONE_MAP[key] || 'slate';
  const styles = TONE_CLASSES[tone];

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border tracking-tight ${styles.wrap} ${className}`}
    >
      {dot && <span className={`w-1.5 h-1.5 rounded-full ${styles.dot}`} aria-hidden="true" />}
      <span>{label || status}</span>
    </span>
  );
};

interface EmptyStateProps {
  icon: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
  className?: string;
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  description,
  action,
  className = '',
}) => (
  <div
    className={`flex flex-col items-center justify-center text-center py-10 px-6 bg-stone-50/70 border border-dashed border-stone-300 rounded-xl ${className}`}
  >
    <div className="w-11 h-11 rounded-xl bg-white border border-stone-200 shadow-card flex items-center justify-center text-ink-400 mb-3">
      {icon}
    </div>
    <h4 className="text-sm font-semibold text-ink-900">{title}</h4>
    {description && <p className="text-xs text-ink-500 mt-1 max-w-md leading-relaxed">{description}</p>}
    {action && <div className="mt-4">{action}</div>}
  </div>
);

export const SkeletonBlock: React.FC<{ className?: string }> = ({ className = 'h-4 w-full' }) => (
  <div className={`r1-skeleton rounded-lg ${className}`} aria-hidden="true" />
);
