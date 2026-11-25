export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface StockSummaryItem {
  variant_id: string;
  sku: string;
  internal_barcode: string;
  size: string;
  color: string;
  is_active: boolean;
  product_id: string;
  product_name: string;
  product_code: string;
  product_status: 'DRAFT' | 'ACTIVE' | 'ARCHIVED';
  category_id: string | null;
  category_name: string | null;
  on_hand: number;
  reserved: number;
  available: number;
  incoming: number;
}

export type TransferStatus = 'DRAFT' | 'DISPATCHED' | 'RECEIVED' | 'RETURNED' | 'CANCELLED';

export interface BranchTransferItem {
  id: string;
  variant: string;
  sku: string;
  product_name: string;
  size: string;
  color: string;
  quantity: number;
}

export interface BranchTransfer {
  id: string;
  shop: string;
  transfer_number: string;
  source_branch: string;
  source_branch_code: string;
  source_branch_name: string;
  destination_branch: string;
  destination_branch_code: string;
  destination_branch_name: string;
  received_branch: string | null;
  received_branch_code: string | null;
  received_branch_name: string | null;
  status: TransferStatus;
  notes: string;
  recovery_reason: string;
  items: BranchTransferItem[];
  created_by: string;
  dispatched_by: string | null;
  received_by: string | null;
  returned_by: string | null;
  cancelled_by: string | null;
  dispatched_at: string | null;
  received_at: string | null;
  returned_at: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
}

export type MovementType =
  | 'OPENING_STOCK'
  | 'PURCHASE_RECEIPT'
  | 'ADJUSTMENT_IN'
  | 'ADJUSTMENT_OUT'
  | 'TRANSFER_OUT'
  | 'TRANSFER_IN'
  | 'REVERSAL_IN'
  | 'REVERSAL_OUT'
  | 'SALE_DEDUCTION'
  | 'CUSTOMER_RETURN';

export interface StockMovement {
  id: string;
  shop: string;
  operation: string;
  branch: string;
  branch_code: string;
  branch_name: string;
  variant: string;
  sku: string;
  product_id: string;
  product_name: string;
  size: string;
  color: string;
  movement_type: MovementType;
  quantity_delta: number;
  before_on_hand: number;
  after_on_hand: number;
  reversed_movement: string | null;
  reversal_movement_id: string | null;
  reason_code: string;
  reason: string;
  reference_type: string;
  reference_id: string | null;
  reference_code: string;
  actor: string;
  actor_email: string;
  created_at: string;
}
