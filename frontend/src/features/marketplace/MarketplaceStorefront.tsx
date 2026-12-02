import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  Building2,
  CheckCircle2,
  CreditCard,
  Hash,
  Loader2,
  MapPin,
  Minus,
  Package,
  Plus,
  RotateCcw,
  Search,
  ShoppingBag,
  ShoppingCart,
  Store,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { useAuthStore } from '../auth/useAuthStore';
import {
  FulfillmentType,
  MarketplaceListing,
  MarketplaceOrder,
  MarketplacePayment,
  OrderPaymentMethod,
  PaginatedResponse,
  PublicShopSummary,
  ShopOrder,
} from './types';
import { PublicMallDetail, PublicMallSummary } from '../mall/types';
import { MarketplaceNavIntent } from '../notifications/types';
import { PaginationBar } from '../../components/PaginationBar';
import { useCartStore } from './useCartStore';

interface MarketplaceStorefrontProps {
  onRequireAuth: () => void;
  navIntent?: MarketplaceNavIntent | null;
  onConsumeNavIntent?: () => void;
}

const MKT_PHOTO_TYPE_LABEL: Record<string, string> = {
  FRONT: 'Front',
  BACK: 'Back',
  SIDE: 'Side',
  DETAIL: 'Detail',
  OTHER: 'Other',
};

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `mkt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
};

const extractErr = (err: unknown, fallback: string): string => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const MarketplaceStorefront: React.FC<MarketplaceStorefrontProps> = ({
  onRequireAuth,
  navIntent = null,
  onConsumeNavIntent,
}) => {
  const { user, isAuthenticated } = useAuthStore();
  const { cart, fetchCart, addItem, updateItemQuantity, clearCart } = useCartStore();

  const [view, setView] = useState<'browse' | 'malls' | 'cart' | 'orders'>('browse');
  const [shops, setShops] = useState<PublicShopSummary[]>([]);
  const [malls, setMalls] = useState<PublicMallSummary[]>([]);
  const [selectedMallDetail, setSelectedMallDetail] = useState<PublicMallDetail | null>(null);
  const [listings, setListings] = useState<MarketplaceListing[]>([]);
  const [listingsPage, setListingsPage] = useState(1);
  const [listingsCount, setListingsCount] = useState(0);
  const [orders, setOrders] = useState<MarketplaceOrder[]>([]);
  const [ordersPage, setOrdersPage] = useState(1);
  const [ordersCount, setOrdersCount] = useState(0);
  const [selectedListing, setSelectedListing] = useState<MarketplaceListing | null>(null);
  const [selectedVariantId, setSelectedVariantId] = useState<string>('');
  const [selectedModalImageId, setSelectedModalImageId] = useState<string>('');
  const [addQty, setAddQty] = useState<number>(1);

  const [search, setSearch] = useState('');
  const [selectedShopSlug, setSelectedShopSlug] = useState('');
  const [selectedMallSlug, setSelectedMallSlug] = useState('');
  const [inStockOnly, setInStockOnly] = useState(false);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [returnTarget, setReturnTarget] = useState<{
    marketplaceOrderId: string;
    shopOrder: ShopOrder;
  } | null>(null);
  const [returnReason, setReturnReason] = useState('');
  const [returnNotes, setReturnNotes] = useState('');
  const [returnQuantities, setReturnQuantities] = useState<Record<string, number>>({});
  const [returnSelectedSerialIds, setReturnSelectedSerialIds] = useState<Record<string, string[]>>({});

  // Per-shop fulfillment selection in cart checkout
  const [shopChoices, setShopChoices] = useState<
    Record<string, { fulfillment_type: FulfillmentType; payment_method: OrderPaymentMethod; notes: string }>
  >({});
  const [buyerPhone, setBuyerPhone] = useState(user?.phone_number || '');
  const [buyerNotes, setBuyerNotes] = useState('');
  const [recipientName, setRecipientName] = useState(
    `${user?.first_name || ''} ${user?.last_name || ''}`.trim()
  );
  const [shippingPhone, setShippingPhone] = useState(user?.phone_number || '');
  const [addressLine1, setAddressLine1] = useState('');
  const [addressLine2, setAddressLine2] = useState('');
  const [city, setCity] = useState('');
  const [stateName, setStateName] = useState('');
  const [postalCode, setPostalCode] = useState('');
  const [checkoutIdemKey, setCheckoutIdemKey] = useState<string>(() => makeIdempotencyKey());
  const [lastPlacedOrder, setLastPlacedOrder] = useState<MarketplaceOrder | null>(null);
  const [activePaymentOrder, setActivePaymentOrder] = useState<MarketplaceOrder | null>(null);
  const [activePaymentSession, setActivePaymentSession] = useState<MarketplacePayment | null>(null);

  const loadDiscovery = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const prodParams: Record<string, string | number> = { page: listingsPage };
      if (search.trim()) prodParams.q = search.trim();
      if (selectedShopSlug) prodParams.shop_slug = selectedShopSlug;
      if (selectedMallSlug) prodParams.mall_slug = selectedMallSlug;
      if (inStockOnly) prodParams.in_stock_only = 'true';

      const shopParams: Record<string, string> = {};
      if (selectedMallSlug) shopParams.mall_slug = selectedMallSlug;

      const [shopsRes, prodRes, mallsRes] = await Promise.all([
        apiClient.get<PaginatedResponse<PublicShopSummary>>('/api/v1/marketplace/shops/', { params: shopParams }),
        apiClient.get<PaginatedResponse<MarketplaceListing>>('/api/v1/marketplace/products/', { params: prodParams }),
        apiClient.get<PaginatedResponse<PublicMallSummary>>('/api/v1/marketplace/malls/'),
      ]);
      setShops(shopsRes.data.results || []);
      setListings(prodRes.data.results || []);
      setListingsCount(prodRes.data.count || 0);
      setMalls(mallsRes.data.results || []);
    } catch (err) {
      setError(extractErr(err, 'Failed to load marketplace catalog.'));
    } finally {
      setLoading(false);
    }
  }, [search, selectedShopSlug, selectedMallSlug, inStockOnly, listingsPage]);

  useEffect(() => {
    setListingsPage(1);
  }, [search, selectedShopSlug, selectedMallSlug, inStockOnly]);

  const loadMallDirectoryDetail = async (mallSlug: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<PublicMallDetail>(`/api/v1/marketplace/malls/${mallSlug}/`);
      setSelectedMallDetail(res.data);
    } catch (err) {
      setError(extractErr(err, 'Failed to load mall directory details.'));
    } finally {
      setLoading(false);
    }
  };

  const loadBuyerOrders = useCallback(async () => {
    if (!isAuthenticated) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<PaginatedResponse<MarketplaceOrder>>('/api/v1/marketplace/orders/', {
        params: { page: ordersPage },
      });
      setOrders(res.data.results || []);
      setOrdersCount(res.data.count || 0);
    } catch (err) {
      setError(extractErr(err, 'Failed to load your orders.'));
    } finally {
      setLoading(false);
    }
  }, [isAuthenticated, ordersPage]);

  useEffect(() => {
    loadDiscovery();
  }, [loadDiscovery]);

  useEffect(() => {
    if (isAuthenticated && view === 'orders') {
      void loadBuyerOrders();
    }
  }, [isAuthenticated, view, loadBuyerOrders]);

  useEffect(() => {
    if (isAuthenticated) {
      fetchCart().catch(() => {});
      if (user?.phone_number) {
        const phoneVal = user.phone_number;
        setBuyerPhone((prev) => prev || phoneVal);
        setShippingPhone((prev) => prev || phoneVal);
      }
      const fullName = `${user?.first_name || ''} ${user?.last_name || ''}`.trim();
      if (fullName) {
        setRecipientName((prev) => prev || fullName);
      }
    }
  }, [isAuthenticated, user, fetchCart]);

  useEffect(() => {
    if (!isAuthenticated || navIntent?.view !== 'orders') return;
    setSelectedMallDetail(null);
    setView('orders');
    void loadBuyerOrders();
    onConsumeNavIntent?.();
  }, [isAuthenticated, navIntent, loadBuyerOrders, onConsumeNavIntent]);

  // Synchronize default per-shop fulfillment choice when cart groups update
  useEffect(() => {
    setShopChoices((prev) => {
      const next = { ...prev };
      for (const g of cart.groups) {
        if (!next[g.shop_id]) {
          const defaultDelivery = g.accepts_delivery && g.accepts_cod;
          next[g.shop_id] = defaultDelivery
            ? { fulfillment_type: 'DELIVERY', payment_method: 'CASH_ON_DELIVERY', notes: '' }
            : { fulfillment_type: 'PICKUP', payment_method: 'PAY_AT_PICKUP', notes: '' };
        }
      }
      return next;
    });
  }, [cart.groups]);

  const openListingDetail = (lst: MarketplaceListing) => {
    setSelectedListing(lst);
    const firstValid = lst.variant_offers.find((v) => v.is_listed && v.is_active && v.in_stock) || lst.variant_offers[0];
    setSelectedVariantId(firstValid?.id || '');
    const variantImage = firstValid
      ? lst.images.find((im) => im.variant_id === firstValid.variant_id)
      : undefined;
    const initialImage = variantImage || lst.images.find((im) => im.is_primary) || lst.images[0];
    setSelectedModalImageId(initialImage?.id || '');
    setAddQty(1);
    setError(null);
  };

  const handleAddToCart = async () => {
    if (!isAuthenticated) {
      onRequireAuth();
      return;
    }
    if (!selectedVariantId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await addItem(selectedVariantId, addQty);
      setCheckoutIdemKey(makeIdempotencyKey());
      setSelectedListing(null);
      setNotice('Added to marketplace cart.');
    } catch (err) {
      setError(extractErr(err, 'Could not add item to cart.'));
    } finally {
      setBusy(false);
    }
  };

  const requiresDeliveryAddress = cart.groups.some(
    (g) => shopChoices[g.shop_id]?.fulfillment_type === 'DELIVERY'
  );

  const handleCheckout = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isAuthenticated) {
      onRequireAuth();
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const shopFulfillments = cart.groups.map((g) => {
        const ch = shopChoices[g.shop_id] || {
          fulfillment_type: 'DELIVERY' as FulfillmentType,
          payment_method: 'CASH_ON_DELIVERY' as OrderPaymentMethod,
          notes: '',
        };
        return {
          shop_id: g.shop_id,
          fulfillment_type: ch.fulfillment_type,
          payment_method: ch.payment_method,
          notes: ch.notes,
        };
      });

      const snapshotItems = cart.groups.flatMap((g) =>
        g.items.map((it) => ({
          listing_variant_id: it.listing_variant_id,
          quantity: it.quantity,
        }))
      );

      const res = await apiClient.post<MarketplaceOrder>(
        '/api/v1/marketplace/checkout/',
        {
          buyer_name: `${user?.first_name || ''} ${user?.last_name || ''}`.trim() || user?.email || '',
          buyer_phone: buyerPhone,
          buyer_notes: buyerNotes,
          shop_fulfillments: shopFulfillments,
          shipping_address: requiresDeliveryAddress
            ? {
                recipient_name: recipientName,
                phone: shippingPhone,
                address_line1: addressLine1,
                address_line2: addressLine2,
                city,
                state: stateName,
                postal_code: postalCode,
                country: 'India',
              }
            : {},
          items: snapshotItems,
          expected_total: cart.total_amount,
        },
        { headers: { 'Idempotency-Key': checkoutIdemKey } }
      );

      setLastPlacedOrder(res.data);
      setCheckoutIdemKey(makeIdempotencyKey());
      await fetchCart();
      await loadBuyerOrders();
      await loadDiscovery();
      setView('orders');
      if (res.data.payment_method_summary === 'ONLINE_PREPAID') {
        try {
          const payRes = await apiClient.post<MarketplacePayment>(
            `/api/v1/marketplace/orders/${res.data.id}/payments/initiate/`,
            { provider: 'SANDBOX_MOCK' },
            { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
          );
          setActivePaymentOrder(res.data);
          setActivePaymentSession(payRes.data);
          setNotice(
            `Order ${res.data.order_number} placed in PAYMENT_PENDING state. Complete sandbox payment below.`
          );
        } catch (payErr) {
          setNotice(`Order ${res.data.order_number} placed. Click Pay Now to initiate online payment.`);
          setError(extractErr(payErr, 'Could not auto-initiate payment session.'));
        }
      } else {
        setNotice(`Order ${res.data.order_number} placed across ${res.data.shop_orders.length} shop(s).`);
      }
    } catch (err) {
      setError(extractErr(err, 'Checkout failed. Review stock and fulfillment inputs.'));
    } finally {
      setBusy(false);
    }
  };

  const handleOpenOnlinePayment = async (ord: MarketplaceOrder, retry = false) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const endpoint = retry
        ? `/api/v1/marketplace/orders/${ord.id}/payments/retry/`
        : `/api/v1/marketplace/orders/${ord.id}/payments/initiate/`;
      const res = await apiClient.post<MarketplacePayment>(
        endpoint,
        { provider: 'SANDBOX_MOCK' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setActivePaymentOrder(ord);
      setActivePaymentSession(res.data);
    } catch (err) {
      setError(extractErr(err, 'Could not initiate online payment session.'));
    } finally {
      setBusy(false);
    }
  };

  const handleSandboxPaymentSimulate = async (outcome: 'SUCCESS' | 'FAILED') => {
    if (!activePaymentOrder || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<MarketplacePayment>(
        `/api/v1/marketplace/orders/${activePaymentOrder.id}/payments/sandbox-simulate/`,
        { outcome },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setActivePaymentSession(res.data);
      if (outcome === 'SUCCESS') {
        setNotice(`Payment ${res.data.payment_number} captured via SANDBOX_MOCK callback verification.`);
        setActivePaymentOrder(null);
      }
      await loadBuyerOrders();
    } catch (err) {
      await loadBuyerOrders();
      setError(extractErr(err, outcome === 'FAILED' ? 'Payment marked FAILED (sandbox simulation).' : 'Payment verification failed.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCancelUnpaidPayment = async (mktOrderId: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/marketplace/orders/${mktOrderId}/payments/cancel/`,
        { reason: 'Buyer cancelled unpaid online payment session' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setActivePaymentOrder(null);
      setActivePaymentSession(null);
      await loadBuyerOrders();
      await loadDiscovery();
      setNotice('Unpaid online order cancelled and reserved stock released.');
    } catch (err) {
      setError(extractErr(err, 'Could not cancel unpaid payment.'));
    } finally {
      setBusy(false);
    }
  };

  const handleRequestRefund = async (mktOrderId: string, shopOrderId: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<{ refund_number: string }>(
        `/api/v1/marketplace/orders/${mktOrderId}/refunds/`,
        { shop_order_id: shopOrderId, reason: 'Buyer requested refund for cancelled prepaid order' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice(`Refund request ${res.data.refund_number} submitted for shop manager approval.`);
      await loadBuyerOrders();
    } catch (err) {
      setError(extractErr(err, 'Could not request refund.'));
    } finally {
      setBusy(false);
    }
  };

  const handleBuyerCancelShopOrder = async (mktOrderId: string, shopOrderId?: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const url = shopOrderId
        ? `/api/v1/marketplace/orders/${mktOrderId}/shop-orders/${shopOrderId}/cancel/`
        : `/api/v1/marketplace/orders/${mktOrderId}/cancel/`;
      await apiClient.post(
        url,
        { reason: 'Cancelled by buyer from order portal' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await loadBuyerOrders();
      await loadDiscovery();
      setNotice('Order cancellation applied and stock reservation released.');
    } catch (err) {
      setError(extractErr(err, 'Failed to cancel order.'));
    } finally {
      setBusy(false);
    }
  };

  const getActiveReturnedQtyMap = (so: ShopOrder): Record<string, number> => {
    const counts: Record<string, number> = {};
    for (const ret of so.returns || []) {
      if (ret.status === 'CANCELLED') continue;
      for (const ri of ret.items || []) {
        counts[ri.shop_order_item_id] = (counts[ri.shop_order_item_id] || 0) + ri.quantity;
      }
    }
    return counts;
  };

  const getActiveReturnedSerialIdSet = (so: ShopOrder): Set<string> => {
    const used = new Set<string>();
    for (const ret of so.returns || []) {
      if (ret.status === 'CANCELLED') continue;
      for (const ri of ret.items || []) {
        for (const rs of ri.serials || []) {
          used.add(rs.serial_id);
        }
      }
    }
    return used;
  };

  const openBuyerReturnModal = (marketplaceOrderId: string, so: ShopOrder) => {
    const returnedQty = getActiveReturnedQtyMap(so);
    const returnedSerialIds = getActiveReturnedSerialIdSet(so);
    const initQty: Record<string, number> = {};
    const initSerials: Record<string, string[]> = {};
    const eligibleItems = so.items.filter((it) => {
      const remaining = it.quantity - (returnedQty[it.id] || 0);
      return remaining > 0;
    });

    for (const it of so.items) {
      const remaining = Math.max(0, it.quantity - (returnedQty[it.id] || 0));
      if (it.track_serial_numbers && it.serials && it.serials.length > 0) {
        const availableSerials = it.serials.filter((s) => !returnedSerialIds.has(s.id));
        if (eligibleItems.length === 1 && availableSerials.length > 0) {
          initSerials[it.id] = [availableSerials[0].id];
          initQty[it.id] = 1;
        } else {
          initSerials[it.id] = [];
          initQty[it.id] = 0;
        }
      } else {
        initSerials[it.id] = [];
        initQty[it.id] = eligibleItems.length === 1 && remaining > 0 ? remaining : 0;
      }
    }

    setReturnTarget({ marketplaceOrderId, shopOrder: so });
    setReturnReason('');
    setReturnNotes('');
    setReturnQuantities(initQty);
    setReturnSelectedSerialIds(initSerials);
  };

  const handleToggleReturnSerial = (itemId: string, serialId: string) => {
    setReturnSelectedSerialIds((prev) => {
      const current = prev[itemId] || [];
      const next = current.includes(serialId)
        ? current.filter((id) => id !== serialId)
        : [...current, serialId];
      setReturnQuantities((qPrev) => ({ ...qPrev, [itemId]: next.length }));
      return { ...prev, [itemId]: next };
    });
  };

  const handleSubmitBuyerReturn = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!returnTarget) return;
    const { marketplaceOrderId, shopOrder } = returnTarget;
    if (!returnReason.trim()) {
      setError('Please enter a return reason.');
      return;
    }

    const itemsPayload: Array<{
      shop_order_item_id: string;
      quantity: number;
      serial_ids?: string[];
    }> = [];

    for (const it of shopOrder.items) {
      if (it.track_serial_numbers && it.serials && it.serials.length > 0) {
        const selectedIds = returnSelectedSerialIds[it.id] || [];
        if (selectedIds.length > 0) {
          itemsPayload.push({
            shop_order_item_id: it.id,
            quantity: selectedIds.length,
            serial_ids: selectedIds,
          });
        }
      } else {
        const qty = returnQuantities[it.id] || 0;
        if (qty > 0) {
          itemsPayload.push({
            shop_order_item_id: it.id,
            quantity: qty,
          });
        }
      }
    }

    if (itemsPayload.length === 0) {
      setError('Select at least one item or serial number to return.');
      return;
    }

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/marketplace/orders/${marketplaceOrderId}/shop-orders/${shopOrder.id}/returns/`,
        {
          reason: returnReason.trim(),
          notes: returnNotes.trim(),
          items: itemsPayload,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setReturnTarget(null);
      await loadBuyerOrders();
      setNotice(`Return request submitted for shop order ${shopOrder.order_number}.`);
    } catch (err) {
      setError(extractErr(err, 'Failed to submit return request.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Sub-navigation */}
      <div className="r1-surface p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-bold tracking-tight text-ink-900">RetailOne Marketplace</h2>
            <span className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider rounded-full bg-brand-50 text-brand-800 border border-brand-200">
              Multi-Vendor
            </span>
          </div>
          <p className="text-xs text-ink-500 mt-0.5">
            Discover independent apparel brands · Multi-shop cart · COD, Store Pickup &amp; Online Payment
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 bg-stone-100/90 p-1 rounded-xl border border-stone-200/80">
          <button
            type="button"
            onClick={() => setView('browse')}
            className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-all ${
              view === 'browse'
                ? 'bg-white text-ink-900 shadow-card'
                : 'text-ink-500 hover:text-ink-900'
            }`}
          >
            Browse Catalog
          </button>
          <button
            type="button"
            onClick={() => {
              setSelectedMallDetail(null);
              setView('malls');
            }}
            className={`inline-flex items-center px-3 py-1.5 text-xs font-semibold rounded-lg transition-all ${
              view === 'malls'
                ? 'bg-white text-ink-900 shadow-card'
                : 'text-ink-500 hover:text-ink-900'
            }`}
          >
            <Building2 className="w-3.5 h-3.5 mr-1.5" />
            Mall Directory ({malls.length})
          </button>
          <button
            type="button"
            onClick={() => {
              if (!isAuthenticated) {
                onRequireAuth();
                return;
              }
              fetchCart();
              setView('cart');
            }}
            className={`inline-flex items-center px-3 py-1.5 text-xs font-semibold rounded-lg transition-all ${
              view === 'cart'
                ? 'bg-brand-600 text-white shadow-sm'
                : 'text-ink-700 hover:bg-white/70'
            }`}
          >
            <ShoppingCart className="w-3.5 h-3.5 mr-1.5" />
            Cart ({cart.item_count})
          </button>
          <button
            type="button"
            onClick={() => {
              if (!isAuthenticated) {
                onRequireAuth();
                return;
              }
              loadBuyerOrders();
              setView('orders');
            }}
            className={`inline-flex items-center px-3 py-1.5 text-xs font-semibold rounded-lg transition-all ${
              view === 'orders'
                ? 'bg-white text-ink-900 shadow-card'
                : 'text-ink-500 hover:text-ink-900'
            }`}
          >
            <Package className="w-3.5 h-3.5 mr-1.5" />
            My Orders
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg flex items-center">
          <AlertCircle className="w-4 h-4 mr-2 shrink-0" />
          {error}
        </div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg flex items-center">
          <CheckCircle2 className="w-4 h-4 mr-2 shrink-0" />
          {notice}
        </div>
      )}

      {/* BROWSE */}
      {view === 'browse' && (
        <div className="space-y-5">
          <div className="bg-white border border-gray-200 rounded-xl p-4 flex flex-wrap items-center gap-3">
            <div className="relative flex-1 min-w-[220px]">
              <Search className="w-4 h-4 text-gray-400 absolute left-3 top-2.5" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && loadDiscovery()}
                placeholder="Search garments, brands, shops..."
                className="w-full pl-9 pr-3 py-2 border border-gray-300 rounded-lg text-sm"
              />
            </div>
            <select
              value={selectedMallSlug}
              onChange={(e) => {
                setSelectedMallSlug(e.target.value);
                setSelectedShopSlug('');
              }}
              className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            >
              <option value="">All Malls ({malls.length})</option>
              {malls.map((m) => (
                <option key={m.slug} value={m.slug}>
                  {m.name} {m.city ? `(${m.city})` : ''}
                </option>
              ))}
            </select>
            <select
              value={selectedShopSlug}
              onChange={(e) => setSelectedShopSlug(e.target.value)}
              className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            >
              <option value="">All Marketplace Shops ({shops.length})</option>
              {shops.map((s) => (
                <option key={s.id} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
            <label className="inline-flex items-center space-x-2 text-sm text-gray-700">
              <input
                type="checkbox"
                checked={inStockOnly}
                onChange={(e) => setInStockOnly(e.target.checked)}
              />
              <span>In stock only</span>
            </label>
            <button
              type="button"
              onClick={loadDiscovery}
              className="px-4 py-2 bg-brand-600 text-white text-sm font-medium rounded-lg hover:bg-brand-700"
            >
              Search
            </button>
          </div>

          {loading ? (
            <div className="flex items-center justify-center py-12 text-gray-500 text-sm">
              <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading storefront products...
            </div>
          ) : listings.length === 0 ? (
            <div className="p-10 text-center bg-white border border-dashed border-gray-300 rounded-xl text-gray-500 text-sm">
              No published marketplace products found matching your filters.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
              {listings.map((lst) => (
                <div
                  key={lst.id}
                  onClick={() => openListingDetail(lst)}
                  className="group r1-surface-interactive overflow-hidden cursor-pointer flex flex-col"
                >
                  <div className="aspect-[4/3] bg-stone-100 flex items-center justify-center overflow-hidden">
                    {lst.primary_image_url ? (
                      <img
                        src={lst.primary_image_url}
                        alt={lst.title}
                        className="w-full h-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                      />
                    ) : (
                      <ShoppingBag className="w-10 h-10 text-stone-300" />
                    )}
                  </div>
                  <div className="p-4 flex-1 flex flex-col justify-between space-y-2.5">
                    <div>
                      <div className="flex items-center justify-between text-xs text-ink-500">
                        <span className="inline-flex items-center font-semibold text-brand-700">
                          <Store className="w-3.5 h-3.5 mr-1" />
                          {lst.shop_name}
                        </span>
                        <span className="text-[11px]">{lst.brand || lst.category_name || 'Apparel'}</span>
                      </div>
                      <h3 className="font-bold text-ink-900 mt-1 line-clamp-1 group-hover:text-brand-800 transition-colors">
                        {lst.title}
                      </h3>
                    </div>
                    <div className="flex items-center justify-between pt-2.5 border-t border-stone-100 r1-tabular">
                      <span className="font-bold text-base text-ink-900">
                        {lst.min_price ? `₹${lst.min_price}` : '—'}
                        {lst.max_price && lst.max_price !== lst.min_price ? ` – ₹${lst.max_price}` : ''}
                      </span>
                      <span
                        className={`px-2.5 py-0.5 text-[11px] font-semibold rounded-full border ${
                          lst.in_stock
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-stone-100 text-ink-500 border-stone-200'
                        }`}
                      >
                        {lst.in_stock ? `${lst.total_available_qty} available` : 'Out of stock'}
                      </span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
          <PaginationBar
            page={listingsPage}
            count={listingsCount}
            onPageChange={setListingsPage}
            disabled={loading}
            label="products"
          />
        </div>
      )}

      {/* PUBLIC MALL DIRECTORY */}
      {view === 'malls' && (
        <div className="space-y-5">
          {selectedMallDetail ? (
            <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-5 shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-gray-100 pb-3">
                <div>
                  <h3 className="text-lg font-bold text-gray-900">{selectedMallDetail.name}</h3>
                  <p className="text-xs text-gray-500">
                    {[selectedMallDetail.address_line1, selectedMallDetail.city, selectedMallDetail.state]
                      .filter(Boolean)
                      .join(', ')}
                    {selectedMallDetail.operating_hours ? ` · ${selectedMallDetail.operating_hours}` : ''}
                  </p>
                  {selectedMallDetail.description && (
                    <p className="text-sm text-gray-600 mt-1">{selectedMallDetail.description}</p>
                  )}
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedMallSlug(selectedMallDetail.slug);
                      setSelectedShopSlug('');
                      setView('browse');
                    }}
                    className="px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-semibold rounded-lg"
                  >
                    Filter Catalog by this Mall
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectedMallDetail(null)}
                    className="px-3 py-1.5 border border-gray-300 text-gray-700 text-xs font-medium rounded-lg hover:bg-gray-50"
                  >
                    All Malls
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-2 text-xs">
                {selectedMallDetail.floors.map((fl) => (
                  <span key={fl.code} className="px-2.5 py-1 bg-gray-100 rounded-full font-medium text-gray-700">
                    {fl.code}: {fl.name}
                  </span>
                ))}
              </div>

              {selectedMallDetail.directory_stores.length === 0 ? (
                <div className="p-6 text-center bg-gray-50 rounded-lg text-xs text-gray-500">
                  No active stores currently listed in this mall directory.
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {selectedMallDetail.directory_stores.map((st, idx) => (
                    <div key={`${st.display_name}-${idx}`} className="p-4 border border-gray-200 rounded-xl space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="font-bold text-sm text-gray-900">{st.display_name}</div>
                          <div className="text-xs text-gray-500">
                            {st.branch_name} · Floor {st.floor_code}
                          </div>
                        </div>
                        <span
                          className={`px-2 py-0.5 text-[10px] font-semibold rounded-full ${
                            st.is_marketplace_enabled
                              ? 'bg-green-50 text-green-700 border border-green-200'
                              : 'bg-gray-100 text-gray-600'
                          }`}
                        >
                          {st.is_marketplace_enabled ? 'Online Store' : 'In-Mall Only'}
                        </span>
                      </div>
                      <div className="text-xs text-gray-600 font-mono">
                        Unit(s): {st.units.map((u) => u.unit_number).join(', ')}
                      </div>
                      {st.marketplace_shop_slug && (
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedMallSlug(selectedMallDetail.slug);
                            setSelectedShopSlug(st.marketplace_shop_slug || '');
                            setView('browse');
                          }}
                          className="text-xs font-semibold text-brand-700 hover:underline"
                        >
                          Browse Store Products →
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : malls.length === 0 ? (
            <div className="p-10 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
              No public malls available in the directory yet.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {malls.map((m) => (
                <div
                  key={m.slug}
                  onClick={() => loadMallDirectoryDetail(m.slug)}
                  className="bg-white border border-gray-200 rounded-xl p-5 shadow-sm hover:border-brand-400 cursor-pointer space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-base text-gray-900 flex items-center gap-1.5">
                      <Building2 className="w-4 h-4 text-brand-600" />
                      {m.name}
                    </span>
                    <span className="text-xs px-2 py-0.5 bg-brand-50 text-brand-700 rounded-full font-medium">
                      {m.active_store_count} stores
                    </span>
                  </div>
                  <div className="text-xs text-gray-500 flex items-center gap-1">
                    <MapPin className="w-3.5 h-3.5" />
                    {[m.city, m.state].filter(Boolean).join(', ') || 'Location listed inside'}
                  </div>
                  {m.operating_hours && <div className="text-xs text-gray-600">Hours: {m.operating_hours}</div>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* CART & CHECKOUT */}
      {view === 'cart' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-7 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-gray-900">
                Multi-Shop Shopping Cart ({cart.item_count} item{cart.item_count === 1 ? '' : 's'})
              </h3>
              {cart.item_count > 0 && (
                <button
                  type="button"
                  onClick={() => clearCart()}
                  className="text-xs text-red-600 hover:underline inline-flex items-center"
                >
                  <Trash2 className="w-3.5 h-3.5 mr-1" /> Clear Cart
                </button>
              )}
            </div>

            {cart.groups.length === 0 ? (
              <div className="p-8 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
                Your marketplace cart is empty. Browse products from participating shops to begin.
              </div>
            ) : (
              cart.groups.map((grp) => {
                const choice = shopChoices[grp.shop_id] || {
                  fulfillment_type: 'DELIVERY' as FulfillmentType,
                  payment_method: 'CASH_ON_DELIVERY' as OrderPaymentMethod,
                  notes: '',
                };
                return (
                  <div key={grp.shop_id} className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 pb-2">
                      <div>
                        <div className="font-bold text-sm text-gray-900 flex items-center">
                          <Store className="w-4 h-4 mr-1.5 text-brand-600" />
                          {grp.shop_name}
                        </div>
                        <div className="text-xs text-gray-500">
                          Fulfillment Branch: {grp.fulfillment_branch_name || 'Default'}
                        </div>
                      </div>
                      <div className="text-sm font-bold text-gray-900">Shop Subtotal: ₹{grp.shop_subtotal}</div>
                    </div>

                    <div className="divide-y divide-gray-100">
                      {grp.items.map((it) => (
                        <div key={it.id} className="py-2.5 flex items-center justify-between gap-3 text-sm">
                          <div>
                            <div className="font-medium text-gray-900">{it.product_name}</div>
                            <div className="text-xs text-gray-500">
                              SKU: <span className="font-mono">{it.sku}</span> · {it.size || '—'} / {it.color || '—'} ·{' '}
                              {it.unit_price ? `₹${it.unit_price}` : 'No price'}
                            </div>
                            {!it.is_available && (
                              <div className="text-xs text-red-600 font-medium mt-0.5">{it.unavailable_reason}</div>
                            )}
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => updateItemQuantity(it.id, it.quantity - 1)}
                              className="p-1 border border-gray-300 rounded hover:bg-gray-100"
                            >
                              <Minus className="w-3.5 h-3.5" />
                            </button>
                            <span className="w-6 text-center text-xs font-semibold">{it.quantity}</span>
                            <button
                              type="button"
                              disabled={busy || it.quantity >= it.available_qty || it.quantity >= it.max_qty_per_order}
                              onClick={() => updateItemQuantity(it.id, it.quantity + 1)}
                              className="p-1 border border-gray-300 rounded hover:bg-gray-100 disabled:opacity-40"
                            >
                              <Plus className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => updateItemQuantity(it.id, 0)}
                              className="p-1 text-red-500 hover:bg-red-50 rounded"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>

                    {/* Per-shop fulfillment & payment choice */}
                    <div className="p-3 bg-gray-50 rounded-lg border border-gray-100 flex flex-wrap items-center gap-4 text-xs">
                      <span className="font-semibold text-gray-700">Fulfillment for {grp.shop_name}:</span>
                      {grp.accepts_delivery && grp.accepts_cod && (
                        <label className="inline-flex items-center space-x-1.5 cursor-pointer">
                          <input
                            type="radio"
                            name={`fulfillment-${grp.shop_id}`}
                            checked={choice.fulfillment_type === 'DELIVERY' && choice.payment_method === 'CASH_ON_DELIVERY'}
                            onChange={() =>
                              setShopChoices((prev) => ({
                                ...prev,
                                [grp.shop_id]: {
                                  ...choice,
                                  fulfillment_type: 'DELIVERY',
                                  payment_method: 'CASH_ON_DELIVERY',
                                },
                              }))
                            }
                          />
                          <span>Delivery (COD)</span>
                        </label>
                      )}
                      {grp.accepts_delivery && grp.accepts_online_payment && (
                        <label className="inline-flex items-center space-x-1.5 cursor-pointer">
                          <input
                            type="radio"
                            name={`fulfillment-${grp.shop_id}`}
                            checked={choice.fulfillment_type === 'DELIVERY' && choice.payment_method === 'ONLINE_PREPAID'}
                            onChange={() =>
                              setShopChoices((prev) => ({
                                ...prev,
                                [grp.shop_id]: {
                                  ...choice,
                                  fulfillment_type: 'DELIVERY',
                                  payment_method: 'ONLINE_PREPAID',
                                },
                              }))
                            }
                          />
                          <span>Delivery (Pay Online)</span>
                        </label>
                      )}
                      {grp.accepts_pickup && grp.accepts_pay_at_pickup && (
                        <label className="inline-flex items-center space-x-1.5 cursor-pointer">
                          <input
                            type="radio"
                            name={`fulfillment-${grp.shop_id}`}
                            checked={choice.fulfillment_type === 'PICKUP' && choice.payment_method === 'PAY_AT_PICKUP'}
                            onChange={() =>
                              setShopChoices((prev) => ({
                                ...prev,
                                [grp.shop_id]: {
                                  ...choice,
                                  fulfillment_type: 'PICKUP',
                                  payment_method: 'PAY_AT_PICKUP',
                                },
                              }))
                            }
                          />
                          <span>Pickup ({grp.fulfillment_branch_name} — Pay at Pickup)</span>
                        </label>
                      )}
                      {grp.accepts_pickup && grp.accepts_online_payment && (
                        <label className="inline-flex items-center space-x-1.5 cursor-pointer">
                          <input
                            type="radio"
                            name={`fulfillment-${grp.shop_id}`}
                            checked={choice.fulfillment_type === 'PICKUP' && choice.payment_method === 'ONLINE_PREPAID'}
                            onChange={() =>
                              setShopChoices((prev) => ({
                                ...prev,
                                [grp.shop_id]: {
                                  ...choice,
                                  fulfillment_type: 'PICKUP',
                                  payment_method: 'ONLINE_PREPAID',
                                },
                              }))
                            }
                          />
                          <span>Pickup ({grp.fulfillment_branch_name} — Pay Online)</span>
                        </label>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Checkout Form */}
          <div className="lg:col-span-5">
            <form onSubmit={handleCheckout} className="bg-white border border-gray-200 rounded-xl p-5 space-y-4">
              <h3 className="text-base font-bold text-gray-900">Checkout Summary</h3>
              <div className="p-3 bg-blue-50 border border-blue-200 rounded-lg text-xs text-blue-800">
                Supports <strong>COD / Pay at Pickup</strong> (UNPAID) or uniform <strong>Online Prepaid (Sandbox)</strong>{' '}
                across participating shops. Mixing online prepaid and offline payment methods in a single checkout is blocked.
              </div>

              <div className="space-y-1 text-sm border-b border-gray-100 pb-3">
                <div className="flex justify-between text-gray-600">
                  <span>Items Subtotal</span>
                  <span>₹{cart.subtotal_amount}</span>
                </div>
                <div className="flex justify-between text-gray-600">
                  <span>Shipping Fee</span>
                  <span>₹0.00 (Excluded)</span>
                </div>
                <div className="flex justify-between font-bold text-base text-gray-900 pt-1">
                  <span>Order Total</span>
                  <span>₹{cart.total_amount}</span>
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-gray-700 mb-1">Buyer Contact Phone *</label>
                <input
                  type="text"
                  required
                  value={buyerPhone}
                  onChange={(e) => setBuyerPhone(e.target.value)}
                  placeholder="+91 9876543210"
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
                />
              </div>

              {requiresDeliveryAddress && (
                <div className="space-y-2.5 pt-2 border-t border-gray-100">
                  <div className="text-xs font-semibold text-gray-700 flex items-center">
                    <MapPin className="w-3.5 h-3.5 mr-1 text-brand-600" /> Delivery Shipping Address *
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      type="text"
                      required
                      value={recipientName}
                      onChange={(e) => setRecipientName(e.target.value)}
                      placeholder="Recipient Name"
                      className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                    <input
                      type="text"
                      required
                      value={shippingPhone}
                      onChange={(e) => setShippingPhone(e.target.value)}
                      placeholder="Recipient Phone"
                      className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                  </div>
                  <input
                    type="text"
                    required
                    value={addressLine1}
                    onChange={(e) => setAddressLine1(e.target.value)}
                    placeholder="Address Line 1"
                    className="w-full px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                  />
                  <input
                    type="text"
                    value={addressLine2}
                    onChange={(e) => setAddressLine2(e.target.value)}
                    placeholder="Address Line 2 (Optional)"
                    className="w-full px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                  />
                  <div className="grid grid-cols-3 gap-2">
                    <input
                      type="text"
                      required
                      value={city}
                      onChange={(e) => setCity(e.target.value)}
                      placeholder="City"
                      className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                    <input
                      type="text"
                      required
                      value={stateName}
                      onChange={(e) => setStateName(e.target.value)}
                      placeholder="State"
                      className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                    <input
                      type="text"
                      required
                      value={postalCode}
                      onChange={(e) => setPostalCode(e.target.value)}
                      placeholder="PIN Code"
                      className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                  </div>
                </div>
              )}

              <div>
                <label className="block text-xs font-semibold text-gray-700 mb-1">Order Notes (Optional)</label>
                <input
                  type="text"
                  value={buyerNotes}
                  onChange={(e) => setBuyerNotes(e.target.value)}
                  placeholder="Delivery timing or tailoring note..."
                  className="w-full px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                />
              </div>

              <button
                type="submit"
                disabled={busy || cart.groups.length === 0 || cart.has_unavailable_items}
                className="w-full py-2.5 bg-brand-600 hover:bg-brand-700 text-white text-sm font-semibold rounded-lg disabled:opacity-50"
              >
                {busy ? 'Reserving Stock & Placing Order...' : 'Place Multi-Shop Order'}
              </button>
            </form>
          </div>
        </div>
      )}

      {/* MY ORDERS */}
      {view === 'orders' && (
        <div className="space-y-4">
          {lastPlacedOrder && (
            <div className="p-4 bg-green-50 border border-green-200 rounded-xl text-sm text-green-800">
              Latest checkout confirmed: <strong>{lastPlacedOrder.order_number}</strong> (
              {lastPlacedOrder.shop_orders.length} child shop order(s), payment status: {lastPlacedOrder.payment_status}).
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-10 text-gray-500 text-sm">
              <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading your orders...
            </div>
          ) : orders.length === 0 ? (
            <div className="p-8 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
              You have not placed any marketplace orders yet.
            </div>
          ) : (
            orders.map((ord) => {
              const anyBuyerCancellable = ord.shop_orders.some((so) => so.can_buyer_cancel);
              return (
                <div key={ord.id} className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-100 pb-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-bold text-sm text-gray-900">{ord.order_number}</span>
                        <span className="px-2.5 py-0.5 text-xs font-semibold rounded-full bg-brand-50 text-brand-700 border border-brand-200">
                          {ord.status}
                        </span>
                        <span className="px-2 py-0.5 text-[11px] font-medium rounded bg-gray-100 text-gray-700">
                          {ord.payment_method_summary} · {ord.payment_status}
                        </span>
                      </div>
                      <div className="text-xs text-gray-500 mt-0.5">
                        Placed {new Date(ord.placed_at).toLocaleString()} · {ord.shop_orders.length} Shop Order(s)
                      </div>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="font-bold text-base text-gray-900">₹{ord.total_amount}</span>
                      {ord.payment_method_summary === 'ONLINE_PREPAID' &&
                        ord.status !== 'CANCELLED' &&
                        (ord.payment_status === 'PAYMENT_PENDING' ||
                          ord.payment_status === 'FAILED' ||
                          ord.payment_status === 'UNPAID') && (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleOpenOnlinePayment(ord, ord.payment_status === 'FAILED')}
                              className="inline-flex items-center px-3 py-1 text-xs font-medium bg-brand-600 hover:bg-brand-700 text-white rounded-lg disabled:opacity-50"
                            >
                              <CreditCard className="w-3.5 h-3.5 mr-1" />
                              {ord.payment_status === 'FAILED' ? 'Retry Payment' : 'Pay Now'}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleCancelUnpaidPayment(ord.id)}
                              className="inline-flex items-center px-3 py-1 text-xs font-medium text-red-600 border border-red-200 rounded-lg hover:bg-red-50 disabled:opacity-50"
                            >
                              Cancel Unpaid Order
                            </button>
                          </>
                        )}
                      {anyBuyerCancellable && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleBuyerCancelShopOrder(ord.id)}
                          className="inline-flex items-center px-3 py-1 text-xs font-medium text-red-600 border border-red-200 rounded-lg hover:bg-red-50 disabled:opacity-50"
                        >
                          <XCircle className="w-3.5 h-3.5 mr-1" />
                          Cancel Eligible Items
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {ord.shop_orders.map((so) => (
                      <div key={so.id} className="p-3.5 bg-gray-50 border border-gray-200 rounded-lg space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <div>
                            <div className="font-bold text-xs text-gray-900">{so.shop_name}</div>
                            <div className="text-[11px] font-mono text-gray-500">{so.order_number}</div>
                          </div>
                          <span className="px-2 py-0.5 text-[10px] font-semibold rounded-full bg-white border border-gray-300 text-gray-800">
                            {so.status}
                          </span>
                        </div>
                        <div className="text-[11px] text-gray-600">
                          {so.fulfillment_type} ({so.payment_method} · {so.payment_status}) · Branch: {so.branch_name}
                        </div>
                        <div className="divide-y divide-gray-200 text-xs pt-1">
                          {so.items.map((it) => (
                            <div key={it.id} className="py-1.5 space-y-1">
                              <div className="flex justify-between gap-2">
                                <span>
                                  {it.product_name} ({it.size || '—'}/{it.color || '—'}) x {it.quantity}
                                  {it.track_serial_numbers && (
                                    <span className="ml-1.5 inline-flex items-center px-1.5 py-0.5 text-[10px] font-medium rounded bg-indigo-50 text-indigo-700 border border-indigo-200">
                                      Serialized
                                    </span>
                                  )}
                                </span>
                                <span className="font-medium">₹{it.line_total}</span>
                              </div>
                              {it.serial_numbers && it.serial_numbers.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1 text-[11px] text-gray-600">
                                  <Hash className="w-3 h-3 text-indigo-500" />
                                  {it.serial_numbers.map((sn) => (
                                    <span
                                      key={sn}
                                      className="font-mono px-1.5 py-0.5 bg-white border border-gray-200 rounded text-[10px]"
                                    >
                                      {sn}
                                    </span>
                                  ))}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                        {so.returns && so.returns.length > 0 && (
                          <div className="p-2 bg-white border border-gray-200 rounded-lg space-y-1.5 text-[11px]">
                            <div className="font-semibold text-gray-700">Return Requests</div>
                            {so.returns.map((ret) => (
                              <div key={ret.id} className="border-t border-gray-100 pt-1 first:border-t-0 first:pt-0">
                                <div className="flex items-center justify-between gap-2">
                                  <span className="font-mono font-semibold text-gray-900">{ret.return_number}</span>
                                  <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-gray-100 text-gray-700 border border-gray-200">
                                    {ret.status}
                                  </span>
                                </div>
                                <div className="text-gray-600">Reason: {ret.reason}</div>
                                <div className="flex flex-wrap gap-1 mt-0.5">
                                  {ret.items.map((ri) =>
                                    ri.serials && ri.serials.length > 0 ? (
                                      ri.serials.map((rs) => (
                                        <span
                                          key={rs.id}
                                          className="font-mono px-1.5 py-0.5 bg-gray-50 border border-gray-200 rounded text-[10px]"
                                        >
                                          {rs.serial_number}
                                          {rs.disposition ? ` (${rs.disposition})` : ''}
                                        </span>
                                      ))
                                    ) : (
                                      <span key={ri.id} className="text-gray-500">
                                        {ri.product_name} x {ri.quantity}
                                      </span>
                                    )
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                        <div className="flex items-center justify-between pt-2 border-t border-gray-200 text-xs">
                          <span className="font-bold">Shop Total: ₹{so.total_amount}</span>
                          <div className="flex items-center gap-3">
                            {so.payment_method === 'ONLINE_PREPAID' &&
                              (so.payment_status === 'PAID' || so.payment_status === 'PARTIALLY_REFUNDED') &&
                              (so.status === 'CANCELLED_BY_BUYER' || so.status === 'CANCELLED_BY_SELLER') && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => handleRequestRefund(ord.id, so.id)}
                                  className="inline-flex items-center text-brand-700 hover:underline font-medium disabled:opacity-50"
                                >
                                  <RotateCcw className="w-3 h-3 mr-1" /> Request Refund
                                </button>
                              )}
                            {so.can_buyer_return &&
                              (() => {
                                const returnedQty = getActiveReturnedQtyMap(so);
                                const returnedSerialIds = getActiveReturnedSerialIdSet(so);
                                const hasReturnableUnits = so.items.some((it) => {
                                  if (it.track_serial_numbers && it.serials && it.serials.length > 0) {
                                    return it.serials.some((s) => !returnedSerialIds.has(s.id));
                                  }
                                  return it.quantity - (returnedQty[it.id] || 0) > 0;
                                });
                                return hasReturnableUnits ? (
                                  <button
                                    type="button"
                                    disabled={busy}
                                    onClick={() => openBuyerReturnModal(ord.id, so)}
                                    className="inline-flex items-center text-indigo-700 hover:underline font-medium disabled:opacity-50"
                                  >
                                    <RotateCcw className="w-3 h-3 mr-1" /> Request Return
                                  </button>
                                ) : null;
                              })()}
                            {so.can_buyer_cancel && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => handleBuyerCancelShopOrder(ord.id, so.id)}
                                className="text-red-600 hover:underline font-medium disabled:opacity-50"
                              >
                                Cancel Shop Order
                              </button>
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })
          )}
          <PaginationBar
            page={ordersPage}
            count={ordersCount}
            onPageChange={setOrdersPage}
            disabled={loading}
            label="orders"
          />
        </div>
      )}

      {/* BUYER RETURN REQUEST MODAL */}
      {returnTarget && (
        <div
          className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Order Return Request"
        >
          <form
            onSubmit={handleSubmitBuyerReturn}
            className="bg-white rounded-2xl max-w-lg w-full max-h-[90vh] overflow-y-auto p-6 space-y-4 shadow-xl"
          >
            <div className="flex items-start justify-between">
              <div>
                <div className="text-xs font-semibold text-indigo-700">Order Return Request</div>
                <h3 className="text-lg font-bold text-gray-900">
                  {returnTarget.shopOrder.order_number} · {returnTarget.shopOrder.shop_name}
                </h3>
                <p className="text-xs text-gray-500">
                  Return Branch: {returnTarget.shopOrder.branch_name} ({returnTarget.shopOrder.branch_code})
                </p>
              </div>
              <button
                type="button"
                onClick={() => setReturnTarget(null)}
                className="p-1 text-gray-400 hover:text-gray-700"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="space-y-3 border-t border-b border-gray-100 py-3">
              {(() => {
                const returnedQty = getActiveReturnedQtyMap(returnTarget.shopOrder);
                const returnedSerialIds = getActiveReturnedSerialIdSet(returnTarget.shopOrder);
                return returnTarget.shopOrder.items.map((it) => {
                  const remaining = Math.max(0, it.quantity - (returnedQty[it.id] || 0));
                  const isSerialized = Boolean(it.track_serial_numbers && it.serials && it.serials.length > 0);
                  const availableSerials = (it.serials || []).filter((s) => !returnedSerialIds.has(s.id));
                  const selectedIds = returnSelectedSerialIds[it.id] || [];
                  return (
                    <div key={it.id} className="p-3 bg-gray-50 border border-gray-200 rounded-lg space-y-2 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <div className="font-semibold text-gray-900">{it.product_name}</div>
                          <div className="text-gray-500">
                            SKU: <span className="font-mono">{it.sku}</span> · {it.size || '—'}/{it.color || '—'} ·
                            Ordered {it.quantity}, Eligible {remaining}
                          </div>
                        </div>
                        {!isSerialized && (
                          <div className="flex items-center gap-1.5">
                            <span className="text-gray-600">Return Qty:</span>
                            <input
                              type="number"
                              min={0}
                              max={remaining}
                              disabled={remaining <= 0}
                              value={returnQuantities[it.id] ?? 0}
                              onChange={(e) => {
                                const v = Math.max(0, Math.min(remaining, Number(e.target.value) || 0));
                                setReturnQuantities((prev) => ({ ...prev, [it.id]: v }));
                              }}
                              className="w-16 px-2 py-1 border border-gray-300 rounded bg-white text-right"
                            />
                          </div>
                        )}
                      </div>

                      {isSerialized && (
                        <div className="space-y-1">
                          <div className="text-[11px] font-medium text-gray-700">
                            Select exact serial numbers to return ({selectedIds.length} selected):
                          </div>
                          {availableSerials.length === 0 ? (
                            <div className="text-[11px] text-gray-500 italic">
                              All serial numbers for this line already have active return requests.
                            </div>
                          ) : (
                            <div className="flex flex-wrap gap-1.5">
                              {availableSerials.map((s) => {
                                const checked = selectedIds.includes(s.id);
                                return (
                                  <label
                                    key={s.id}
                                    className={`inline-flex items-center gap-1.5 px-2 py-1 rounded border cursor-pointer font-mono text-[11px] ${
                                      checked
                                        ? 'bg-indigo-50 border-indigo-400 text-indigo-800'
                                        : 'bg-white border-gray-300 text-gray-700 hover:bg-gray-100'
                                    }`}
                                  >
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={() => handleToggleReturnSerial(it.id, s.id)}
                                      className="rounded border-gray-300 text-indigo-600"
                                    />
                                    {s.serial_number}
                                  </label>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                });
              })()}
            </div>

            <div className="space-y-2 text-xs">
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Return Reason *</label>
                <input
                  type="text"
                  required
                  value={returnReason}
                  onChange={(e) => setReturnReason(e.target.value)}
                  placeholder="e.g. Wrong size / damaged stitching / unwanted item"
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg"
                />
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Additional Notes</label>
                <textarea
                  rows={2}
                  value={returnNotes}
                  onChange={(e) => setReturnNotes(e.target.value)}
                  placeholder="Optional inspection notes for the seller..."
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg"
                />
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setReturnTarget(null)}
                className="px-3 py-2 text-xs text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold rounded-lg disabled:opacity-50"
              >
                {busy && <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />}
                Submit Return Request
              </button>
            </div>
          </form>
        </div>
      )}

      {/* SANDBOX ONLINE PAYMENT MODAL */}
      {activePaymentOrder && activePaymentSession && (
        <div
          className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label={`Payment for order ${activePaymentOrder.order_number}`}
        >
          <div className="bg-white rounded-2xl max-w-md w-full p-6 space-y-4 shadow-xl">
            <div className="flex items-start justify-between">
              <div>
                <div className="text-xs font-semibold text-brand-700">Sandbox Payment Gateway</div>
                <h3 className="text-lg font-bold text-gray-900">
                  Order {activePaymentOrder.order_number}
                </h3>
                <div className="text-xs font-mono text-gray-500">
                  {activePaymentSession.payment_number} · {activePaymentSession.provider_order_id}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setActivePaymentOrder(null)}
                className="p-1 text-gray-400 hover:text-gray-700"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-3 bg-gray-50 border border-gray-200 rounded-lg text-xs space-y-1">
              <div className="flex justify-between">
                <span className="text-gray-600">Amount Due</span>
                <span className="font-bold text-gray-900">₹{activePaymentSession.amount}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-gray-600">Session Status</span>
                <span className="font-semibold text-gray-900">{activePaymentSession.status}</span>
              </div>
            </div>

            <div className="flex flex-col gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => handleSandboxPaymentSimulate('SUCCESS')}
                className="w-full py-2.5 bg-green-600 hover:bg-green-700 text-white text-sm font-semibold rounded-lg disabled:opacity-50"
              >
                Complete Sandbox Payment (Captured)
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleSandboxPaymentSimulate('FAILED')}
                className="w-full py-2 border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-800 text-xs font-semibold rounded-lg disabled:opacity-50"
              >
                Simulate Payment Failure
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleCancelUnpaidPayment(activePaymentOrder.id)}
                className="w-full py-2 border border-red-200 text-red-600 hover:bg-red-50 text-xs font-semibold rounded-lg disabled:opacity-50"
              >
                Cancel Payment & Release Reserved Stock
              </button>
            </div>
          </div>
        </div>
      )}

      {/* PRODUCT DETAIL MODAL */}
      {selectedListing && (() => {
        const gallery = selectedListing.images || [];
        const activeImage =
          gallery.find((im) => im.id === selectedModalImageId) ||
          gallery.find((im) => im.is_primary) ||
          gallery[0] ||
          null;
        return (
        <div
          className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label={selectedListing.title}
        >
          <div className="bg-white rounded-2xl max-w-lg w-full max-h-[90vh] overflow-y-auto p-6 space-y-4 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-xs font-semibold text-brand-700">{selectedListing.shop_name}</div>
                <h3 className="text-lg font-bold text-gray-900">{selectedListing.title}</h3>
                <div className="text-xs text-gray-500">
                  {selectedListing.brand} {selectedListing.fabric ? `· ${selectedListing.fabric}` : ''}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedListing(null)}
                className="p-1 text-gray-400 hover:text-gray-700"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {gallery.length > 0 && activeImage && (
              <div className="space-y-2">
                <div className="relative h-56 w-full rounded-xl bg-gray-50 border border-gray-200 overflow-hidden flex items-center justify-center">
                  <img
                    src={activeImage.url}
                    alt={activeImage.alt_text || selectedListing.title}
                    className="w-full h-full object-contain"
                  />
                  {activeImage.photo_type && (
                    <span className="absolute top-2 right-2 px-2 py-0.5 rounded bg-gray-900/75 text-white text-[10px] font-medium">
                      {MKT_PHOTO_TYPE_LABEL[activeImage.photo_type] || activeImage.photo_type}
                    </span>
                  )}
                </div>
                {gallery.length > 1 && (
                  <div className="flex gap-2 overflow-x-auto pb-1">
                    {gallery.map((im) => (
                      <button
                        key={im.id}
                        type="button"
                        onClick={() => setSelectedModalImageId(im.id)}
                        className={`relative w-14 h-14 rounded-lg overflow-hidden border shrink-0 bg-gray-50 ${
                          im.id === activeImage.id
                            ? 'border-brand-600 ring-2 ring-brand-500/30'
                            : 'border-gray-200 hover:border-gray-300'
                        }`}
                        title={im.alt_text || (im.photo_type ? MKT_PHOTO_TYPE_LABEL[im.photo_type] : 'Product photo')}
                      >
                        <img
                          src={im.url}
                          alt={im.alt_text || selectedListing.title}
                          className="w-full h-full object-cover"
                        />
                        {im.photo_type && im.photo_type !== 'OTHER' && (
                          <span className="absolute bottom-0 inset-x-0 bg-black/60 text-white text-[9px] text-center leading-tight py-0.5">
                            {MKT_PHOTO_TYPE_LABEL[im.photo_type] || im.photo_type}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {selectedListing.description && (
              <p className="text-sm text-gray-600">{selectedListing.description}</p>
            )}

            <div className="space-y-2">
              <div className="text-xs font-semibold text-gray-700">Select Variant</div>
              <div className="grid grid-cols-1 gap-2 max-h-48 overflow-y-auto">
                {selectedListing.variant_offers.map((off) => (
                  <button
                    key={off.id}
                    type="button"
                    disabled={!off.in_stock}
                    onClick={() => {
                      setSelectedVariantId(off.id);
                      const matchImg = gallery.find((im) => im.variant_id === off.variant_id);
                      if (matchImg) setSelectedModalImageId(matchImg.id);
                    }}
                    className={`p-2.5 rounded-lg border text-left text-xs flex justify-between items-center ${
                      selectedVariantId === off.id
                        ? 'border-brand-600 bg-brand-50/50'
                        : 'border-gray-200 hover:bg-gray-50'
                    } disabled:opacity-50`}
                  >
                    <div>
                      <span className="font-semibold">
                        {off.size || 'Free'} / {off.color || 'Standard'}
                      </span>{' '}
                      <span className="font-mono text-gray-500">({off.sku})</span>
                    </div>
                    <div className="text-right">
                      <span className="font-bold text-gray-900">₹{off.effective_price}</span> ·{' '}
                      <span className={off.in_stock ? 'text-green-700' : 'text-red-600'}>
                        {off.in_stock ? `${off.available_qty} left` : 'Out'}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>

            {(() => {
              const selectedOffer =
                selectedListing.variant_offers.find((v) => v.id === selectedVariantId) || null;
              const maxAllowed = selectedOffer
                ? Math.max(1, Math.min(selectedOffer.max_qty_per_order || 10, selectedOffer.available_qty || 10))
                : 10;
              return (
            <div className="flex items-center justify-between pt-2 border-t border-gray-100">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-gray-700">Qty:</span>
                <input
                  type="number"
                  min={1}
                  max={maxAllowed}
                  value={addQty}
                  onChange={(e) =>
                    setAddQty(Math.min(maxAllowed, Math.max(1, Number(e.target.value) || 1)))
                  }
                  className="w-16 px-2 py-1 border border-gray-300 rounded text-sm"
                />
              </div>
              <button
                type="button"
                disabled={busy || !selectedVariantId}
                onClick={handleAddToCart}
                className="inline-flex items-center px-4 py-2 bg-brand-600 hover:bg-brand-700 text-white text-sm font-semibold rounded-lg disabled:opacity-50"
              >
                <ShoppingCart className="w-4 h-4 mr-1.5" />
                {isAuthenticated ? 'Add to Cart' : 'Sign in to Purchase'}
              </button>
            </div>
              );
            })()}
          </div>
        </div>
        );
      })()}
    </div>
  );
};
