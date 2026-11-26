import { PlatformRole } from '../auth/types';

export type ShopStatus = 'PENDING_SETUP' | 'ACTIVE' | 'INACTIVE' | 'SUSPENDED';
export type MallStatus = 'PENDING_SETUP' | 'ACTIVE' | 'INACTIVE' | 'SUSPENDED';
export type SellerKYCStatus =
  | 'NOT_STARTED'
  | 'PENDING_KYC'
  | 'ACTIVE'
  | 'NEEDS_CLARIFICATION'
  | 'SUSPENDED';

export type SubscriptionStatus =
  | 'TRIALING'
  | 'ACTIVE'
  | 'PAST_DUE'
  | 'SUSPENDED'
  | 'EXPIRED'
  | 'CANCELLED';

export interface PlatformHealthSummary {
  organizations: {
    total: number;
    active: number;
    inactive: number;
  };
  shops: {
    total: number;
    active: number;
    pending_setup: number;
    inactive: number;
    suspended: number;
    marketplace_enabled: number;
  };
  malls: {
    total: number;
    active: number;
    pending_setup: number;
    inactive: number;
    suspended: number;
    active_leases: number;
  };
  merchant_kyc: {
    total: number;
    not_started: number;
    pending_kyc: number;
    active: number;
    needs_clarification: number;
    suspended: number;
  };
  audit_logs_total: number;
}

export interface PlatformOrganization {
  id: string;
  name: string;
  slug: string;
  legal_name: string;
  tax_identifier: string;
  is_active: boolean;
  shop_count: number;
  mall_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlatformShop {
  id: string;
  organization_id: string;
  organization_name: string;
  organization_is_active: boolean;
  name: string;
  slug: string;
  code: string;
  shop_type: string;
  is_marketplace_enabled: boolean;
  status: ShopStatus;
  branch_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlatformMall {
  id: string;
  organization_id: string;
  organization_name: string;
  organization_is_active: boolean;
  name: string;
  slug: string;
  code: string;
  city: string;
  state: string;
  is_public_directory_enabled: boolean;
  status: MallStatus;
  unit_count: number;
  active_lease_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlatformMerchantKYC {
  id: string;
  shop_id: string;
  shop_name: string;
  shop_status: ShopStatus;
  organization_id: string;
  organization_name: string;
  provider: string;
  provider_account_id: string;
  kyc_status: SellerKYCStatus;
  bank_account_last4: string;
  settlements_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlatformAuditLog {
  id: string;
  actor_id: string;
  actor_email: string;
  action: string;
  target_type: string;
  target_id: string;
  organization_id: string | null;
  reason: string;
  previous_state: Record<string, unknown>;
  new_state: Record<string, unknown>;
  request_id: string;
  created_at: string;
}

export interface SubscriptionPlan {
  id: string;
  code: string;
  name: string;
  description: string;
  max_shops: number | null;
  max_branches: number | null;
  max_malls: number | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface OrganizationSubscription {
  id: string;
  organization_id: string;
  organization_name: string;
  plan: SubscriptionPlan;
  status: SubscriptionStatus;
  start_date: string;
  end_date: string | null;
  notes: string;
  assigned_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface TenantSubscriptionSummary {
  organization_id: string;
  organization_name: string;
  has_subscription: boolean;
  enforcement_policy: 'SUBSCRIPTION_PLAN' | 'UNSUBSCRIBED_GRACE' | 'UNSUBSCRIBED_BLOCKED';
  subscription: OrganizationSubscription | null;
  limits: {
    max_shops: number | null;
    max_branches: number | null;
    max_malls: number | null;
  };
  usage: {
    shops: number;
    branches: number;
    malls: number;
  };
  remaining: {
    shops: number | null;
    branches: number | null;
    malls: number | null;
  };
  can_create: {
    shop: boolean;
    branch: boolean;
    mall: boolean;
  };
}

export type { PlatformRole };
