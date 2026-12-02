import React, { useState } from 'react';
import { Calendar, Download, Loader2 } from 'lucide-react';
import { getDefaultForwardRange, getDefaultPastRange } from '../utils';

interface KpiCardProps {
  label: string;
  value: string;
  subtext?: string;
  tone?: 'default' | 'green' | 'amber' | 'red' | 'brand';
  icon?: React.ReactNode;
}

const TONE_CLASSES: Record<
  NonNullable<KpiCardProps['tone']>,
  { card: string; iconWrap: string }
> = {
  default: {
    card: 'bg-white border-stone-200/90 text-ink-900',
    iconWrap: 'bg-stone-100 border-stone-200 text-ink-500',
  },
  green: {
    card: 'bg-emerald-50/50 border-emerald-200/90 text-emerald-950',
    iconWrap: 'bg-emerald-100/80 border-emerald-200 text-emerald-700',
  },
  amber: {
    card: 'bg-amber-50/60 border-amber-200/90 text-amber-950',
    iconWrap: 'bg-amber-100/80 border-amber-200 text-amber-700',
  },
  red: {
    card: 'bg-rose-50/60 border-rose-200/90 text-rose-950',
    iconWrap: 'bg-rose-100/80 border-rose-200 text-rose-700',
  },
  brand: {
    card: 'bg-brand-50/50 border-brand-200/90 text-brand-950',
    iconWrap: 'bg-brand-100/80 border-brand-200 text-brand-700',
  },
};

export const KpiCard: React.FC<KpiCardProps> = ({
  label,
  value,
  subtext,
  tone = 'default',
  icon,
}) => {
  const styles = TONE_CLASSES[tone];
  return (
    <div
      className={`border rounded-xl p-4 shadow-card transition-all duration-200 hover:shadow-card-hover space-y-2 ${styles.card}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-ink-500">{label}</span>
        {icon && (
          <span
            className={`w-7 h-7 rounded-lg border flex items-center justify-center shrink-0 ${styles.iconWrap}`}
          >
            {icon}
          </span>
        )}
      </div>
      <div className="text-xl sm:text-2xl font-bold tracking-tight r1-tabular">{value}</div>
      {subtext && <div className="text-xs text-ink-500 leading-snug">{subtext}</div>}
    </div>
  );
};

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
      className="bg-stone-50/90 border border-stone-200 rounded-xl p-4 space-y-3"
    >
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label
            htmlFor={`${idPrefix}-from`}
            className="block text-xs font-semibold text-ink-700 mb-1"
          >
            From (IST)
          </label>
          <input
            id={`${idPrefix}-from`}
            type="date"
            value={dateFrom}
            onChange={(e) => onDateFromChange(e.target.value)}
            className="px-2.5 py-1.5 border border-stone-300 rounded-lg text-xs bg-white text-ink-900"
          />
        </div>
        <div>
          <label
            htmlFor={`${idPrefix}-to`}
            className="block text-xs font-semibold text-ink-700 mb-1"
          >
            To (IST)
          </label>
          <input
            id={`${idPrefix}-to`}
            type="date"
            value={dateTo}
            onChange={(e) => onDateToChange(e.target.value)}
            className="px-2.5 py-1.5 border border-stone-300 rounded-lg text-xs bg-white text-ink-900"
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
              className="r1-btn-secondary px-2.5 py-1.5 text-xs"
            >
              {p.label}
            </button>
          ))}
        </div>

        <button type="submit" disabled={loading} className="r1-btn-primary px-3.5 py-1.5 text-xs">
          {loading ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Calendar className="w-3.5 h-3.5" />
          )}
          Apply Range
        </button>
      </div>

      {validationError && (
        <p role="alert" className="text-xs font-medium text-rose-700">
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
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  if (items.length === 0) {
    return (
      <div className="p-8 text-center text-xs text-ink-500 border border-dashed border-stone-300 rounded-xl bg-stone-50/50">
        No daily data available for this range.
      </div>
    );
  }

  const maxVal = Math.max(
    1,
    ...items.map((item) => item.primaryValue + (item.secondaryValue || 0))
  );
  const width = 640;
  const height = 176;
  const padTop = 16;
  const padBottom = 18;
  const chartHeight = height - padTop - padBottom;
  const step = width / items.length;
  const barWidth = Math.max(4, Math.min(22, step * 0.68));

  const firstLabel = items[0]?.label || '';
  const midLabel = items[Math.floor(items.length / 2)]?.label || '';
  const lastLabel = items[items.length - 1]?.label || '';
  const hoveredItem = hoveredIdx !== null ? items[hoveredIdx] : null;

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-semibold text-ink-900">{title}</span>
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-500">
          {hoveredItem ? (
            <span className="px-2.5 py-0.5 rounded-full bg-brand-50 text-brand-900 border border-brand-200 font-medium r1-tabular">
              {hoveredItem.tooltip}
            </span>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-sm bg-brand-600 inline-block" />
                {primaryLabel}
              </span>
              {secondaryLabel && (
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-sm bg-emerald-400 inline-block" />
                  {secondaryLabel}
                </span>
              )}
              <span className="text-ink-400 r1-tabular">Peak: {valueFormatter(maxVal)}</span>
            </>
          )}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-44 bg-canvas/70 border border-stone-200/90 rounded-xl"
        role="img"
        aria-label={title}
        onMouseLeave={() => setHoveredIdx(null)}
      >
        {/* Subtle horizontal reference gridlines */}
        {[0.25, 0.5, 0.75, 1].map((ratio) => {
          const y = padTop + chartHeight * (1 - ratio);
          return (
            <line
              key={ratio}
              x1={0}
              y1={y}
              x2={width}
              y2={y}
              stroke="#e5e7eb"
              strokeDasharray="3 4"
              strokeWidth={1}
            />
          );
        })}
        <line
          x1={0}
          y1={padTop + chartHeight}
          x2={width}
          y2={padTop + chartHeight}
          stroke="#d6d3d1"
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
          const isHovered = hoveredIdx === idx;

          return (
            <g
              key={item.label}
              onMouseEnter={() => setHoveredIdx(idx)}
              className="cursor-pointer"
            >
              <title>{item.tooltip}</title>
              {/* Invisible full-height hover hit zone */}
              <rect
                x={idx * step}
                y={padTop}
                width={step}
                height={chartHeight}
                fill={isHovered ? 'rgba(13, 122, 84, 0.06)' : 'transparent'}
              />
              {total === 0 ? (
                <rect
                  x={x}
                  y={baseY - 2}
                  width={barWidth}
                  height={2}
                  rx={1}
                  fill="#d6d3d1"
                />
              ) : (
                <>
                  {primaryH > 0 && (
                    <rect
                      x={x}
                      y={primaryY}
                      width={barWidth}
                      height={primaryH}
                      rx={2}
                      className={`transition-opacity duration-150 ${
                        isHovered ? 'fill-brand-700' : 'fill-brand-600'
                      }`}
                    />
                  )}
                  {secondaryH > 0 && (
                    <rect
                      x={x}
                      y={secondaryY}
                      width={barWidth}
                      height={secondaryH}
                      rx={2}
                      className={`transition-opacity duration-150 ${
                        isHovered ? 'fill-emerald-500' : 'fill-emerald-400'
                      }`}
                    />
                  )}
                </>
              )}
            </g>
          );
        })}
      </svg>

      <div className="flex justify-between text-[11px] font-mono text-ink-400 px-1 r1-tabular">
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
      <span className="text-xs font-semibold text-ink-500 mr-1">Export CSV:</span>
      {options.map((opt) => {
        const active = downloadingType === opt.type;
        return (
          <button
            key={opt.type}
            type="button"
            disabled={downloadingType !== null}
            onClick={() => onExport(opt.type)}
            className="r1-btn-secondary px-2.5 py-1 text-xs"
          >
            {active ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-brand-600" />
            ) : (
              <Download className="w-3.5 h-3.5 text-ink-400" />
            )}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
