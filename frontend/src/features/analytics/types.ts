export type ShopCsvReportType =
  | 'sales_daily'
  | 'top_products'
  | 'inventory'
  | 'stock_movements'
  | 'purchasing';

export type MallCsvReportType = 'floors' | 'zones' | 'expiring_leases';

export type PlatformCsvReportType = 'daily_growth' | 'daily_trend' | 'subscriptions_by_plan';

export interface ShopAnalyticsPaymentMethodMetric {
  payment_method: string;
  payment_count?: number;
  sale_count?: number;
  order_count?: number;
  total_amount: string;
}

export interface ShopAnalyticsRefundMethodMetric {
  refund_method: string;
  refund_count: number;
  total_amount: string;
}

export interface ShopAnalyticsFulfillmentMetric {
  fulfillment_type: string;
  order_count: number;
  total_amount: string;
}

export interface ShopAnalyticsDailyPoint {
  date: string;
  pos_sales_count: number;
  pos_sales_amount: string;
  marketplace_orders_count: number;
  marketplace_orders_amount: string;
  gross_sales_amount: string;
  refunds_amount: string;
  net_sales_amount: string;
}

export interface ShopAnalyticsTopProduct {
  variant_id: string;
  product_id: string;
  product_code: string;
  product_name: string;
  category_name: string | null;
  sku: string;
  size: string;
  color: string;
  pos_units_sold: number;
  marketplace_units_sold: number;
  total_units_sold: number;
  pos_revenue_amount: string;
  marketplace_revenue_amount: string;
  total_revenue_amount: string;
}

export interface ShopAnalyticsInventoryItem {
  variant_id: string;
  product_id: string;
  product_code: string;
  product_name: string;
  category_name: string | null;
  sku: string;
  size: string;
  color: string;
  on_hand: number;
  reserved: number;
  available: number;
  stock_state: 'IN_STOCK' | 'LOW_STOCK' | 'OUT_OF_STOCK';
  retail_unit_price: string;
  retail_valuation_amount: string;
  estimated_unit_cost?: string | null;
  cost_valuation_amount?: string | null;
}

export interface ShopAnalyticsMovementTypeMetric {
  movement_type: string;
  movement_count: number;
  inflow_units: number;
  outflow_units: number;
  net_quantity_delta: number;
}

export interface ShopAnalyticsPurchasingStatusMetric {
  status: string;
  po_count: number;
  total_amount: string;
}

export interface ShopAnalyticsResponse {
  shop: {
    id: string;
    name: string;
    code: string;
    status: string;
    currency: string;
  };
  scope: {
    branch_id: string | null;
    branch_name: string | null;
    permitted_branch_count: number;
    can_view_cost_data: boolean;
  };
  period: {
    date_from: string;
    date_to: string;
    span_days: number;
    timezone: string;
  };
  overview: {
    gross_sales_amount: string;
    realized_sales_amount: string;
    total_refunds_amount: string;
    net_sales_amount: string;
    total_transactions_count: number;
    total_units_sold: number;
    pos_share_pct: number;
    marketplace_share_pct: number;
  };
  pos: {
    completed_sales_count: number;
    units_sold: number;
    subtotal_amount: string;
    discount_amount: string;
    tax_amount: string;
    completed_sales_amount: string;
    average_order_value: string;
    cancelled_sales_count: number;
    cancelled_sales_amount: string;
    open_drafts_count: number;
    payment_methods: ShopAnalyticsPaymentMethodMetric[];
    returns: {
      completed_returns_count: number;
      returned_units: number;
      restocked_units: number;
      approved_refund_amount: string;
      settled_refund_amount: string;
      refund_methods: ShopAnalyticsRefundMethodMetric[];
    };
  };
  marketplace: {
    total_orders_count: number;
    non_cancelled_orders_count: number;
    non_cancelled_orders_amount: string;
    delivered_completed_orders_count: number;
    delivered_completed_orders_amount: string;
    open_orders_count: number;
    cancelled_orders_count: number;
    cancelled_orders_amount: string;
    units_sold: number;
    average_order_value: string;
    payment_methods: ShopAnalyticsPaymentMethodMetric[];
    fulfillment_types: ShopAnalyticsFulfillmentMetric[];
    refunds: {
      processed_refunds_count: number;
      processed_refund_amount: string;
      pending_refunds_count: number;
    };
    allocations: {
      allocations_count: number;
      gross_allocated_amount: string;
      platform_fee_amount: string;
      net_seller_amount: string;
      refunded_amount: string;
    } | null;
  };
  daily_sales_trend: ShopAnalyticsDailyPoint[];
  top_products: ShopAnalyticsTopProduct[];
  inventory: {
    low_stock_threshold: number;
    total_tracked_variants: number;
    total_on_hand_units: number;
    total_reserved_units: number;
    total_available_units: number;
    in_stock_variants_count: number;
    low_stock_variants_count: number;
    out_of_stock_variants_count: number;
    retail_valuation_amount: string;
    cost_valuation_amount: string | null;
    costed_variants_count: number | null;
    uncosted_on_hand_units: number | null;
    low_stock_items: ShopAnalyticsInventoryItem[];
  };
  stock_movements: {
    total_movements_count: number;
    total_inflow_units: number;
    total_outflow_units: number;
    net_quantity_delta: number;
    by_type: ShopAnalyticsMovementTypeMetric[];
  };
  purchasing: {
    total_purchase_orders_count: number;
    committed_purchase_orders_count: number;
    committed_spend_amount: string;
    received_purchase_orders_count: number;
    received_po_spend_amount: string;
    cancelled_purchase_orders_count: number;
    receipts_accepted_units: number;
    receipts_accepted_value_amount: string;
    by_status: ShopAnalyticsPurchasingStatusMetric[];
  } | null;
}

export interface MallAnalyticsFloorMetric {
  floor_id: string;
  floor_code: string;
  floor_name: string;
  level_order: number;
  is_active: boolean;
  total_units: number;
  occupied_units: number;
  vacant_units: number;
  maintenance_units: number;
  occupancy_rate_pct: number;
  total_area_sqft: string;
  occupied_area_sqft: string;
}

export interface MallAnalyticsZoneMetric {
  zone_label: string;
  total_units: number;
  occupied_units: number;
  vacant_units: number;
  maintenance_units: number;
  occupancy_rate_pct: number;
  total_area_sqft: string;
  occupied_area_sqft: string;
}

export interface MallAnalyticsExpiringLeaseItem {
  lease_id: string;
  lease_number: string;
  unit_number: string;
  floor_code: string;
  zone_label: string;
  shop_id: string;
  shop_name: string;
  branch_id: string;
  branch_code: string;
  start_date: string | null;
  end_date: string;
  days_remaining: number;
}

export interface MallAnalyticsResponse {
  mall: {
    id: string;
    name: string;
    code: string;
    status: string;
    city: string;
    state: string;
    timezone: string;
  };
  expiring_window: {
    date_from: string;
    date_to: string;
    span_days: number;
  };
  occupancy_overview: {
    total_floors: number;
    active_floors: number;
    total_units: number;
    occupied_units: number;
    vacant_units: number;
    maintenance_units: number;
    unit_occupancy_rate_pct: number;
    total_area_sqft: string;
    occupied_area_sqft: string;
    vacant_area_sqft: string;
    maintenance_area_sqft: string;
    area_occupancy_rate_pct: number;
  };
  lease_pipeline: {
    active_leases_count: number;
    invited_leases_count: number;
    requested_leases_count: number;
    terminated_leases_count: number;
    cancelled_leases_count: number;
    rejected_leases_count: number;
    expired_leases_count: number;
    participating_shops_count: number;
    participating_branches_count: number;
    overdue_active_leases_count: number;
  };
  floor_breakdown: MallAnalyticsFloorMetric[];
  zone_breakdown: MallAnalyticsZoneMetric[];
  expiring_leases: {
    count: number;
    items: MallAnalyticsExpiringLeaseItem[];
  };
}

export interface PlatformAnalyticsPlanMetric {
  plan_id: string;
  plan_code: string;
  plan_name: string;
  is_active: boolean;
  open_subscriptions_count: number;
  active_count: number;
  trialing_count: number;
  past_due_count: number;
  suspended_count: number;
}

export interface PlatformAnalyticsDailyPoint {
  date: string;
  new_organizations: number;
  new_shops: number;
  new_malls: number;
  non_cancelled_orders_count: number;
  non_cancelled_gmv: string;
  processed_refund_amount: string;
}

export interface PlatformAnalyticsResponse {
  period: {
    date_from: string;
    date_to: string;
    span_days: number;
    timezone: string;
  };
  tenant_growth: {
    organizations: {
      total: number;
      active: number;
      inactive: number;
      new_in_period: number;
    };
    shops: {
      total: number;
      active: number;
      pending_setup: number;
      inactive: number;
      suspended: number;
      marketplace_enabled: number;
      new_in_period: number;
    };
    malls: {
      total: number;
      active: number;
      pending_setup: number;
      inactive: number;
      suspended: number;
      active_leases: number;
      new_in_period: number;
    };
  };
  subscriptions: {
    total_plans: number;
    active_plans: number;
    total_subscriptions: number;
    open_subscriptions_count: number;
    unsubscribed_organizations_count: number;
    status_distribution: {
      TRIALING: number;
      ACTIVE: number;
      PAST_DUE: number;
      SUSPENDED: number;
      EXPIRED: number;
      CANCELLED: number;
    };
    plan_distribution: PlatformAnalyticsPlanMetric[];
  };
  marketplace_transactions: {
    orders: {
      total_orders_count: number;
      non_cancelled_orders_count: number;
      non_cancelled_gmv: string;
      delivered_completed_orders_count: number;
      delivered_completed_gmv: string;
      cancelled_orders_count: number;
      cancelled_gmv: string;
      by_payment_method: ShopAnalyticsPaymentMethodMetric[];
    };
    payments: {
      total_payments_count: number;
      captured_payments_count: number;
      captured_amount: string;
      refunded_amount: string;
    };
    refunds: {
      processed_refunds_count: number;
      processed_refund_amount: string;
      pending_refunds_count: number;
    };
    commission_and_allocations: {
      allocations_count: number;
      gross_allocated_amount: string;
      platform_commission_amount: string;
      net_seller_amount: string;
      refunded_allocated_amount: string;
      ledger_net_commission_amount: string;
    };
  };
  daily_trend: PlatformAnalyticsDailyPoint[];
}
