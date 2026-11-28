import { PaginatedResponse } from '../inventory/types';

export type { PaginatedResponse };

export type POSSaleStatus = 'DRAFT' | 'COMPLETED' | 'CANCELLED';
export type SalePaymentStatus = 'UNPAID' | 'PARTIAL' | 'FAILED' | 'PAID';
export type POSPaymentMethod = 'CASH' | 'EXTERNAL_UPI' | 'EXTERNAL_CARD';
export type POSPaymentStatus = 'PENDING' | 'CONFIRMED' | 'FAILED' | 'CANCELLED';

export interface POSSerialSummary {
  id: string;
  serial_number: string;
  notes?: string;
  status?: string;
  branch_id?: string | null;
}

export interface POSCatalogItem {
  variant_id: string;
  product_id: string;
  product_code: string;
  product_name: string;
  category_name: string;
  sku: string;
  internal_barcode: string;
  barcode_type?: 'INTERNAL_CODE128' | 'NONE';
  size: string;
  color: string;
  unit_price: string;
  on_hand: number;
  reserved: number;
  available: number;
  track_serial_numbers?: boolean;
  available_serials_count?: number;
  available_serials?: POSSerialSummary[];
  matched_serial?: {
    id: string;
    serial_number: string;
    status: string;
    branch_id: string | null;
  } | null;
}

export interface POSSaleItemSerialRef {
  id: string;
  serial_number: string;
}

export interface POSSaleItem {
  id: string;
  variant_id: string;
  product_id: string;
  track_serial_numbers?: boolean;
  product_code_snapshot: string;
  product_name_snapshot: string;
  sku_snapshot: string;
  barcode_snapshot: string;
  size_snapshot: string;
  color_snapshot: string;
  quantity: number;
  unit_price: string;
  line_total: string;
  serial_numbers?: string[];
  serials?: POSSaleItemSerialRef[];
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
  customer_id: string | null;
  customer_code: string;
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
  customer_id: string | null;
  customer_code: string;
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

export type POSReturnStatus =
  | 'DRAFT'
  | 'INSPECTED'
  | 'APPROVED'
  | 'COMPLETED'
  | 'CANCELLED';

export type POSReturnRefundStatus =
  | 'UNREFUNDED'
  | 'PENDING'
  | 'PARTIALLY_RECORDED'
  | 'PARTIALLY_SETTLED'
  | 'AWAITING_EXTERNAL_CONFIRMATION'
  | 'SETTLED'
  | 'FAILED';

export type POSReturnDetailCondition =
  | 'NEW_UNWORN_TAGGED'
  | 'OPENED_SELLABLE'
  | 'DEFECTIVE'
  | 'CUSTOMER_DAMAGED'
  | 'USED_UNTAGGED';

export type POSReturnCondition =
  | 'UNINSPECTED'
  | POSReturnDetailCondition
  | 'MIXED';

export type POSReturnDisposition =
  | 'RESTOCK_SELLABLE'
  | 'QUARANTINE_REVIEW'
  | 'DAMAGED_UNSELLABLE'
  | 'RETURN_TO_SUPPLIER'
  | 'DISPOSE_WRITEOFF';

export type POSRefundStatus =
  | 'REQUESTED'
  | 'APPROVED'
  | 'RECORDED_MANUAL'
  | 'CONFIRMED_EXTERNAL'
  | 'FAILED'
  | 'CANCELLED';

export interface POSReturnItemInspectionDetail {
  id: string;
  condition: POSReturnDetailCondition;
  disposition: POSReturnDisposition;
  quantity: number;
  reason_code: string;
  notes: string;
}

export interface POSReturnInspectionLog {
  id: string;
  return_item_id: string;
  sku_snapshot: string;
  inspection_round: number;
  summary_condition: POSReturnCondition;
  qty_restock_sellable: number;
  qty_quarantine: number;
  qty_damaged: number;
  qty_return_to_supplier: number;
  qty_dispose: number;
  details_snapshot: Array<{
    condition: POSReturnDetailCondition;
    disposition: POSReturnDisposition;
    quantity: number;
    reason_code: string;
    notes: string;
  }>;
  inspected_by_id: string;
  inspected_by_email: string;
  created_at: string;
}

export interface POSReturnItemSerialRef {
  id: string;
  serial_id: string;
  sale_item_serial_id: string;
  serial_number: string;
  condition: POSReturnDetailCondition | '';
  disposition: POSReturnDisposition | '';
}

export interface POSReturnItem {
  id: string;
  sale_item_id: string;
  variant_id: string;
  product_id: string;
  track_serial_numbers?: boolean;
  product_code_snapshot: string;
  product_name_snapshot: string;
  sku_snapshot: string;
  barcode_snapshot: string;
  size_snapshot: string;
  color_snapshot: string;
  original_unit_price: string;
  returned_quantity: number;
  is_inspected: boolean;
  inspection_condition: POSReturnCondition;
  qty_restock_sellable: number;
  qty_quarantine: number;
  qty_damaged: number;
  qty_return_to_supplier: number;
  qty_dispose: number;
  refund_line_amount: string;
  inspection_details: POSReturnItemInspectionDetail[];
  serial_numbers?: string[];
  serials?: POSReturnItemSerialRef[];
}

export interface POSRefund {
  id: string;
  shop_id: string;
  pos_return_id: string;
  original_payment_id: string;
  original_payment_method: POSPaymentMethod;
  refund_method: POSPaymentMethod;
  status: POSRefundStatus;
  amount: string;
  method_override_reason: string;
  external_reference: string;
  payout_notes: string;
  failure_reason: string;
  requested_by_id: string;
  requested_by_email: string;
  approved_by_id: string | null;
  approved_by_email: string | null;
  recorded_by_id: string | null;
  recorded_by_email: string | null;
  confirmed_by_id: string | null;
  confirmed_by_email: string | null;
  approved_at: string | null;
  recorded_at: string | null;
  confirmed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface POSReturn {
  id: string;
  shop_id: string;
  original_sale_id: string;
  original_sale_number: string;
  original_receipt_number: string;
  sale_branch_id: string;
  sale_branch_name: string;
  sale_branch_code: string;
  return_branch_id: string;
  return_branch_name: string;
  return_branch_code: string;
  inventory_operation_id: string | null;
  return_number: string;
  return_receipt_number: string;
  status: POSReturnStatus;
  refund_status: POSReturnRefundStatus;
  currency: string;
  return_subtotal_amount: string;
  approved_refund_amount: string;
  recorded_refund_amount: string;
  settled_refund_amount: string;
  tax_amount: string;
  tax_configured: boolean;
  tax_disclaimer: string;
  restock_total_quantity: number;
  window_override_used: boolean;
  window_override_reason: string;
  reconciliation_required: boolean;
  reconciliation_reason: string;
  customer_id: string | null;
  customer_code: string;
  customer_name: string;
  customer_phone: string;
  return_reason: string;
  notes: string;
  cancellation_reason: string;
  created_by_id: string;
  created_by_email: string;
  inspected_by_id: string | null;
  inspected_by_email: string | null;
  approved_by_id: string | null;
  approved_by_email: string | null;
  completed_by_id: string | null;
  completed_by_email: string | null;
  cancelled_by_id: string | null;
  cancelled_by_email: string | null;
  inspected_at: string | null;
  approved_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
  items: POSReturnItem[];
  refunds: POSRefund[];
  inspection_logs: POSReturnInspectionLog[];
}

export interface POSSaleReturnSoldSerial {
  sale_item_serial_id: string;
  serial_id: string;
  serial_number: string;
  status: string;
  is_returned_or_in_return: boolean;
}

export interface POSSaleReturnEligibilityItem {
  sale_item_id: string;
  variant_id: string;
  track_serial_numbers?: boolean;
  product_code_snapshot: string;
  product_name_snapshot: string;
  sku_snapshot: string;
  barcode_snapshot: string;
  size_snapshot: string;
  color_snapshot: string;
  unit_price: string;
  sold_quantity: number;
  reserved_or_returned_quantity: number;
  remaining_returnable_quantity: number;
  sku_restock_eligible: boolean;
  sold_serials?: POSSaleReturnSoldSerial[];
}

export interface POSSaleReturnEligibilityPayment {
  payment_id: string;
  payment_method: POSPaymentMethod;
  confirmed_amount: string;
  tendered_amount: string;
  committed_refund_amount: string;
  remaining_refundable_amount: string;
  external_reference: string;
}

export interface POSSaleReturnEligibility {
  sale_id: string;
  sale_number: string;
  receipt_number: string;
  sale_branch_id: string;
  sale_branch_name: string;
  requested_branch_id: string;
  same_branch_eligible: boolean;
  completed_at: string | null;
  return_window_days: number;
  eligible_until: string | null;
  is_within_return_window: boolean;
  requires_manager_window_override: boolean;
  customer_id: string | null;
  customer_code: string;
  customer_name: string;
  customer_phone: string;
  total_remaining_returnable_quantity: number;
  items: POSSaleReturnEligibilityItem[];
  payments: POSSaleReturnEligibilityPayment[];
}

export interface POSReturnReceipt {
  document_title: string;
  return_id: string;
  return_number: string;
  return_receipt_number: string;
  original_sale_id: string;
  original_sale_number: string;
  original_receipt_number: string;
  status: POSReturnStatus;
  refund_status: POSReturnRefundStatus;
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
  created_by_email: string;
  approved_by_email: string | null;
  completed_by_email: string | null;
  customer_id: string | null;
  customer_code: string;
  customer_name: string;
  customer_phone: string;
  return_reason: string;
  window_override_used: boolean;
  window_override_reason: string;
  return_subtotal_amount: string;
  approved_refund_amount: string;
  recorded_refund_amount: string;
  settled_refund_amount: string;
  tax_amount: string;
  restock_total_quantity: number;
  items: POSReturnItem[];
  refunds: POSRefund[];
}
