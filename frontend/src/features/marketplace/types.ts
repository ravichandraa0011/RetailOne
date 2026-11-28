export type MarketplaceListingStatus = 'DRAFT' | 'PUBLISHED' | 'PAUSED' | 'ARCHIVED';

export type FulfillmentType = 'DELIVERY' | 'PICKUP';

export type OrderPaymentMethod = 'CASH_ON_DELIVERY' | 'PAY_AT_PICKUP' | 'ONLINE_PREPAID';

export type OrderPaymentStatus =
  | 'UNPAID'
  | 'PAYMENT_PENDING'
  | 'AUTHORIZED'
  | 'PAID'
  | 'FAILED'
  | 'PARTIALLY_REFUNDED'
  | 'REFUNDED';

export type PaymentProviderType = 'SANDBOX_MOCK' | 'RAZORPAY_ROUTE';

export type SellerKYCStatus =
  | 'NOT_STARTED'
  | 'PENDING_KYC'
  | 'ACTIVE'
  | 'NEEDS_CLARIFICATION'
  | 'SUSPENDED';

export type ShopOrderStatus =
  | 'PLACED'
  | 'CONFIRMED'
  | 'PACKED'
  | 'READY_FOR_PICKUP'
  | 'DISPATCHED'
  | 'DELIVERED'
  | 'COMPLETED'
  | 'CANCELLED_BY_BUYER'
  | 'CANCELLED_BY_SELLER';

export type MarketplaceOrderStatus =
  | 'PLACED'
  | 'IN_PROGRESS'
  | 'PARTIALLY_CANCELLED'
  | 'PARTIALLY_COMPLETED'
  | 'COMPLETED'
  | 'CANCELLED';

export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface PublicShopSummary {
  id: string;
  name: string;
  slug: string;
  code: string;
  shop_type: string;
  description: string;
  currency: string;
  public_tagline: string;
  accepts_delivery: boolean;
  accepts_pickup: boolean;
  accepts_cod: boolean;
  accepts_pay_at_pickup: boolean;
  accepts_online_payment: boolean;
  fulfillment_branch_name: string | null;
}

export interface MarketplaceVariantOffer {
  id: string;
  variant_id: string;
  sku: string;
  size: string;
  color: string;
  is_active: boolean;
  is_listed: boolean;
  marketplace_price: string | null;
  variant_price_override: string | null;
  effective_price: string | null;
  max_qty_per_order: number;
  available_qty: number;
  in_stock: boolean;
  on_hand?: number;
  reserved?: number;
}

export interface MarketplaceListingImage {
  id: string;
  url: string;
  alt_text: string;
  photo_type?: 'FRONT' | 'BACK' | 'SIDE' | 'DETAIL' | 'OTHER';
  variant_id?: string | null;
  is_primary: boolean;
  display_order: number;
}

export interface MarketplaceListing {
  id: string;
  shop_id: string;
  shop_name: string;
  shop_slug: string;
  shop_currency: string;
  product_id: string;
  product_code: string;
  product_name: string;
  product_status: string;
  brand: string;
  category_name: string | null;
  gender_audience: string;
  fabric: string;
  fit: string;
  title: string;
  title_override: string;
  description: string;
  description_override: string;
  base_price: string | null;
  min_price: string | null;
  max_price: string | null;
  total_available_qty: number;
  in_stock: boolean;
  primary_image_url: string | null;
  images: MarketplaceListingImage[];
  status: MarketplaceListingStatus;
  featured_rank: number;
  published_at: string | null;
  accepts_delivery: boolean;
  accepts_pickup: boolean;
  accepts_cod: boolean;
  accepts_pay_at_pickup: boolean;
  accepts_online_payment: boolean;
  fulfillment_branch_id?: string | null;
  is_marketplace_enabled?: boolean;
  variant_offers: MarketplaceVariantOffer[];
  created_at: string;
  updated_at: string;
}

export interface ShopMarketplaceSettings {
  shop: string;
  is_marketplace_enabled: boolean;
  default_fulfillment_branch: string | null;
  default_fulfillment_branch_name: string | null;
  default_fulfillment_branch_code: string | null;
  default_fulfillment_branch_status: string | null;
  accepts_delivery: boolean;
  accepts_pickup: boolean;
  accepts_cod: boolean;
  accepts_pay_at_pickup: boolean;
  accepts_online_payment: boolean;
  public_tagline: string;
  updated_at: string;
}

export interface CartGroupItem {
  id: string;
  listing_id: string;
  listing_variant_id: string;
  variant_id: string;
  product_name: string;
  sku: string;
  size: string;
  color: string;
  quantity: number;
  unit_price: string | null;
  line_total: string | null;
  available_qty: number;
  max_qty_per_order: number;
  is_available: boolean;
  unavailable_reason: string | null;
}

export interface CartShopGroup {
  shop_id: string;
  shop_name: string;
  shop_slug: string;
  currency: string;
  accepts_delivery: boolean;
  accepts_pickup: boolean;
  accepts_cod: boolean;
  accepts_pay_at_pickup: boolean;
  accepts_online_payment: boolean;
  fulfillment_branch_name: string | null;
  shop_subtotal: string;
  items: CartGroupItem[];
}

export interface MarketplaceCart {
  id: string | null;
  groups: CartShopGroup[];
  subtotal_amount: string;
  total_amount: string;
  shipping_fee: string;
  item_count: number;
  has_unavailable_items: boolean;
}

export interface ShippingAddressSnapshot {
  recipient_name: string;
  phone: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
}

export interface ShopOrderItemSerialRef {
  id: string;
  serial_number: string;
}

export interface ShopOrderItem {
  id: string;
  listing_variant_id: string;
  variant_id: string;
  allocated_branch_id: string;
  track_serial_numbers?: boolean;
  product_name: string;
  sku: string;
  size: string;
  color: string;
  unit_price: string;
  quantity: number;
  reserved_quantity: number;
  line_total: string;
  serial_numbers?: string[];
  serials?: ShopOrderItemSerialRef[];
}

export type ShopOrderReturnStatus = 'REQUESTED' | 'INSPECTED' | 'COMPLETED' | 'CANCELLED';
export type OrderReturnDisposition = 'RESTOCK_SELLABLE' | 'DAMAGED_UNSELLABLE' | 'QUARANTINE_REVIEW';

export interface ShopOrderReturnItemSerial {
  id: string;
  serial_id: string;
  shop_order_item_serial_id: string;
  serial_number: string;
  disposition: OrderReturnDisposition | '';
  notes: string;
}

export interface ShopOrderReturnItem {
  id: string;
  shop_order_item_id: string;
  variant_id: string;
  track_serial_numbers?: boolean;
  product_name: string;
  sku: string;
  quantity: number;
  qty_restock: number;
  qty_damaged: number;
  qty_quarantine: number;
  notes: string;
  serial_numbers?: string[];
  serials?: ShopOrderReturnItemSerial[];
}

export interface ShopOrderReturn {
  id: string;
  shop_id: string;
  shop_order_id: string;
  shop_order_number: string;
  marketplace_order_id: string;
  return_branch_id: string;
  return_branch_code: string;
  inventory_operation_id: string | null;
  return_number: string;
  status: ShopOrderReturnStatus;
  reason: string;
  notes: string;
  inspection_notes: string;
  inspected_by_email: string | null;
  completed_by_email: string | null;
  inspected_at: string | null;
  completed_at: string | null;
  created_at: string;
  items: ShopOrderReturnItem[];
}

export interface OrderStatusEvent {
  id: string;
  from_status: string;
  to_status: string;
  actor_id: string | null;
  actor_email: string | null;
  actor_role: 'BUYER' | 'SELLER' | 'SYSTEM';
  reason: string;
  created_at: string;
}

export interface ShopOrder {
  id: string;
  marketplace_order_id: string;
  marketplace_order_number: string;
  shop_id: string;
  shop_name: string;
  fulfillment_branch_id: string;
  branch_name: string;
  branch_code: string;
  pickup_address_snapshot: string;
  order_number: string;
  fulfillment_type: FulfillmentType;
  payment_method: OrderPaymentMethod;
  payment_status: OrderPaymentStatus;
  status: ShopOrderStatus;
  currency: string;
  subtotal_amount: string;
  total_amount: string;
  buyer_name: string;
  buyer_email: string;
  buyer_phone: string;
  shipping_address: ShippingAddressSnapshot | null;
  buyer_notes: string;
  seller_notes: string;
  cancellation_reason: string;
  can_buyer_cancel: boolean;
  can_buyer_return?: boolean;
  items: ShopOrderItem[];
  returns?: ShopOrderReturn[];
  status_history: OrderStatusEvent[];
  confirmed_at: string | null;
  packed_at: string | null;
  ready_for_pickup_at: string | null;
  dispatched_at: string | null;
  delivered_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MarketplaceOrder {
  id: string;
  order_number: string;
  buyer_id: string;
  status: MarketplaceOrderStatus;
  payment_method_summary: 'CASH_ON_DELIVERY' | 'PAY_AT_PICKUP' | 'ONLINE_PREPAID' | 'MIXED';
  payment_status: OrderPaymentStatus;
  currency: string;
  subtotal_amount: string;
  total_amount: string;
  shipping_fee: string;
  buyer_name: string;
  buyer_email: string;
  buyer_phone: string;
  shipping_address: ShippingAddressSnapshot | null;
  buyer_notes: string;
  shop_orders: ShopOrder[];
  placed_at: string;
  completed_at: string | null;
  cancelled_at: string | null;
  updated_at: string;
}

export interface PaymentAttempt {
  id: string;
  attempt_number: number;
  provider_order_id: string;
  provider_payment_id: string;
  amount_paise: number;
  status: string;
  failure_code: string;
  failure_reason: string;
  created_at: string;
}

export interface ShopPaymentAllocation {
  id: string;
  shop_id: string;
  shop_name: string;
  marketplace_payment_id?: string;
  payment_number?: string;
  provider?: PaymentProviderType;
  shop_order_id: string;
  shop_order_number: string;
  gross_amount: string;
  commission_bps_applied: number;
  platform_fee_amount: string;
  tcs_amount: string;
  tax_configured: boolean;
  net_seller_amount: string;
  refunded_amount: string;
  status: string;
  allocated_at: string | null;
  created_at?: string;
}

export interface MarketplacePayment {
  id: string;
  payment_number: string;
  marketplace_order_id: string;
  marketplace_order_number: string;
  buyer_id: string;
  provider: PaymentProviderType;
  currency: string;
  amount: string;
  amount_paise: number;
  captured_amount: string;
  refunded_amount: string;
  status: string;
  provider_order_id: string;
  provider_payment_id: string;
  verified_via: string;
  verified_at: string | null;
  failure_reason: string;
  attempts: PaymentAttempt[];
  allocations: ShopPaymentAllocation[];
  created_at: string;
  updated_at: string;
}

export interface MarketplaceRefund {
  id: string;
  refund_number: string;
  marketplace_payment_id: string;
  marketplace_order_id: string;
  shop_order_id: string;
  shop_order_number: string;
  shop_id: string;
  shop_name: string;
  provider: PaymentProviderType;
  amount: string;
  currency: string;
  status: 'REQUESTED' | 'APPROVED' | 'INITIATED' | 'PROCESSED' | 'FAILED' | 'CANCELLED';
  provider_refund_id: string;
  reason: string;
  failure_reason: string;
  requested_by_email: string;
  approved_by_email: string | null;
  executed_by_email: string | null;
  approved_at: string | null;
  initiated_at: string | null;
  processed_at: string | null;
  created_at: string;
}

export interface SellerSettlementItem {
  id: string;
  shop_allocation_id: string;
  shop_order_number: string;
  gross_amount: string;
  platform_fee_amount: string;
  refund_offset_amount: string;
  net_amount: string;
}

export interface SellerSettlement {
  id: string;
  settlement_number: string;
  shop_id: string;
  shop_name: string;
  provider: PaymentProviderType;
  provider_settlement_id: string;
  utr_reference: string;
  currency: string;
  gross_amount: string;
  commission_deducted: string;
  refund_clawback_deducted: string;
  net_payout_amount: string;
  status: string;
  settled_at: string | null;
  created_at: string;
  items: SellerSettlementItem[];
}

export interface SellerMerchantProfile {
  id?: string;
  shop_id: string;
  shop_name: string;
  provider: PaymentProviderType;
  provider_account_id: string;
  kyc_status: SellerKYCStatus;
  bank_account_last4: string;
  settlements_enabled: boolean;
  live_payments_eligible: boolean;
  sandbox_payments_eligible: boolean;
  updated_at?: string;
}

export interface LedgerEntry {
  id: string;
  transaction_id: string;
  reference_type: string;
  reference_id: string;
  description: string;
  shop_id: string | null;
  account_code: string;
  direction: 'DEBIT' | 'CREDIT';
  amount: string;
  currency: string;
  created_at: string;
}
