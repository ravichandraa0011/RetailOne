export type MallStatus = 'PENDING_SETUP' | 'ACTIVE' | 'INACTIVE' | 'SUSPENDED';

export type MallUnitStatus = 'VACANT' | 'OCCUPIED' | 'MAINTENANCE';

export type MallRole = 'MALL_ADMIN' | 'LEASING_MANAGER' | 'MALL_STAFF' | 'MALL_VIEWER';

export type MallMembershipStatus = 'ACTIVE' | 'SUSPENDED' | 'REMOVED';

export type MallLeaseStatus =
  | 'REQUESTED'
  | 'INVITED'
  | 'ACTIVE'
  | 'REJECTED'
  | 'CANCELLED'
  | 'TERMINATED'
  | 'EXPIRED';

export interface Mall {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  code: string;
  description: string;
  contact_email: string;
  contact_phone: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  timezone: string;
  operating_hours: string;
  is_public_directory_enabled: boolean;
  status: MallStatus;
  created_at: string;
  updated_at: string;
}

export interface MallFloor {
  id: string;
  mall_id: string;
  code: string;
  name: string;
  level_order: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface MallUnit {
  id: string;
  mall_id: string;
  floor_id: string;
  floor_code: string;
  floor_name: string;
  unit_number: string;
  zone_label: string;
  area_sqft: string | null;
  status: MallUnitStatus;
  created_at: string;
  updated_at: string;
}

export interface MallLease {
  id: string;
  lease_number: string;
  mall_id: string;
  mall_name: string;
  mall_code: string;
  unit_id: string;
  unit_number: string;
  floor_code: string;
  shop_id: string;
  shop_name: string;
  shop_code: string;
  branch_id: string;
  branch_name: string;
  branch_code: string;
  status: MallLeaseStatus;
  start_date: string | null;
  end_date: string | null;
  directory_name_snapshot: string;
  notes: string;
  approved_by_mall_at: string | null;
  approved_by_shop_at: string | null;
  terminated_at: string | null;
  termination_reason: string;
  created_at: string;
  updated_at: string;
}

export interface MallMembership {
  id: string;
  mall_id: string;
  organization_membership_id: string;
  user_id: string;
  email: string;
  first_name: string;
  last_name: string;
  organization_role: string;
  role: MallRole;
  status: MallMembershipStatus;
  created_at: string;
  updated_at: string;
}

export interface MallSummary {
  mall_id: string;
  mall_name: string;
  status: MallStatus;
  total_floors: number;
  total_units: number;
  occupied_units: number;
  vacant_units: number;
  maintenance_units: number;
  occupancy_rate_pct: number;
  active_leases_count: number;
  pending_requests_count: number;
  pending_invites_count: number;
}

export interface PublicMallSummary {
  name: string;
  slug: string;
  description: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  operating_hours: string;
  floors_count: number;
  active_store_count: number;
}

export interface PublicMallDirectoryStore {
  display_name: string;
  shop_type: string;
  branch_name: string;
  floor_code: string;
  floor_name: string;
  units: {
    unit_number: string;
    zone_label: string;
    floor_code: string;
    floor_name: string;
  }[];
  is_marketplace_enabled: boolean;
  marketplace_shop_slug: string | null;
}

export interface PublicMallDetail extends PublicMallSummary {
  floors: {
    code: string;
    name: string;
    level_order: number;
  }[];
  directory_stores: PublicMallDirectoryStore[];
}
