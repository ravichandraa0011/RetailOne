import React from 'react';
import { Calendar, Download, Loader2 } from 'lucide-react';
import { getDefaultForwardRange, getDefaultPastRange } from '../utils';

interface KpiCardProps {
  label: string;
  value: string;
  subtext?: string;
  tone?: 'default' | 'green' | 'amber' | 'red' | 'brand';
  icon?: React.ReactNode;
}

const TONE_CLASSES: Record<NonNullable<KpiCardProps['tone']>, string> = {
  default: 'bg-white border-gray-200 text-gray-900',
  green: 'bg-green-50/60 border-green-200 text-green-900',
  amber: 'bg-amber-50/70 border-amber-200 text-amber-900',
  red: 'bg-red-50/70 border-red-200 text-red-900',
  brand: 'bg-brand-50/50 border-brand-200 text-brand-900',
};

export const KpiCard: React.FC<KpiCardProps> = ({
  label,
  value,
  subtext,
  tone = 'default',
  icon,
}) => (
  <div className={`border rounded-xl p-4 shadow-sm space-y-1 ${TONE_CLASSES[tone]}`}>
    <div className="flex items-center justify-between gap-2 text-xs font-medium text-gray-600">
      <span>{label}</span>
      {icon}
    </div>
    <div className="text-xl font-bold tracking-tight">{value}</div>
    {subtext && <div className="text-xs text-gray-600 leading-snug">{subtext}</div>}
  </div>
);

interface DateRangeControlsProps {
  idPrefix: string;
  dateFrom: string;
  dateTo: string;
  onDateFromChange: (val: string) => void;
  onDateToChange: (val: string) => void;
  onApply: () => void;
  onSelectPreset: (from: string, to: string) => void;
  loading?: boolean;
  forwardPresets?: boolean;
  validationError?: string | null;
  extraControls?: React.ReactNode;
}

export const DateRangeControls: React.FC<DateRangeControlsProps> = ({
  idPrefix,
  dateFrom,
  dateTo,
  onDateFromChange,
  onDateToChange,
  onApply,
  onSelectPreset,
  loading = false,
  forwardPresets = false,
  validationError = null,
  extraControls,
}) => {
  const presets = forwardPresets
    ? [
        { label: 'Next 30d', days: 30 },
        { label: 'Next 60d', days: 60 },
        { label: 'Next 90d', days: 90 },
      ]
    : [
        { label: '7d', days: 7 },
        { label: '30d', days: 30 },
        { label: '90d', days: 90 },
      ];

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onApply();
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="bg-gray-50 border border-gray-200 rounded-xl p-3.5 space-y-3"
    >
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label
            htmlFor={`${idPrefix}-from`}
            className="block text-xs font-semibold text-gray-700 mb-1"
          >
            From (IST)
          </label>
          <input
            id={`${idPrefix}-from`}
            type="date"
            value={dateFrom}
            onChange={(e) => onDateFromChange(e.target.value)}
            className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
          />
        </div>
        <div>
          <label
            htmlFor={`${idPrefix}-to`}
            className="block text-xs font-semibold text-gray-700 mb-1"
          >
            To (IST)
          </label>
          <input
            id={`${idPrefix}-to`}
            type="date"
            value={dateTo}
            onChange={(e) => onDateToChange(e.target.value)}
            className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
          />
        </div>

        {extraControls}

        <div className="flex flex-wrap items-center gap-1.5">
          {presets.map((p) => (
            <button
              key={p.label}
              type="button"
              disabled={loading}
              onClick={() => {
                const range = forwardPresets
                  ? getDefaultForwardRange(p.days)
                  : getDefaultPastRange(p.days);
                onSelectPreset(range.dateFrom, range.dateTo);
              }}
              className="px-2.5 py-1.5 text-xs font-medium border border-gray-300 rounded-lg bg-white hover:bg-gray-100 text-gray-700 disabled:opacity-50"
            >
              {p.label}
            </button>
          ))}
        </div>

        <button
          type="submit"
          disabled={loading}
          className="inline-flex items-center px-3.5 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-semibold rounded-lg disabled:opacity-50"
        >
          {loading ? (
            <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />
          ) : (
            <Calendar className="w-3.5 h-3.5 mr-1.5" />
          )}
          Apply Range
        </button>
      </div>

      {validationError && (
        <p role="alert" className="text-xs font-medium text-red-700">
          {validationError}
        </p>
      )}
    </form>
  );
};

export interface TrendBarItem {
  label: string;
  primaryValue: number;
  secondaryValue?: number;
  tooltip: string;
}

interface TrendSvgBarChartProps {
  title: string;
  items: TrendBarItem[];
  primaryLabel: string;
  secondaryLabel?: string;
  valueFormatter: (v: number) => string;
}

export const TrendSvgBarChart: React.FC<TrendSvgBarChartProps> = ({
  title,
  items,
  primaryLabel,
  secondaryLabel,
  valueFormatter,
}) => {
  if (items.length === 0) {
    return (
      <div className="p-6 text-center text-xs text-gray-500 border border-dashed border-gray-200 rounded-lg">
        No daily data available for this range.
      </div>
    );
  }

  const maxVal = Math.max(
    1,
    ...items.map((item) => item.primaryValue + (item.secondaryValue || 0))
  );
  const width = 640;
  const height = 160;
  const padTop = 12;
  const padBottom = 18;
  const chartHeight = height - padTop - padBottom;
  const step = width / items.length;
  const barWidth = Math.max(3, Math.min(20, step * 0.68));

  const firstLabel = items[0]?.label || '';
  const midLabel = items[Math.floor(items.length / 2)]?.label || '';
  const lastLabel = items[items.length - 1]?.label || '';

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-semibold text-gray-800">{title}</span>
        <div className="flex items-center gap-3 text-[11px] text-gray-600">
          <span className="inline-flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-sm bg-brand-600 inline-block" />
            {primaryLabel}
          </span>
          {secondaryLabel && (
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500 inline-block" />
              {secondaryLabel}
            </span>
          )}
          <span className="text-gray-400">Peak: {valueFormatter(maxVal)}</span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-40 bg-gray-50/60 border border-gray-200 rounded-lg"
        role="img"
        aria-label={title}
      >
        <line
          x1={0}
          y1={padTop + chartHeight}
          x2={width}
          y2={padTop + chartHeight}
          stroke="#e5e7eb"
          strokeWidth={1}
        />
        {items.map((item, idx) => {
          const total = item.primaryValue + (item.secondaryValue || 0);
          const primaryH = (item.primaryValue / maxVal) * chartHeight;
          const secondaryH = ((item.secondaryValue || 0) / maxVal) * chartHeight;
          const x = idx * step + (step - barWidth) / 2;
          const baseY = padTop + chartHeight;
          const primaryY = baseY - primaryH;
          const secondaryY = primaryY - secondaryH;

          return (
            <g key={item.label}>
              <title>{item.tooltip}</title>
              {total === 0 ? (
                <rect
                  x={x}
                  y={baseY - 2}
                  width={barWidth}
                  height={2}
                  rx={1}
                  fill="#d1d5db"
                />
              ) : (
                <>
                  {primaryH > 0 && (
                    <rect
                      x={x}
                      y={primaryY}
                      width={barWidth}
                      height={primaryH}
                      rx={1.5}
                      className="fill-brand-600"
                    />
                  )}
                  {secondaryH > 0 && (
                    <rect
                      x={x}
                      y={secondaryY}
                      width={barWidth}
                      height={secondaryH}
                      rx={1.5}
                      className="fill-emerald-500"
                    />
                  )}
                </>
              )}
            </g>
          );
        })}
      </svg>

      <div className="flex justify-between text-[11px] font-mono text-gray-500 px-1">
        <span>{firstLabel}</span>
        {items.length > 2 && <span>{midLabel}</span>}
        <span>{lastLabel}</span>
      </div>
    </div>
  );
};

interface CsvButtonOption<T extends string> {
  type: T;
  label: string;
}

interface CsvExportBarProps<T extends string> {
  options: CsvButtonOption<T>[];
  downloadingType: T | null;
  onExport: (reportType: T) => void;
}

export function CsvExportBar<T extends string>({
  options,
  downloadingType,
  onExport,
}: CsvExportBarProps<T>) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs font-semibold text-gray-600 mr-1">Export CSV:</span>
      {options.map((opt) => {
        const active = downloadingType === opt.type;
        return (
          <button
            key={opt.type}
            type="button"
            disabled={downloadingType !== null}
            onClick={() => onExport(opt.type)}
            className="inline-flex items-center px-2.5 py-1 text-xs font-medium border border-gray-300 bg-white hover:bg-gray-50 text-gray-700 rounded-lg disabled:opacity-50"
          >
            {active ? (
              <Loader2 className="w-3.5 h-3.5 mr-1 animate-spin" />
            ) : (
              <Download className="w-3.5 h-3.5 mr-1 text-gray-500" />
            )}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
