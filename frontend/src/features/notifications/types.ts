export type NotificationCategory =
  | 'ORDER'
  | 'LEASE'
  | 'SUBSCRIPTION'
  | 'GOVERNANCE'
  | 'SYSTEM';

export type NotificationType =
  | 'ORDER_PLACED'
  | 'ORDER_STATUS_CHANGED'
  | 'ORDER_CANCELLED'
  | 'LEASE_REQUESTED'
  | 'LEASE_INVITED'
  | 'LEASE_APPROVED'
  | 'LEASE_REJECTED'
  | 'LEASE_TERMINATED'
  | 'SUBSCRIPTION_ASSIGNED'
  | 'SUBSCRIPTION_STATUS_CHANGED'
  | 'SYSTEM_ALERT';

export type NotificationEntityType =
  | 'MARKETPLACE_ORDER'
  | 'SHOP_ORDER'
  | 'MALL_LEASE'
  | 'ORGANIZATION_SUBSCRIPTION'
  | 'ORGANIZATION'
  | 'SHOP'
  | 'MALL';

export type NotificationRouteKey =
  | 'BUYER_ORDER_DETAIL'
  | 'SHOP_ORDERS'
  | 'SHOP_MALL_LEASES'
  | 'MALL_LEASES'
  | 'ORG_SUBSCRIPTION'
  | 'PLATFORM_GOVERNANCE';

export interface NotificationItem {
  id: string;
  category: NotificationCategory;
  notification_type: NotificationType;
  title: string;
  message: string;
  is_read: boolean;
  read_at: string | null;
  organization_id: string | null;
  entity_type: NotificationEntityType | null;
  entity_id: string | null;
  action_route: NotificationRouteKey | string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface UnreadCountResponse {
  unread_count: number;
}

export interface MarkAllReadResponse {
  updated_count: number;
  unread_count: number;
}

export interface NotificationListParams {
  page?: number;
  page_size?: number;
  is_read?: boolean;
  category?: NotificationCategory;
  organization_id?: string;
}

export interface SaasNavIntent {
  tab: 'orders' | 'mall-leases';
  organizationId?: string | null;
  shopId?: string | null;
  nonce: number;
}

export interface MallNavIntent {
  tab: 'leases';
  organizationId?: string | null;
  mallId?: string | null;
  nonce: number;
}

export interface MarketplaceNavIntent {
  view: 'orders';
  nonce: number;
}
