import { User } from '../auth/types';
import {
  NotificationCategory,
  NotificationItem,
  NotificationRouteKey,
} from './types';

export const ALLOWLISTED_ROUTE_KEYS: ReadonlySet<NotificationRouteKey> = new Set<NotificationRouteKey>([
  'BUYER_ORDER_DETAIL',
  'SHOP_ORDERS',
  'SHOP_MALL_LEASES',
  'MALL_LEASES',
  'ORG_SUBSCRIPTION',
  'PLATFORM_GOVERNANCE',
]);

export const NOTIFICATION_CATEGORIES: ReadonlyArray<{ value: NotificationCategory; label: string }> = [
  { value: 'ORDER', label: 'Orders' },
  { value: 'LEASE', label: 'Mall Leases' },
  { value: 'SUBSCRIPTION', label: 'Subscriptions' },
  { value: 'GOVERNANCE', label: 'Governance' },
  { value: 'SYSTEM', label: 'System' },
];

export const CATEGORY_BADGE_CLASS: Record<NotificationCategory, string> = {
  ORDER: 'bg-blue-50 text-blue-700 border-blue-200',
  LEASE: 'bg-purple-50 text-purple-700 border-purple-200',
  SUBSCRIPTION: 'bg-amber-50 text-amber-800 border-amber-200',
  GOVERNANCE: 'bg-red-50 text-red-700 border-red-200',
  SYSTEM: 'bg-gray-100 text-gray-700 border-gray-300',
};

export const CATEGORY_LABEL: Record<NotificationCategory, string> = {
  ORDER: 'Order',
  LEASE: 'Lease',
  SUBSCRIPTION: 'Subscription',
  GOVERNANCE: 'Governance',
  SYSTEM: 'System',
};

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export const isValidUuid = (val: unknown): val is string =>
  typeof val === 'string' && UUID_REGEX.test(val.trim());

export const formatUnreadBadge = (count: number): string => {
  if (!Number.isFinite(count) || count <= 0) return '';
  return count > 99 ? '99+' : String(Math.floor(count));
};

export const formatNotificationTime = (isoString: string): string => {
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return '';
  const diffSec = Math.floor((Date.now() - dt.getTime()) / 1000);
  if (diffSec < 60) return 'Just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d ago`;
  return dt.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};

export const formatNotificationFullTimestamp = (isoString: string): string => {
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return isoString;
  return dt.toLocaleString();
};

export const isAllowlistedRouteKey = (
  route: string | null | undefined
): route is NotificationRouteKey => {
  if (!route) return false;
  return ALLOWLISTED_ROUTE_KEYS.has(route as NotificationRouteKey);
};

export const canNavigateNotification = (
  notif: NotificationItem,
  user: User | null
): boolean => {
  if (!user || !isAllowlistedRouteKey(notif.action_route)) {
    return false;
  }

  switch (notif.action_route) {
    case 'BUYER_ORDER_DETAIL':
      return true;

    case 'SHOP_ORDERS':
    case 'SHOP_MALL_LEASES':
    case 'ORG_SUBSCRIPTION':
    case 'MALL_LEASES': {
      if (!notif.organization_id) return false;
      return Boolean(
        user.memberships?.some(
          (m) => m.organization_id === notif.organization_id && m.status === 'ACTIVE'
        )
      );
    }

    case 'PLATFORM_GOVERNANCE':
      return Boolean(user.is_platform_operator && user.platform_role);

    default:
      return false;
  }
};

export interface MetadataChip {
  label: string;
  value: string;
}

const SAFE_METADATA_FIELDS: ReadonlyArray<{ key: string; label: string }> = [
  { key: 'order_number', label: 'Order' },
  { key: 'lease_number', label: 'Lease' },
  { key: 'plan_code', label: 'Plan' },
  { key: 'shop_name', label: 'Shop' },
  { key: 'branch_name', label: 'Branch' },
  { key: 'mall_name', label: 'Mall' },
  { key: 'unit_number', label: 'Unit' },
  { key: 'status', label: 'Status' },
];

export const extractSafeMetadataChips = (
  metadata: Record<string, unknown> | null | undefined
): MetadataChip[] => {
  if (!metadata || typeof metadata !== 'object') return [];
  const chips: MetadataChip[] = [];
  for (const field of SAFE_METADATA_FIELDS) {
    const raw = metadata[field.key];
    if (typeof raw === 'string' && raw.trim() && !/^(https?:|javascript:|data:)/i.test(raw.trim())) {
      chips.push({ label: field.label, value: raw.trim().slice(0, 64) });
    }
  }
  return chips;
};

export const extractNotificationError = (err: unknown, fallback: string): string => {
  const resp = (err as { response?: { data?: Record<string, unknown> } })?.response;
  const data = resp?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};
