import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Loader2,
  MapPin,
  Package,
  RefreshCw,
  Search,
  ShoppingBag,
  Truck,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Shop } from '../shops/types';
import { PaginatedResponse, ShopOrder } from './types';

interface SellerOrdersWorkspaceProps {
  shop: Shop;
  canCancelOrders: boolean;
}

const ORDER_BADGE: Record<string, string> = {
  PLACED: 'bg-amber-50 text-amber-800 border-amber-200',
  CONFIRMED: 'bg-blue-50 text-blue-800 border-blue-200',
  PACKED: 'bg-indigo-50 text-indigo-800 border-indigo-200',
  READY_FOR_PICKUP: 'bg-purple-50 text-purple-800 border-purple-200',
  DISPATCHED: 'bg-cyan-50 text-cyan-800 border-cyan-200',
  DELIVERED: 'bg-teal-50 text-teal-800 border-teal-200',
  COMPLETED: 'bg-green-50 text-green-800 border-green-200',
  CANCELLED_BY_BUYER: 'bg-gray-100 text-gray-600 border-gray-300',
  CANCELLED_BY_SELLER: 'bg-red-50 text-red-700 border-red-200',
};

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `ord-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

export const SellerOrdersWorkspace: React.FC<SellerOrdersWorkspaceProps> = ({
  shop,
  canCancelOrders,
}) => {
  const [orders, setOrders] = useState<ShopOrder[]>([]);
  const [selectedOrder, setSelectedOrder] = useState<ShopOrder | null>(null);
  const [statusFilter, setStatusFilter] = useState('');
  const [search, setSearch] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cancelReason, setCancelReason] = useState('');

  const loadOrders = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params: Record<string, string> = {};
      if (statusFilter) params.status = statusFilter;
      if (appliedSearch.trim()) params.search = appliedSearch.trim();
      const res = await apiClient.get<PaginatedResponse<ShopOrder>>(`/api/v1/shops/${shop.id}/orders/`, {
        params,
      });
      const list = res.data.results || [];
      setOrders(list);
      setSelectedOrder((prev) => (prev ? list.find((o) => o.id === prev.id) || null : null));
    } catch (err) {
      setError(extractErr(err, 'Failed to load shop online orders.'));
    } finally {
      setLoading(false);
    }
  }, [shop.id, statusFilter, appliedSearch]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  const runTransition = async (order: ShopOrder, action: string, body: Record<string, string> = {}) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<ShopOrder>(
        `/api/v1/shops/${shop.id}/orders/${order.id}/${action}/`,
        body,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedOrder(res.data);
      setCancelReason('');
      setNotice(`Order ${res.data.order_number} updated to ${res.data.status}.`);
      await loadOrders();
    } catch (err) {
      setError(extractErr(err, `Failed to run ${action} transition.`));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">{error}</div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg">{notice}</div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1.5">
          {['', 'PLACED', 'CONFIRMED', 'PACKED', 'READY_FOR_PICKUP', 'DISPATCHED', 'DELIVERED', 'COMPLETED'].map(
            (st) => (
              <button
                key={st || 'ALL'}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`px-2.5 py-1 text-xs font-medium rounded-lg border ${
                  statusFilter === st
                    ? 'bg-brand-600 text-white border-brand-600'
                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50'
                }`}
              >
                {st || 'ALL'}
              </button>
            )
          )}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-2.5" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && setAppliedSearch(search)}
              placeholder="Search order # / buyer..."
              className="pl-8 pr-3 py-1.5 border border-gray-300 rounded-lg text-xs"
            />
          </div>
          <button
            type="button"
            onClick={() => {
              if (appliedSearch !== search) {
                setAppliedSearch(search);
              } else {
                loadOrders();
              }
            }}
            className="p-1.5 border border-gray-300 rounded-lg hover:bg-gray-50"
            title="Refresh Orders"
          >
            <RefreshCw className="w-3.5 h-3.5 text-gray-600" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Order Queue */}
        <div className="lg:col-span-5 space-y-2.5">
          {loading ? (
            <div className="flex items-center text-sm text-gray-500 py-6">
              <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Loading online orders...
            </div>
          ) : orders.length === 0 ? (
            <div className="p-6 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
              No marketplace orders matching filter.
            </div>
          ) : (
            orders.map((ord) => (
              <button
                key={ord.id}
                type="button"
                onClick={() => setSelectedOrder(ord)}
                className={`w-full text-left p-3.5 rounded-xl border transition-all ${
                  selectedOrder?.id === ord.id
                    ? 'border-brand-500 bg-brand-50/40'
                    : 'border-gray-200 hover:border-gray-300 bg-white'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-xs text-gray-900">{ord.order_number}</span>
                  <span
                    className={`px-2 py-0.5 text-[10px] font-semibold rounded-full border ${
                      ORDER_BADGE[ord.status] || ORDER_BADGE.PLACED
                    }`}
                  >
                    {ord.status}
                  </span>
                </div>
                <div className="text-xs text-gray-700 mt-1 flex items-center justify-between">
                  <span>{ord.buyer_name}</span>
                  <span className="font-semibold">₹{ord.total_amount}</span>
                </div>
                <div className="text-[11px] text-gray-500 mt-1">
                  {ord.fulfillment_type} · {ord.payment_method} ({ord.payment_status}) · {ord.branch_code}
                </div>
              </button>
            ))
          )}
        </div>

        {/* Order Detail & Actions */}
        <div className="lg:col-span-7">
          {!selectedOrder ? (
            <div className="p-8 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
              Select a shop order to view snapshots, items, and fulfillment actions.
            </div>
          ) : (
            <div className="p-5 bg-white border border-gray-200 rounded-xl space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-gray-100 pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <h6 className="font-mono font-bold text-base text-gray-900">{selectedOrder.order_number}</h6>
                    <span
                      className={`px-2.5 py-0.5 text-xs font-semibold rounded-full border ${
                        ORDER_BADGE[selectedOrder.status] || ORDER_BADGE.PLACED
                      }`}
                    >
                      {selectedOrder.status}
                    </span>
                  </div>
                  <p className="text-xs text-gray-500 mt-0.5">
                    Parent: {selectedOrder.marketplace_order_number} · Branch: {selectedOrder.branch_name} (
                    {selectedOrder.branch_code}) · Payment: {selectedOrder.payment_method} ({selectedOrder.payment_status})
                  </p>
                </div>
                <div className="text-right">
                  <div className="text-lg font-bold text-gray-900">₹{selectedOrder.total_amount}</div>
                  <div className="text-[11px] text-gray-500">Placed {new Date(selectedOrder.created_at).toLocaleString()}</div>
                </div>
              </div>

              {/* Customer & Address Snapshot */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs bg-gray-50 p-3 rounded-lg border border-gray-100">
                <div>
                  <div className="font-semibold text-gray-700">Buyer Contact Snapshot</div>
                  <div className="text-gray-900 mt-0.5">{selectedOrder.buyer_name}</div>
                  <div className="text-gray-600">{selectedOrder.buyer_phone}</div>
                  <div className="text-gray-500">{selectedOrder.buyer_email}</div>
                </div>
                <div>
                  <div className="font-semibold text-gray-700 flex items-center">
                    <MapPin className="w-3.5 h-3.5 mr-1" />
                    {selectedOrder.fulfillment_type === 'DELIVERY' ? 'Shipping Address Snapshot' : 'Store Pickup Snapshot'}
                  </div>
                  {selectedOrder.shipping_address ? (
                    <div className="text-gray-600 mt-0.5">
                      {selectedOrder.shipping_address.recipient_name} ({selectedOrder.shipping_address.phone})
                      <br />
                      {selectedOrder.shipping_address.address_line1} {selectedOrder.shipping_address.address_line2}
                      <br />
                      {selectedOrder.shipping_address.city}, {selectedOrder.shipping_address.state}{' '}
                      {selectedOrder.shipping_address.postal_code}
                    </div>
                  ) : (
                    <div className="text-gray-600 mt-0.5">
                      Pickup at {selectedOrder.branch_name}
                      {selectedOrder.pickup_address_snapshot ? ` — ${selectedOrder.pickup_address_snapshot}` : ''}
                    </div>
                  )}
                </div>
              </div>

              {/* Items */}
              <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg">
                {selectedOrder.items.map((it) => (
                  <div key={it.id} className="p-2.5 flex justify-between items-center text-xs">
                    <div>
                      <div className="font-medium text-gray-900">{it.product_name}</div>
                      <div className="text-gray-500">
                        SKU: <span className="font-mono">{it.sku}</span> · {it.size || '—'} / {it.color || '—'} ·
                        Reserved: {it.reserved_quantity}/{it.quantity}
                      </div>
                    </div>
                    <div className="text-right">
                      <div className="font-semibold">₹{it.line_total}</div>
                      <div className="text-gray-500">
                        {it.quantity} x ₹{it.unit_price}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Action Buttons */}
              <div className="flex flex-wrap gap-2 pt-2">
                {selectedOrder.status === 'PLACED' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'confirm')}
                    className="inline-flex items-center px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                    Confirm Order
                  </button>
                )}
                {selectedOrder.status === 'CONFIRMED' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'pack')}
                    className="inline-flex items-center px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <Package className="w-3.5 h-3.5 mr-1.5" />
                    Mark Packed
                  </button>
                )}
                {selectedOrder.status === 'PACKED' && selectedOrder.fulfillment_type === 'PICKUP' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'ready-for-pickup')}
                    className="inline-flex items-center px-3 py-1.5 bg-purple-600 hover:bg-purple-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <ShoppingBag className="w-3.5 h-3.5 mr-1.5" />
                    Ready for Pickup
                  </button>
                )}
                {selectedOrder.status === 'PACKED' && selectedOrder.fulfillment_type === 'DELIVERY' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'dispatch')}
                    className="inline-flex items-center px-3 py-1.5 bg-cyan-600 hover:bg-cyan-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <Truck className="w-3.5 h-3.5 mr-1.5" />
                    Dispatch Delivery (Deduct Stock)
                  </button>
                )}
                {selectedOrder.status === 'DISPATCHED' && selectedOrder.fulfillment_type === 'DELIVERY' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'deliver')}
                    className="inline-flex items-center px-3 py-1.5 bg-teal-600 hover:bg-teal-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                    Mark Delivered
                  </button>
                )}
                {(selectedOrder.status === 'READY_FOR_PICKUP' || selectedOrder.status === 'DELIVERED') && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => runTransition(selectedOrder, 'complete')}
                    className="inline-flex items-center px-3 py-1.5 bg-green-600 hover:bg-green-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                    {selectedOrder.fulfillment_type === 'PICKUP'
                      ? 'Complete Handover (Deduct Stock)'
                      : 'Complete Order'}
                  </button>
                )}
              </div>

              {canCancelOrders &&
                ['PLACED', 'CONFIRMED', 'PACKED', 'READY_FOR_PICKUP'].includes(selectedOrder.status) && (
                  <div className="pt-3 border-t border-gray-100 flex flex-wrap items-center gap-2">
                    <input
                      type="text"
                      value={cancelReason}
                      onChange={(e) => setCancelReason(e.target.value)}
                      placeholder="Mandatory seller cancellation reason..."
                      className="flex-1 px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                    />
                    <button
                      type="button"
                      disabled={busy || !cancelReason.trim()}
                      onClick={() => runTransition(selectedOrder, 'cancel', { reason: cancelReason.trim() })}
                      className="inline-flex items-center px-3 py-1.5 border border-red-200 text-red-600 hover:bg-red-50 text-xs font-medium rounded-lg disabled:opacity-50"
                    >
                      <XCircle className="w-3.5 h-3.5 mr-1" />
                      Cancel Order & Release Stock
                    </button>
                  </div>
                )}

              {/* History */}
              <div className="pt-3 border-t border-gray-100">
                <div className="text-xs font-semibold text-gray-700 mb-2">Status Audit Trail</div>
                <div className="space-y-1.5 max-h-40 overflow-y-auto text-[11px] text-gray-600">
                  {selectedOrder.status_history.map((ev) => (
                    <div key={ev.id} className="flex justify-between gap-2">
                      <span>
                        <span className="font-semibold text-gray-800">{ev.to_status}</span> ({ev.actor_role}
                        {ev.actor_email ? ` · ${ev.actor_email}` : ''})
                        {ev.reason ? ` — ${ev.reason}` : ''}
                      </span>
                      <span className="text-gray-400 shrink-0">{new Date(ev.created_at).toLocaleString()}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
