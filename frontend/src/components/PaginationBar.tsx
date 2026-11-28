import React from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

interface PaginationBarProps {
  page: number;
  count: number;
  pageSize?: number;
  onPageChange: (nextPage: number) => void;
  disabled?: boolean;
  label?: string;
}

export const PaginationBar: React.FC<PaginationBarProps> = ({
  page,
  count,
  pageSize = 50,
  onPageChange,
  disabled = false,
  label = 'items',
}) => {
  const totalPages = Math.max(1, Math.ceil(count / pageSize));
  if (count <= pageSize && page <= 1) {
    return null;
  }

  return (
    <div
      className="flex items-center justify-between gap-3 px-3 py-2 bg-gray-50 border border-gray-200 rounded-lg text-xs text-gray-600"
      aria-label={`Pagination for ${label}`}
    >
      <span>
        Page <strong className="text-gray-900">{page}</strong> of{' '}
        <strong className="text-gray-900">{totalPages}</strong> ({count} {label})
      </span>
      <div className="inline-flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => onPageChange(Math.max(1, page - 1))}
          disabled={disabled || page <= 1}
          aria-label="Previous page"
          className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-gray-300 rounded font-medium text-gray-700 hover:bg-gray-100 disabled:opacity-45"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
          Prev
        </button>
        <button
          type="button"
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
          disabled={disabled || page >= totalPages}
          aria-label="Next page"
          className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-gray-300 rounded font-medium text-gray-700 hover:bg-gray-100 disabled:opacity-45"
        >
          Next
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
};
