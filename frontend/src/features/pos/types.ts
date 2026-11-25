import { PaginatedResponse } from '../inventory/types';

export type { PaginatedResponse };

export type POSSaleStatus = 'DRAFT' | 'COMPLETED' | 'CANCELLED';
export type SalePaymentStatus = 'UNPAID' | 'PARTIAL' | 'FAILED' | 'PAID';
export type POSPaymentMethod = 'CASH' | 'EXTERNAL_UPI' | 'EXTERNAL_CARD';
export type POSPaymentStatus = 'PENDING' | 'CONFIRMED' | 'FAILED' | 'CANCELLED';

export interface POSCatalogItem {
  variant_id: string;
  product_id: string;
  product_code: string;
  product_name: string;
  category_name: string;
  sku: string;
  internal_barcode: string;
  size: string;
  color: string;
  unit_price: string;
  on_hand: number;
  reserved: number;
  available: number;
}

export interface POSSaleItem {
  id: string;
  variant_id: string;
  product_id: string;
  product_code_snapshot: string;
  product_name_snapshot: string;
  sku_snapshot: string;
  barcode_snapshot: string;
  size_snapshot: string;
  color_snapshot: string;
  quantity: number;
  unit_price: string;
  line_total: string;
}

export interface POSPayment {
  id: string;
  shop_id: string;
  sale_id: string;
  payment_method: POSPaymentMethod;
  status: POSPaymentStatus;
  amount: string;
  tendered_amount: string;
  change_given: string;
  external_reference: string;
  confirmation_notes: string;
  failure_reason: string;
  recorded_by_id: string;
  recorded_by_email: string;
  confirmed_by_id: string | null;
  confirmed_by_email: string | null;
  confirmed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface POSSale {
  id: string;
  shop_id: string;
  branch_id: string;
  branch_name: string;
  branch_code: string;
  inventory_operation_id: string | null;
  sale_number: string;
  receipt_number: string;
  status: POSSaleStatus;
  payment_status: SalePaymentStatus;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  confirmed_paid_amount: string;
  remaining_due_amount: string;
  cash_change_given: string;
  tax_configured: boolean;
  tax_disclaimer: string;
  reconciliation_required: boolean;
  reconciliation_reason: string;
  customer_name: string;
  customer_phone: string;
  notes: string;
  cancellation_reason: string;
  cashier_id: string;
  cashier_email: string;
  completed_by_id: string | null;
  completed_by_email: string | null;
  cancelled_by_id: string | null;
  cancelled_by_email: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
  items: POSSaleItem[];
  payments: POSPayment[];
}

export interface POSReceipt {
  document_title: string;
  sale_id: string;
  sale_number: string;
  receipt_number: string;
  status: POSSaleStatus;
  payment_status: SalePaymentStatus;
  issued_at: string | null;
  currency: string;
  tax_configured: boolean;
  tax_disclaimer: string;
  shop: {
    id: string;
    name: string;
    code: string;
    contact_phone: string;
    contact_email: string;
    tax_identifier: string;
  };
  branch: {
    id: string;
    name: string;
    code: string;
    phone_number: string;
    address_line1: string;
    address_line2: string;
    city: string;
    state: string;
    postal_code: string;
  };
  cashier_email: string;
  completed_by_email: string | null;
  customer_name: string;
  customer_phone: string;
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  confirmed_paid_amount: string;
  cash_change_given: string;
  items: POSSaleItem[];
  payments: POSPayment[];
}
