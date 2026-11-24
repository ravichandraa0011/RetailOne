export interface User {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  phone_number: string;
  is_active: boolean;
  date_joined: string;
  memberships: UserMembershipSummary[];
}

export interface UserMembershipSummary {
  organization_id: string;
  organization_name: string;
  organization_slug: string;
  role: 'OWNER' | 'ADMIN' | 'MANAGER' | 'STAFF' | 'VIEWER';
  status: 'INVITED' | 'ACTIVE' | 'SUSPENDED' | 'REMOVED';
}

export interface AuthTokens {
  access: string;
  refresh: string;
}

export interface AuthResponse extends AuthTokens {
  user: User;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  legal_name: string;
  tax_identifier: string;
  is_active: boolean;
  my_role: string | null;
  created_at: string;
}
