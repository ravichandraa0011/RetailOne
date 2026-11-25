export type ShopStatus = 'PENDING_SETUP' | 'ACTIVE' | 'INACTIVE' | 'SUSPENDED';

export type ShopType =
  | 'APPAREL_BOUTIQUE'
  | 'MULTI_BRAND'
  | 'DEPARTMENT_STORE'
  | 'WHOLESALE'
  | 'OTHER';

export type BranchStatus = 'ACTIVE' | 'INACTIVE' | 'MAINTENANCE';

export type ShopRole = 'SHOP_OWNER' | 'SHOP_MANAGER' | 'SHOP_STAFF' | 'SHOP_VIEWER';

export type BranchAccessScope = 'ALL_BRANCHES' | 'ASSIGNED_BRANCHES';

export type BranchRole = 'BRANCH_MANAGER' | 'BRANCH_STAFF' | 'BRANCH_VIEWER';

export type AssignmentStatus = 'ACTIVE' | 'SUSPENDED' | 'REMOVED';

export interface Shop {
  id: string;
  organization: string;
  organization_name: string;
  name: string;
  slug: string;
  code: string;
  shop_type: ShopType;
  description: string;
  contact_email: string;
  contact_phone: string;
  tax_identifier: string;
  currency: string;
  timezone: string;
  is_marketplace_enabled: boolean;
  status: ShopStatus;
  my_shop_role: ShopRole | null;
  my_shop_scope: BranchAccessScope | null;
  primary_branch_id: string | null;
  branches_count: number;
  created_at: string;
  updated_at: string;
}

export interface Branch {
  id: string;
  shop: string;
  name: string;
  code: string;
  is_primary: boolean;
  phone_number: string;
  email: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  status: BranchStatus;
  created_at: string;
  updated_at: string;
}

export interface ShopMembership {
  id: string;
  shop: string;
  organization_membership: string;
  user_id: string;
  email: string;
  first_name: string;
  last_name: string;
  organization_role: string;
  role: ShopRole;
  scope: BranchAccessScope;
  status: AssignmentStatus;
  created_at: string;
}

export interface BranchAssignment {
  id: string;
  branch: string;
  shop_membership: string;
  user_id: string;
  email: string;
  first_name: string;
  last_name: string;
  shop_role: ShopRole;
  role: BranchRole;
  status: AssignmentStatus;
  created_at: string;
}

export interface OrganizationMember {
  id: string;
  user: {
    id: string;
    email: string;
    first_name: string;
    last_name: string;
    phone_number: string;
  };
  role: 'OWNER' | 'ADMIN' | 'MANAGER' | 'STAFF' | 'VIEWER';
  status: 'INVITED' | 'ACTIVE' | 'SUSPENDED' | 'REMOVED';
}
