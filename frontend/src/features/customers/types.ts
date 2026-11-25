import { PaginatedResponse } from '../inventory/types';

export type { PaginatedResponse };

export type CustomerStatus = 'ACTIVE' | 'INACTIVE';

export interface CustomerSummary {
  id: string;
  shop_id: string;
  home_branch_id: string | null;
  home_branch_name: string | null;
  home_branch_code: string | null;
  customer_code: string;
  full_name: string;
  phone: string;
  email: string;
  status: CustomerStatus;
  created_at: string;
}

export interface CustomerDetail extends CustomerSummary {
  marketing_opt_in: boolean;
  notes: string;
  created_by_id: string;
  created_by_email: string;
  updated_by_id: string | null;
  updated_by_email: string | null;
  updated_at: string;
}

export interface CustomerPOSHistorySale {
  id: string;
  sale_number: string;
  receipt_number: string;
  branch_id: string;
  branch_name: string;
  branch_code: string;
  status: string;
  payment_status: string;
  currency: string;
  total_amount: string;
  completed_at: string | null;
  created_at: string;
}

export interface CustomerPOSHistoryReturn {
  id: string;
  return_number: string;
  return_receipt_number: string;
  original_sale_id: string;
  original_sale_number: string;
  return_branch_id: string;
  return_branch_name: string;
  return_branch_code: string;
  status: string;
  refund_status: string;
  currency: string;
  return_subtotal_amount: string;
  settled_refund_amount: string;
  completed_at: string | null;
  created_at: string;
}

export interface CustomerPOSHistory {
  customer_id: string;
  customer_code: string;
  full_name: string;
  status: CustomerStatus;
  currency: string;
  summary: {
    sales_count: number;
    completed_sales_count: number;
    total_spent: string;
    returns_count: number;
    completed_returns_count: number;
    settled_refund_total: string;
  };
  sales: CustomerPOSHistorySale[];
  returns: CustomerPOSHistoryReturn[];
}
