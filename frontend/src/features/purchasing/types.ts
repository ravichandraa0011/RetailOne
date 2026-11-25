import { PaginatedResponse } from '../inventory/types';

export type { PaginatedResponse };

export type SupplierStatus = 'ACTIVE' | 'INACTIVE';

export type PurchaseOrderStatus =
  | 'DRAFT'
  | 'SUBMITTED'
  | 'APPROVED'
  | 'PARTIALLY_RECEIVED'
  | 'RECEIVED'
  | 'CANCELLED'
  | 'CLOSED_SHORT';

export interface Supplier {
  id: string;
  shop: string;
  supplier_code: string;
  name: string;
  legal_name: string;
  contact_person: string;
  email: string;
  phone: string;
  tax_identifier: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  payment_terms: string;
  notes: string;
  status: SupplierStatus;
  purchase_orders_count: number;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface SupplierProduct {
  id: string;
  shop: string;
  supplier: string;
  variant: string;
  sku: string;
  product_id: string;
  product_name: string;
  size: string;
  color: string;
  supplier_sku: string;
  last_cost_price: string | null;
  lead_time_days: number | null;
  min_order_quantity: number;
  is_preferred: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PurchaseOrderItem {
  id: string;
  variant: string;
  sku: string;
  product_name: string;
  size: string;
  color: string;
  ordered_quantity: number;
  unit_cost: string;
  tax_amount: string;
  line_total: string;
  received_accepted_quantity: number;
  received_damaged_quantity: number;
  remaining_quantity: number;
}

export interface PurchaseOrder {
  id: string;
  shop: string;
  po_number: string;
  supplier: string;
  supplier_code: string;
  supplier_name: string;
  destination_branch: string;
  destination_branch_code: string;
  destination_branch_name: string;
  status: PurchaseOrderStatus;
  supplier_reference: string;
  expected_delivery_date: string | null;
  currency: string;
  subtotal_amount: string;
  tax_amount: string;
  total_amount: string;
  tax_configured: boolean;
  tax_disclaimer: string;
  notes: string;
  cancellation_reason: string;
  close_short_reason: string;
  items: PurchaseOrderItem[];
  created_by: string;
  submitted_by: string | null;
  approved_by: string | null;
  cancelled_by: string | null;
  closed_by: string | null;
  submitted_at: string | null;
  approved_at: string | null;
  cancelled_at: string | null;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PurchaseReceiptItem {
  id: string;
  purchase_order_item: string;
  variant: string;
  sku: string;
  product_name: string;
  size: string;
  color: string;
  accepted_quantity: number;
  damaged_quantity: number;
  rejected_quantity: number;
  discrepancy_reason: string;
  unit_cost_snapshot: string;
}

export interface PurchaseReceipt {
  id: string;
  shop: string;
  purchase_order: string;
  po_number: string;
  po_status: PurchaseOrderStatus;
  branch: string;
  branch_code: string;
  branch_name: string;
  inventory_operation: string | null;
  receipt_number: string;
  supplier_invoice_number: string;
  delivery_notes: string;
  received_by: string;
  received_at: string;
  created_at: string;
  items: PurchaseReceiptItem[];
}
