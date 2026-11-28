import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Hash,
  Loader2,
  MapPin,
  Package,
  RefreshCw,
  RotateCcw,
  Search,
  ShoppingBag,
  Truck,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { PaginationBar } from '../../components/PaginationBar';
import { ItemSerialNumber } from '../catalog/types';
import { Shop } from '../shops/types';
import {
  OrderReturnDisposition,
  PaginatedResponse,
  ShopOrder,
  ShopOrderReturn,
} from './types';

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

const RETURN_BADGE: Record<string, string> = {
  REQUESTED: 'bg-amber-50 text-amber-800 border-amber-200',
  INSPECTED: 'bg-indigo-50 text-indigo-800 border-indigo-200',
  COMPLETED: 'bg-green-50 text-green-800 border-green-200',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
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
  const [workspaceTab, setWorkspaceTab] = useState<'orders' | 'returns'>('orders');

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

  // Seller serial assignment state
  const [branchInStockSerials, setBranchInStockSerials] = useState<ItemSerialNumber[]>([]);
  const [serialsLoading, setSerialsLoading] = useState(false);
  const [serialAssignDrafts, setSerialAssignDrafts] = useState<Record<string, string[]>>({});

  // Order returns state
  const [orderReturns, setOrderReturns] = useState<ShopOrderReturn[]>([]);
  const [selectedReturn, setSelectedReturn] = useState<ShopOrderReturn | null>(null);
  const [returnStatusFilter, setReturnStatusFilter] = useState('');
  const [ordersPage, setOrdersPage] = useState(1);
  const [ordersCount, setOrdersCount] = useState(0);
  const [returnsPage, setReturnsPage] = useState(1);
  const [returnsCount, setReturnsCount] = useState(0);
  const [returnSearch, setReturnSearch] = useState('');
  const [appliedReturnSearch, setAppliedReturnSearch] = useState('');
  const [returnsLoading, setReturnsLoading] = useState(false);
  const [returnInspectionNotes, setReturnInspectionNotes] = useState('');
  const [returnSerialDispDrafts, setReturnSerialDispDrafts] = useState<
    Record<string, Record<string, { disposition: OrderReturnDisposition; notes: string }>>
  >({});
  const [returnQtyDrafts, setReturnQtyDrafts] = useState<
    Record<string, { qty_restock: number; qty_quarantine: number; qty_damaged: number; notes: string }>
  >({});

  const loadOrders = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params: Record<string, string | number> = { page: ordersPage };
      if (statusFilter) params.status = statusFilter;
      if (appliedSearch.trim()) params.search = appliedSearch.trim();
      const res = await apiClient.get<PaginatedResponse<ShopOrder>>(`/api/v1/shops/${shop.id}/orders/`, {
        params,
      });
      const list = res.data.results || [];
      setOrders(list);
      setOrdersCount(res.data.count || 0);
      setSelectedOrder((prev) => (prev ? list.find((o) => o.id === prev.id) || null : null));
    } catch (err) {
      setError(extractErr(err, 'Failed to load shop online orders.'));
    } finally {
      setLoading(false);
    }
  }, [shop.id, statusFilter, appliedSearch, ordersPage]);

  const loadOrderReturns = useCallback(async () => {
    setReturnsLoading(true);
    setError(null);
    try {
      const params: Record<string, string | number> = { page: returnsPage };
      if (returnStatusFilter) params.status = returnStatusFilter;
      if (appliedReturnSearch.trim()) params.search = appliedReturnSearch.trim();
      const res = await apiClient.get<PaginatedResponse<ShopOrderReturn>>(
        `/api/v1/shops/${shop.id}/order-returns/`,
        { params }
      );
      const list = res.data.results || [];
      setOrderReturns(list);
      setReturnsCount(res.data.count || 0);
      setSelectedReturn((prev) => (prev ? list.find((r) => r.id === prev.id) || null : null));
    } catch (err) {
      setError(extractErr(err, 'Failed to load marketplace order returns.'));
    } finally {
      setReturnsLoading(false);
    }
  }, [shop.id, returnStatusFilter, appliedReturnSearch, returnsPage]);

  useEffect(() => {
    setOrdersPage(1);
  }, [shop.id, statusFilter, appliedSearch]);

  useEffect(() => {
    setReturnsPage(1);
  }, [shop.id, returnStatusFilter, appliedReturnSearch]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  useEffect(() => {
    loadOrderReturns();
  }, [loadOrderReturns]);

  // Sync serial assignment drafts & load available IN_STOCK branch serials for selectedOrder
  useEffect(() => {
    if (!selectedOrder) {
      setSerialAssignDrafts({});
      setBranchInStockSerials([]);
      return;
    }

    const nextDrafts: Record<string, string[]> = {};
    for (const it of selectedOrder.items) {
      nextDrafts[it.id] = (it.serials || []).map((s) => s.id);
    }
    setSerialAssignDrafts(nextDrafts);

    const canEditSerials =
      ['CONFIRMED', 'PACKED', 'READY_FOR_PICKUP'].includes(selectedOrder.status) &&
      selectedOrder.items.some((it) => it.track_serial_numbers);

    if (!canEditSerials) {
      setBranchInStockSerials([]);
      return;
    }

    let cancelled = false;
    setSerialsLoading(true);
    apiClient
      .get<ItemSerialNumber[]>(`/api/v1/shops/${shop.id}/serials/`, {
        params: {
          branch_id: selectedOrder.fulfillment_branch_id,
          status: 'IN_STOCK',
        },
      })
      .then((res) => {
        if (!cancelled) {
          setBranchInStockSerials(res.data || []);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setBranchInStockSerials([]);
        }
      })
      .finally(() => {
        if (!cancelled) setSerialsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedOrder, shop.id]);

  // Sync return inspection drafts when selectedReturn changes
  useEffect(() => {
    if (!selectedReturn) {
      setReturnInspectionNotes('');
      setReturnSerialDispDrafts({});
      setReturnQtyDrafts({});
      return;
    }
    setReturnInspectionNotes(selectedReturn.inspection_notes || '');
    const nextSerialDisps: Record<string, Record<string, { disposition: OrderReturnDisposition; notes: string }>> = {};
    const nextQtys: Record<string, { qty_restock: number; qty_quarantine: number; qty_damaged: number; notes: string }> = {};

    for (const ri of selectedReturn.items) {
      if (ri.track_serial_numbers && ri.serials && ri.serials.length > 0) {
        const serMap: Record<string, { disposition: OrderReturnDisposition; notes: string }> = {};
        for (const rs of ri.serials) {
          serMap[rs.serial_id] = {
            disposition: (rs.disposition || 'RESTOCK_SELLABLE') as OrderReturnDisposition,
            notes: rs.notes || '',
          };
        }
        nextSerialDisps[ri.id] = serMap;
      } else {
        nextQtys[ri.id] =
          selectedReturn.status === 'REQUESTED'
            ? {
                qty_restock: ri.quantity,
                qty_quarantine: 0,
                qty_damaged: 0,
                notes: ri.notes || '',
              }
            : {
                qty_restock: ri.qty_restock,
                qty_quarantine: ri.qty_quarantine,
                qty_damaged: ri.qty_damaged,
                notes: ri.notes || '',
              };
      }
    }
    setReturnSerialDispDrafts(nextSerialDisps);
    setReturnQtyDrafts(nextQtys);
  }, [selectedReturn]);

  const buildChangedSerialAssignments = (order: ShopOrder) => {
    const serializedItems = order.items.filter(
      (it) => it.track_serial_numbers && it.reserved_quantity > 0
    );
    if (serializedItems.length === 0) return null;

    let anyChanged = false;
    const assignments: Array<{ shop_order_item_id: string; serial_ids: string[] }> = [];
    for (const it of serializedItems) {
      const current = [...(serialAssignDrafts[it.id] || [])];
      const existing = (it.serials || []).map((s) => s.id);
      if (current.length !== it.reserved_quantity) {
        return { error: `Select exact ${it.reserved_quantity} serial(s) for SKU '${it.sku}'.` };
      }
      const sameSet =
        current.length === existing.length &&
        [...current].sort().every((id, idx) => id === [...existing].sort()[idx]);
      if (!sameSet) anyChanged = true;
      assignments.push({ shop_order_item_id: it.id, serial_ids: current });
    }
    return { anyChanged, assignments };
  };

  const handleToggleOrderSerial = (orderItemId: string, serialId: string, maxQty: number) => {
    setSerialAssignDrafts((prev) => {
      const current = prev[orderItemId] || [];
      if (current.includes(serialId)) {
        return { ...prev, [orderItemId]: current.filter((id) => id !== serialId) };
      }
      if (current.length >= maxQty) {
        setError(`Maximum ${maxQty} serial number(s) allowed for this line. Uncheck an existing serial first.`);
        return prev;
      }
      setError(null);
      return { ...prev, [orderItemId]: [...current, serialId] };
    });
  };

  const handleAssignSerials = async () => {
    if (!selectedOrder) return;
    const check = buildChangedSerialAssignments(selectedOrder);
    if (!check) return;
    if ('error' in check && check.error) {
      setError(check.error);
      return;
    }

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<ShopOrder>(
        `/api/v1/shops/${shop.id}/orders/${selectedOrder.id}/assign-serials/`,
        { items: check.assignments },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedOrder(res.data);
      setNotice(`Serial assignments saved for order ${res.data.order_number}.`);
      await loadOrders();
    } catch (err) {
      setError(extractErr(err, 'Failed to assign serial numbers.'));
    } finally {
      setBusy(false);
    }
  };

  const runTransition = async (order: ShopOrder, action: string, body: Record<string, unknown> = {}) => {
    const payload: Record<string, unknown> = { ...body };
    if (action === 'pack' || action === 'dispatch') {
      const check = buildChangedSerialAssignments(order);
      if (check && 'error' in check && check.error) {
        setError(check.error);
        return;
      }
      if (check && check.anyChanged) {
        payload.serial_assignments = check.assignments;
      }
    }

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<ShopOrder>(
        `/api/v1/shops/${shop.id}/orders/${order.id}/${action}/`,
        payload,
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

  const handleInspectOrderReturn = async () => {
    if (!selectedReturn) return;
    const itemsPayload: Array<Record<string, unknown>> = [];

    for (const ri of selectedReturn.items) {
      if (ri.track_serial_numbers && ri.serials && ri.serials.length > 0) {
        const serDraft = returnSerialDispDrafts[ri.id] || {};
        itemsPayload.push({
          order_return_item_id: ri.id,
          serial_dispositions: ri.serials.map((rs) => ({
            serial_id: rs.serial_id,
            disposition: serDraft[rs.serial_id]?.disposition || 'RESTOCK_SELLABLE',
            notes: serDraft[rs.serial_id]?.notes || '',
          })),
        });
      } else {
        const qd = returnQtyDrafts[ri.id] || {
          qty_restock: ri.quantity,
          qty_quarantine: 0,
          qty_damaged: 0,
          notes: '',
        };
        if (qd.qty_restock + qd.qty_quarantine + qd.qty_damaged !== ri.quantity) {
          setError(
            `Disposition quantities for SKU '${ri.sku}' must sum to ${ri.quantity} (got ${
              qd.qty_restock + qd.qty_quarantine + qd.qty_damaged
            }).`
          );
          return;
        }
        itemsPayload.push({
          order_return_item_id: ri.id,
          qty_restock: qd.qty_restock,
          qty_quarantine: qd.qty_quarantine,
          qty_damaged: qd.qty_damaged,
          notes: qd.notes,
        });
      }
    }

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<ShopOrderReturn>(
        `/api/v1/shops/${shop.id}/order-returns/${selectedReturn.id}/inspect/`,
        {
          inspection_notes: returnInspectionNotes,
          items: itemsPayload,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      setNotice(`Return ${res.data.return_number} inspection recorded.`);
      await loadOrderReturns();
      await loadOrders();
    } catch (err) {
      setError(extractErr(err, 'Failed to inspect order return.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCompleteOrderReturn = async () => {
    if (!selectedReturn) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<ShopOrderReturn>(
        `/api/v1/shops/${shop.id}/order-returns/${selectedReturn.id}/complete/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      setNotice(`Return ${res.data.return_number} completed and inventory updated.`);
      await loadOrderReturns();
      await loadOrders();
    } catch (err) {
      setError(extractErr(err, 'Failed to complete order return.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-200 pb-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setWorkspaceTab('orders')}
            className={`px-3 py-1.5 text-xs font-semibold rounded-lg border ${
              workspaceTab === 'orders'
                ? 'bg-brand-600 text-white border-brand-600'
                : 'bg-white text-gray-700 border-gray-200 hover:bg-gray-50'
            }`}
          >
            Online Orders ({orders.length})
          </button>
          <button
            type="button"
            onClick={() => setWorkspaceTab('returns')}
            className={`inline-flex items-center px-3 py-1.5 text-xs font-semibold rounded-lg border ${
              workspaceTab === 'returns'
                ? 'bg-indigo-600 text-white border-indigo-600'
                : 'bg-white text-gray-700 border-gray-200 hover:bg-gray-50'
            }`}
          >
            <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
            Order Returns ({orderReturns.length})
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">{error}</div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg">{notice}</div>
      )}

      {workspaceTab === 'orders' ? (
        <>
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
              <PaginationBar
                page={ordersPage}
                count={ordersCount}
                onPageChange={setOrdersPage}
                disabled={loading}
                label="orders"
              />
            </div>

            {/* Order Detail & Actions */}
            <div className="lg:col-span-7">
              {!selectedOrder ? (
                <div className="p-8 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
                  Select a shop order to view snapshots, items, serial numbers, and fulfillment actions.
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
                        {selectedOrder.branch_code}) · Payment: {selectedOrder.payment_method} (
                        {selectedOrder.payment_status})
                      </p>
                    </div>
                    <div className="text-right">
                      <div className="text-lg font-bold text-gray-900">₹{selectedOrder.total_amount}</div>
                      <div className="text-[11px] text-gray-500">
                        Placed {new Date(selectedOrder.created_at).toLocaleString()}
                      </div>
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
                        {selectedOrder.fulfillment_type === 'DELIVERY'
                          ? 'Shipping Address Snapshot'
                          : 'Store Pickup Snapshot'}
                      </div>
                      {selectedOrder.shipping_address ? (
                        <div className="text-gray-600 mt-0.5">
                          {selectedOrder.shipping_address.recipient_name} ({selectedOrder.shipping_address.phone})
                          <br />
                          {selectedOrder.shipping_address.address_line1}{' '}
                          {selectedOrder.shipping_address.address_line2}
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

                  {/* Items & Assigned Serials */}
                  <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg">
                    {selectedOrder.items.map((it) => {
                      const canAssignItem =
                        Boolean(it.track_serial_numbers) &&
                        it.reserved_quantity > 0 &&
                        ['CONFIRMED', 'PACKED', 'READY_FOR_PICKUP'].includes(selectedOrder.status);
                      const currentDraftIds = serialAssignDrafts[it.id] || [];
                      const currentSerialRefs = it.serials || [];
                      const branchVariantInStock = branchInStockSerials.filter(
                        (s) => s.variant === it.variant_id
                      );
                      const optionMap = new Map<string, { id: string; serial_number: string; status: string }>();
                      for (const ref of currentSerialRefs) {
                        optionMap.set(ref.id, {
                          id: ref.id,
                          serial_number: ref.serial_number,
                          status: 'RESERVED_THIS_ORDER',
                        });
                      }
                      for (const bs of branchVariantInStock) {
                        if (!optionMap.has(bs.id)) {
                          optionMap.set(bs.id, {
                            id: bs.id,
                            serial_number: bs.serial_number,
                            status: bs.status,
                          });
                        }
                      }
                      const serialOptions = Array.from(optionMap.values());

                      return (
                        <div key={it.id} className="p-3 space-y-2 text-xs">
                          <div className="flex justify-between items-start gap-2">
                            <div>
                              <div className="font-medium text-gray-900 flex items-center gap-1.5">
                                <span>{it.product_name}</span>
                                {it.track_serial_numbers && (
                                  <span className="px-1.5 py-0.5 text-[10px] font-medium rounded bg-indigo-50 text-indigo-700 border border-indigo-200">
                                    Serial Tracked
                                  </span>
                                )}
                              </div>
                              <div className="text-gray-500">
                                SKU: <span className="font-mono">{it.sku}</span> · {it.size || '—'} /{' '}
                                {it.color || '—'} · Reserved: {it.reserved_quantity}/{it.quantity}
                              </div>
                            </div>
                            <div className="text-right">
                              <div className="font-semibold">₹{it.line_total}</div>
                              <div className="text-gray-500">
                                {it.quantity} x ₹{it.unit_price}
                              </div>
                            </div>
                          </div>

                          {it.serial_numbers && it.serial_numbers.length > 0 && (
                            <div className="flex flex-wrap items-center gap-1 text-[11px] text-gray-700">
                              <Hash className="w-3 h-3 text-indigo-500" />
                              <span className="text-gray-500">Linked serials:</span>
                              {it.serial_numbers.map((sn) => (
                                <span
                                  key={sn}
                                  className="font-mono px-1.5 py-0.5 bg-indigo-50/60 border border-indigo-200 rounded text-[10px] text-indigo-800"
                                >
                                  {sn}
                                </span>
                              ))}
                            </div>
                          )}

                          {canAssignItem && (
                            <div className="p-2.5 bg-indigo-50/40 border border-indigo-100 rounded-lg space-y-1.5">
                              <div className="flex items-center justify-between text-[11px] font-medium text-indigo-900">
                                <span>
                                  Assign / Swap Exact Units ({currentDraftIds.length}/{it.reserved_quantity} selected)
                                </span>
                                {serialsLoading && <Loader2 className="w-3 h-3 animate-spin" />}
                              </div>
                              {selectedOrder.payment_method === 'ONLINE_PREPAID' &&
                              selectedOrder.payment_status !== 'PAID' ? (
                                <div className="text-[11px] text-amber-700">
                                  Wait for online payment settlement (PAID) before reassigning serials.
                                </div>
                              ) : serialOptions.length === 0 ? (
                                <div className="text-[11px] text-gray-500">No serials found at branch.</div>
                              ) : (
                                <div className="flex flex-wrap gap-1.5">
                                  {serialOptions.map((opt) => {
                                    const checked = currentDraftIds.includes(opt.id);
                                    return (
                                      <label
                                        key={opt.id}
                                        className={`inline-flex items-center gap-1.5 px-2 py-1 rounded border cursor-pointer font-mono text-[11px] ${
                                          checked
                                            ? 'bg-indigo-600 text-white border-indigo-600'
                                            : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
                                        }`}
                                      >
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          onChange={() =>
                                            handleToggleOrderSerial(it.id, opt.id, it.reserved_quantity)
                                          }
                                          className="rounded border-gray-300"
                                        />
                                        <span>{opt.serial_number}</span>
                                      </label>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Standalone Serial Assignment Action */}
                  {['CONFIRMED', 'PACKED', 'READY_FOR_PICKUP'].includes(selectedOrder.status) &&
                    selectedOrder.items.some((it) => it.track_serial_numbers && it.reserved_quantity > 0) &&
                    !(
                      selectedOrder.payment_method === 'ONLINE_PREPAID' &&
                      selectedOrder.payment_status !== 'PAID'
                    ) && (
                      <div className="flex items-center justify-between gap-2 p-2.5 bg-gray-50 border border-gray-200 rounded-lg text-xs">
                        <span className="text-gray-600">
                          You can save serial assignments directly now or automatically when packing/dispatching.
                        </span>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={handleAssignSerials}
                          className="shrink-0 inline-flex items-center px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                        >
                          <Hash className="w-3.5 h-3.5 mr-1" />
                          Assign / Update Serials
                        </button>
                      </div>
                    )}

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

                  {/* Linked Returns */}
                  {selectedOrder.returns && selectedOrder.returns.length > 0 && (
                    <div className="pt-3 border-t border-gray-100 space-y-2 text-xs">
                      <div className="font-semibold text-gray-700">Buyer Returns for this Order</div>
                      {selectedOrder.returns.map((ret) => (
                        <div
                          key={ret.id}
                          className="p-2.5 bg-gray-50 border border-gray-200 rounded-lg flex items-center justify-between gap-2"
                        >
                          <div>
                            <span className="font-mono font-semibold text-gray-900">{ret.return_number}</span>{' '}
                            <span className="text-gray-500">({ret.status})</span> — {ret.reason}
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              setWorkspaceTab('returns');
                              setSelectedReturn(ret);
                            }}
                            className="text-indigo-600 hover:underline font-medium"
                          >
                            Open in Order Returns
                          </button>
                        </div>
                      ))}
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
                          <span className="text-gray-400 shrink-0">
                            {new Date(ev.created_at).toLocaleString()}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </>
      ) : (
        /* ORDER RETURNS TAB */
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              {['', 'REQUESTED', 'INSPECTED', 'COMPLETED', 'CANCELLED'].map((st) => (
                <button
                  key={st || 'ALL'}
                  type="button"
                  onClick={() => setReturnStatusFilter(st)}
                  className={`px-2.5 py-1 text-xs font-medium rounded-lg border ${
                    returnStatusFilter === st
                      ? 'bg-indigo-600 text-white border-indigo-600'
                      : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50'
                  }`}
                >
                  {st || 'ALL'}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-2.5" />
                <input
                  type="text"
                  value={returnSearch}
                  onChange={(e) => setReturnSearch(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && setAppliedReturnSearch(returnSearch)}
                  placeholder="Search return # / order #..."
                  className="pl-8 pr-3 py-1.5 border border-gray-300 rounded-lg text-xs"
                />
              </div>
              <button
                type="button"
                onClick={() => {
                  if (appliedReturnSearch !== returnSearch) {
                    setAppliedReturnSearch(returnSearch);
                  } else {
                    loadOrderReturns();
                  }
                }}
                className="p-1.5 border border-gray-300 rounded-lg hover:bg-gray-50"
                title="Refresh Returns"
              >
                <RefreshCw className="w-3.5 h-3.5 text-gray-600" />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Return Queue */}
            <div className="lg:col-span-5 space-y-2.5">
              {returnsLoading ? (
                <div className="flex items-center text-sm text-gray-500 py-6">
                  <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Loading order returns...
                </div>
              ) : orderReturns.length === 0 ? (
                <div className="p-6 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
                  No marketplace order returns found.
                </div>
              ) : (
                orderReturns.map((ret) => (
                  <button
                    key={ret.id}
                    type="button"
                    onClick={() => setSelectedReturn(ret)}
                    className={`w-full text-left p-3.5 rounded-xl border transition-all ${
                      selectedReturn?.id === ret.id
                        ? 'border-indigo-500 bg-indigo-50/40'
                        : 'border-gray-200 hover:border-gray-300 bg-white'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-bold text-xs text-gray-900">{ret.return_number}</span>
                      <span
                        className={`px-2 py-0.5 text-[10px] font-semibold rounded-full border ${
                          RETURN_BADGE[ret.status] || RETURN_BADGE.REQUESTED
                        }`}
                      >
                        {ret.status}
                      </span>
                    </div>
                    <div className="text-xs text-gray-700 mt-1">
                      Order: <span className="font-mono">{ret.shop_order_number}</span> · Branch:{' '}
                      {ret.return_branch_code}
                    </div>
                    <div className="text-[11px] text-gray-500 mt-0.5 truncate">{ret.reason}</div>
                  </button>
                ))
              )}
              <PaginationBar
                page={returnsPage}
                count={returnsCount}
                onPageChange={setReturnsPage}
                disabled={returnsLoading}
                label="returns"
              />
            </div>

            {/* Return Inspection & Completion */}
            <div className="lg:col-span-7">
              {!selectedReturn ? (
                <div className="p-8 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
                  Select an order return to inspect returned units or serial numbers and finalize stock.
                </div>
              ) : (
                <div className="p-5 bg-white border border-gray-200 rounded-xl space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-gray-100 pb-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <h6 className="font-mono font-bold text-base text-gray-900">
                          {selectedReturn.return_number}
                        </h6>
                        <span
                          className={`px-2.5 py-0.5 text-xs font-semibold rounded-full border ${
                            RETURN_BADGE[selectedReturn.status] || RETURN_BADGE.REQUESTED
                          }`}
                        >
                          {selectedReturn.status}
                        </span>
                      </div>
                      <p className="text-xs text-gray-500 mt-0.5">
                        Shop Order: {selectedReturn.shop_order_number} · Return Branch:{' '}
                        {selectedReturn.return_branch_code}
                      </p>
                    </div>
                    <div className="text-right text-[11px] text-gray-500">
                      Requested {new Date(selectedReturn.created_at).toLocaleString()}
                    </div>
                  </div>

                  <div className="p-3 bg-gray-50 border border-gray-100 rounded-lg text-xs space-y-1">
                    <div>
                      <span className="font-semibold text-gray-700">Reason: </span>
                      <span className="text-gray-900">{selectedReturn.reason}</span>
                    </div>
                    {selectedReturn.notes && (
                      <div>
                        <span className="font-semibold text-gray-700">Buyer Notes: </span>
                        <span className="text-gray-700">{selectedReturn.notes}</span>
                      </div>
                    )}
                    {selectedReturn.inspected_by_email && (
                      <div className="text-gray-500">
                        Inspected by {selectedReturn.inspected_by_email}
                        {selectedReturn.completed_by_email
                          ? ` · Completed by ${selectedReturn.completed_by_email}`
                          : ''}
                      </div>
                    )}
                  </div>

                  {/* Line Items / Per-Serial Dispositions */}
                  <div className="space-y-3">
                    {selectedReturn.items.map((ri) => {
                      const canEditInspection = ['REQUESTED', 'INSPECTED'].includes(selectedReturn.status);
                      const isSerialized = Boolean(ri.track_serial_numbers && ri.serials && ri.serials.length > 0);
                      const serDraft = returnSerialDispDrafts[ri.id] || {};
                      const qd = returnQtyDrafts[ri.id] || {
                        qty_restock: ri.qty_restock,
                        qty_quarantine: ri.qty_quarantine,
                        qty_damaged: ri.qty_damaged,
                        notes: ri.notes || '',
                      };

                      return (
                        <div key={ri.id} className="p-3 border border-gray-200 rounded-lg space-y-2 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <div>
                              <span className="font-semibold text-gray-900">{ri.product_name}</span>{' '}
                              <span className="font-mono text-gray-500">({ri.sku})</span>
                              {isSerialized && (
                                <span className="ml-1.5 px-1.5 py-0.5 text-[10px] font-medium rounded bg-indigo-50 text-indigo-700 border border-indigo-200">
                                  Serialized
                                </span>
                              )}
                            </div>
                            <span className="font-medium text-gray-700">Qty: {ri.quantity}</span>
                          </div>

                          {isSerialized ? (
                            <div className="space-y-1.5">
                              {ri.serials?.map((rs) => {
                                const rowDraft = serDraft[rs.serial_id] || {
                                  disposition: (rs.disposition || 'RESTOCK_SELLABLE') as OrderReturnDisposition,
                                  notes: rs.notes || '',
                                };
                                return (
                                  <div
                                    key={rs.id}
                                    className="grid grid-cols-1 md:grid-cols-12 gap-2 items-center bg-gray-50 p-2 rounded border border-gray-100"
                                  >
                                    <div className="md:col-span-4 font-mono font-semibold text-gray-900">
                                      {rs.serial_number}
                                    </div>
                                    <div className="md:col-span-4">
                                      <select
                                        disabled={!canEditInspection || busy}
                                        value={rowDraft.disposition}
                                        onChange={(e) => {
                                          const disp = e.target.value as OrderReturnDisposition;
                                          setReturnSerialDispDrafts((prev) => ({
                                            ...prev,
                                            [ri.id]: {
                                              ...(prev[ri.id] || {}),
                                              [rs.serial_id]: {
                                                ...rowDraft,
                                                disposition: disp,
                                              },
                                            },
                                          }));
                                        }}
                                        className="w-full px-2 py-1 border border-gray-300 rounded bg-white text-xs"
                                      >
                                        <option value="RESTOCK_SELLABLE">RESTOCK_SELLABLE</option>
                                        <option value="QUARANTINE_REVIEW">QUARANTINE_REVIEW</option>
                                        {canCancelOrders && (
                                          <option value="DAMAGED_UNSELLABLE">DAMAGED_UNSELLABLE (Mgr)</option>
                                        )}
                                      </select>
                                    </div>
                                    <div className="md:col-span-4">
                                      <input
                                        type="text"
                                        disabled={!canEditInspection || busy}
                                        value={rowDraft.notes}
                                        onChange={(e) => {
                                          const val = e.target.value;
                                          setReturnSerialDispDrafts((prev) => ({
                                            ...prev,
                                            [ri.id]: {
                                              ...(prev[ri.id] || {}),
                                              [rs.serial_id]: {
                                                ...rowDraft,
                                                notes: val,
                                              },
                                            },
                                          }));
                                        }}
                                        placeholder="Serial condition notes..."
                                        className="w-full px-2 py-1 border border-gray-300 rounded bg-white text-xs"
                                      />
                                    </div>
                                  </div>
                                );
                              })}
                            </div>
                          ) : (
                            <div className="grid grid-cols-3 gap-2 pt-1">
                              <label className="space-y-1">
                                <span className="text-[11px] text-gray-600">Restock Sellable</span>
                                <input
                                  type="number"
                                  min={0}
                                  max={ri.quantity}
                                  disabled={!canEditInspection || busy}
                                  value={qd.qty_restock}
                                  onChange={(e) => {
                                    const val = Math.max(0, Number(e.target.value) || 0);
                                    setReturnQtyDrafts((prev) => ({
                                      ...prev,
                                      [ri.id]: { ...qd, qty_restock: val },
                                    }));
                                  }}
                                  className="w-full px-2 py-1 border border-gray-300 rounded bg-white"
                                />
                              </label>
                              <label className="space-y-1">
                                <span className="text-[11px] text-gray-600">Quarantine Review</span>
                                <input
                                  type="number"
                                  min={0}
                                  max={ri.quantity}
                                  disabled={!canEditInspection || busy}
                                  value={qd.qty_quarantine}
                                  onChange={(e) => {
                                    const val = Math.max(0, Number(e.target.value) || 0);
                                    setReturnQtyDrafts((prev) => ({
                                      ...prev,
                                      [ri.id]: { ...qd, qty_quarantine: val },
                                    }));
                                  }}
                                  className="w-full px-2 py-1 border border-gray-300 rounded bg-white"
                                />
                              </label>
                              <label className="space-y-1">
                                <span className="text-[11px] text-gray-600">Damaged (Mgr)</span>
                                <input
                                  type="number"
                                  min={0}
                                  max={ri.quantity}
                                  disabled={!canEditInspection || busy || !canCancelOrders}
                                  value={qd.qty_damaged}
                                  onChange={(e) => {
                                    const val = Math.max(0, Number(e.target.value) || 0);
                                    setReturnQtyDrafts((prev) => ({
                                      ...prev,
                                      [ri.id]: { ...qd, qty_damaged: val },
                                    }));
                                  }}
                                  className="w-full px-2 py-1 border border-gray-300 rounded bg-white disabled:bg-gray-100"
                                />
                              </label>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {['REQUESTED', 'INSPECTED'].includes(selectedReturn.status) && (
                    <div className="space-y-3 pt-2 border-t border-gray-100">
                      <div>
                        <label className="block text-xs font-semibold text-gray-700 mb-1">
                          Seller Inspection Notes
                        </label>
                        <textarea
                          rows={2}
                          value={returnInspectionNotes}
                          onChange={(e) => setReturnInspectionNotes(e.target.value)}
                          placeholder="Overall inspection findings..."
                          className="w-full px-3 py-2 border border-gray-300 rounded-lg text-xs"
                        />
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={handleInspectOrderReturn}
                          className="inline-flex items-center px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                        >
                          {busy && <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />}
                          Submit Inspection
                        </button>

                        {selectedReturn.status === 'INSPECTED' && (
                          <button
                            type="button"
                            disabled={busy || !canCancelOrders}
                            onClick={handleCompleteOrderReturn}
                            title={
                              canCancelOrders
                                ? 'Complete return & apply stock restock/damage dispositions'
                                : 'Manager role required to complete order returns'
                            }
                            className="inline-flex items-center px-3 py-1.5 bg-green-600 hover:bg-green-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                            Complete Return & Apply Stock
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
};
