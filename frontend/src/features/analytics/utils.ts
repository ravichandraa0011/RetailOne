import { apiClient } from '../../services/api';

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
export const MAX_ANALYTICS_DAYS = 366;

const parseJsonPayloadError = (data: Record<string, unknown>, fallback: string): string => {
  if (typeof data.detail === 'string') return data.detail;
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const extractAnalyticsError = async (err: unknown, fallback: string): Promise<string> => {
  const response = (err as { response?: { data?: unknown } })?.response;
  const rawData = response?.data;
  if (!rawData) return fallback;

  if (typeof Blob !== 'undefined' && rawData instanceof Blob) {
    try {
      const text = await rawData.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      return parseJsonPayloadError(parsed, fallback);
    } catch {
      return fallback;
    }
  }

  if (typeof rawData === 'object' && rawData !== null) {
    return parseJsonPayloadError(rawData as Record<string, unknown>, fallback);
  }

  return fallback;
};

export const formatMoney = (value: string | number | null | undefined, currency = 'INR'): string => {
  if (value === null || value === undefined || value === '') return '—';
  const num = typeof value === 'number' ? value : Number(value);
  if (Number.isNaN(num)) return String(value);
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: currency || 'INR',
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
  } catch {
    return `${currency} ${num.toFixed(2)}`;
  }
};

export const formatCount = (value: number | null | undefined): string => {
  if (value === null || value === undefined) return '0';
  return new Intl.NumberFormat('en-IN').format(value);
};

export const toIstDateString = (date: Date = new Date()): string => {
  try {
    // en-CA formats YYYY-MM-DD cleanly across supported browsers
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 10);
  }
};

export const shiftDaysIso = (baseIso: string, deltaDays: number): string => {
  const [y, m, d] = baseIso.split('-').map(Number);
  const utcDate = new Date(Date.UTC(y, m - 1, d + deltaDays));
  return utcDate.toISOString().slice(0, 10);
};

export const getDefaultPastRange = (days = 30): { dateFrom: string; dateTo: string } => {
  const dateTo = toIstDateString(new Date());
  const dateFrom = shiftDaysIso(dateTo, -(days - 1));
  return { dateFrom, dateTo };
};

export const getDefaultForwardRange = (days = 90): { dateFrom: string; dateTo: string } => {
  const dateFrom = toIstDateString(new Date());
  const dateTo = shiftDaysIso(dateFrom, days - 1);
  return { dateFrom, dateTo };
};

export const validateDateRange = (
  dateFrom: string,
  dateTo: string,
  maxDays = MAX_ANALYTICS_DAYS
): string | null => {
  if (!ISO_DATE_RE.test(dateFrom) || !ISO_DATE_RE.test(dateTo)) {
    return 'Both From and To dates must use YYYY-MM-DD format.';
  }
  const [sy, sm, sd] = dateFrom.split('-').map(Number);
  const [ey, em, ed] = dateTo.split('-').map(Number);
  const start = new Date(Date.UTC(sy, sm - 1, sd));
  const end = new Date(Date.UTC(ey, em - 1, ed));
  if (
    start.getUTCFullYear() !== sy ||
    start.getUTCMonth() !== sm - 1 ||
    start.getUTCDate() !== sd ||
    end.getUTCFullYear() !== ey ||
    end.getUTCMonth() !== em - 1 ||
    end.getUTCDate() !== ed
  ) {
    return 'Invalid calendar date selected.';
  }
  if (start.getTime() > end.getTime()) {
    return 'Start date cannot be after end date.';
  }
  const spanDays = Math.floor((end.getTime() - start.getTime()) / 86400000) + 1;
  if (spanDays > maxDays) {
    return `Date range cannot exceed ${maxDays} days (selected ${spanDays} days).`;
  }
  return null;
};

const extractFilenameFromDisposition = (headerValue: string | undefined, fallback: string): string => {
  if (!headerValue) return fallback;
  const match = /filename="?([^";\r\n]+)"?/i.exec(headerValue);
  if (match && match[1]) {
    return match[1].trim();
  }
  return fallback;
};

export const downloadAnalyticsCsv = async (
  endpoint: string,
  params: Record<string, string | number | undefined>,
  fallbackFilename: string
): Promise<void> => {
  const cleanParams: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '') {
      cleanParams[k] = v;
    }
  }
  const res = await apiClient.get<Blob>(endpoint, {
    params: cleanParams,
    responseType: 'blob',
  });
  const filename = extractFilenameFromDisposition(
    res.headers?.['content-disposition'],
    fallbackFilename
  );
  const blobUrl = window.URL.createObjectURL(res.data);
  try {
    const anchor = document.createElement('a');
    anchor.href = blobUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.URL.revokeObjectURL(blobUrl);
  }
};
