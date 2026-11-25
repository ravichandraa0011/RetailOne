import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeftRight,
  Boxes,
  CheckCircle2,
  CornerUpLeft,
  History,
  Loader2,
  PackagePlus,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Truck,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Branch, Shop } from '../shops/types';
import { BranchTransfer, PaginatedResponse, StockMovement, StockSummaryItem } from './types';

interface InventoryWorkspaceProps {
  shop: Shop;
  branches: Branch[];
  activeBranch: Branch | null;
  isShopWideManager: boolean;
  isCurrentBranchManager: boolean;
  onSelectBranch: (branch: Branch | null) => void;
}

const TRANSFER_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  DISPATCHED: 'bg-blue-50 text-blue-700 border-blue-200',
  RECEIVED: 'bg-green-50 text-green-700 border-green-200',
  RETURNED: 'bg-purple-50 text-purple-700 border-purple-200',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
};

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `inv-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
};

const extractErr = (err: any, fallback: string) => {
  const data = err?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data.non_field_errors === 'string') return data.non_field_errors;
  if (Array.isArray(data.non_field_errors)) return data.non_field_errors[0];
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val)) return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const InventoryWorkspace: React.FC<InventoryWorkspaceProps> = ({
  shop,
  branches,
  activeBranch,
  isShopWideManager,
  isCurrentBranchManager,
  onSelectBranch,
}) => {
  const [prevShopId, setPrevShopId] = useState(shop.id);
  const [subTab, setSubTab] = useState<'stock' | 'transfers' | 'movements'>('stock');
  const [stockItems, setStockItems] = useState<StockSummaryItem[]>([]);
  const [stockCount, setStockCount] = useState(0);
  const [stockPage, setStockPage] = useState(1);
  const [transfers, setTransfers] = useState<BranchTransfer[]>([]);
  const [transfersCount, setTransfersCount] = useState(0);
  const [transfersPage, setTransfersPage] = useState(1);
  const [movements, setMovements] = useState<StockMovement[]>([]);
  const [movementsCount, setMovementsCount] = useState(0);
  const [movementsPage, setMovementsPage] = useState(1);

  if (shop.id !== prevShopId) {
    setPrevShopId(shop.id);
    setStockPage(1);
    setTransfersPage(1);
    setMovementsPage(1);
  }

  const [searchQuery, setSearchQuery] = useState('');
  const [inStockOnly, setInStockOnly] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Receipt form state
  const [showReceiptForm, setShowReceiptForm] = useState(false);
  const [receiptType, setReceiptType] = useState<'PURCHASE_RECEIPT' | 'OPENING_STOCK'>(
    shop.status === 'PENDING_SETUP' ? 'OPENING_STOCK' : 'PURCHASE_RECEIPT'
  );
  const [receiptVariantId, setReceiptVariantId] = useState('');
  const [receiptQty, setReceiptQty] = useState('1');
  const [receiptRef, setReceiptRef] = useState('');
  const [receiptReason, setReceiptReason] = useState('');

  // Adjustment form state
  const [showAdjustForm, setShowAdjustForm] = useState(false);
  const [adjType, setAdjType] = useState<
    'PHYSICAL_COUNT' | 'DAMAGE' | 'LOSS' | 'FOUND' | 'CORRECTION'
  >('PHYSICAL_COUNT');
  const [adjVariantId, setAdjVariantId] = useState('');
  const [adjQty, setAdjQty] = useState('0');
  const [adjReason, setAdjReason] = useState('');
  const [adjRef, setAdjRef] = useState('');

  // Transfer create state
  const [showTransferForm, setShowTransferForm] = useState(false);
  const [trfSourceId, setTrfSourceId] = useState('');
  const [trfDestId, setTrfDestId] = useState('');
  const [trfVariantId, setTrfVariantId] = useState('');
  const [trfQty, setTrfQty] = useState('1');
  const [trfNotes, setTrfNotes] = useState('');

  // Recovery redirect state
  const [redirectTransferId, setRedirectTransferId] = useState<string | null>(null);
  const [redirectBranchId, setRedirectBranchId] = useState('');
  const [redirectReason, setRedirectReason] = useState('');

  const shopWritable = shop.status !== 'INACTIVE' && shop.status !== 'SUSPENDED';
  const canWriteBranch =
    shopWritable &&
    Boolean(activeBranch) &&
    (isShopWideManager || (shop.status === 'ACTIVE' && isCurrentBranchManager));
  const canCreateTransfers =
    shop.status === 'ACTIVE' && (isShopWideManager || isCurrentBranchManager);
  const canRecoverTransfers = shop.status === 'ACTIVE' && isShopWideManager;

  const loadInventory = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const stockParams: Record<string, string | number> = { page: stockPage, page_size: 50 };
      if (searchQuery.trim()) stockParams.search = searchQuery.trim();
      if (inStockOnly) stockParams.in_stock_only = 'true';

      const stockUrl = activeBranch
        ? `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/`
        : `/api/v1/shops/${shop.id}/inventory/summary/`;

      const trfParams: Record<string, number> = { page: transfersPage, page_size: 50 };
      const movParams: Record<string, string | number> = { page: movementsPage, page_size: 50 };
      if (activeBranch) movParams.branch = activeBranch.id;
      if (searchQuery.trim()) movParams.search = searchQuery.trim();

      const [stockRes, trfRes, movRes] = await Promise.all([
        apiClient.get<PaginatedResponse<StockSummaryItem>>(stockUrl, { params: stockParams }),
        apiClient.get<PaginatedResponse<BranchTransfer>>(
          `/api/v1/shops/${shop.id}/inventory/transfers/`,
          { params: trfParams }
        ),
        apiClient.get<PaginatedResponse<StockMovement>>(
          `/api/v1/shops/${shop.id}/inventory/movements/`,
          { params: movParams }
        ),
      ]);

      setStockItems(stockRes.data.results);
      setStockCount(stockRes.data.count);
      setTransfers(trfRes.data.results);
      setTransfersCount(trfRes.data.count);
      setMovements(movRes.data.results);
      setMovementsCount(movRes.data.count);
    } catch (err: any) {
      setError(extractErr(err, 'Failed to load inventory data.'));
    } finally {
      setIsLoading(false);
    }
  }, [shop.id, activeBranch, searchQuery, inStockOnly, stockPage, transfersPage, movementsPage]);

  useEffect(() => {
    loadInventory();
  }, [loadInventory]);

  const handleRecordReceipt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeBranch || !canWriteBranch || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/receipts/`,
        {
          receipt_type: shop.status === 'PENDING_SETUP' ? 'OPENING_STOCK' : receiptType,
          reference_code: receiptRef,
          reason: receiptReason,
          items: [{ variant_id: receiptVariantId, quantity: Number(receiptQty) }],
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setShowReceiptForm(false);
      setReceiptQty('1');
      setReceiptRef('');
      setReceiptReason('');
      await loadInventory();
      setNotice('Stock receipt recorded cleanly.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to record stock receipt.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRecordAdjustment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeBranch || !canWriteBranch || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, any> = {
        adjustment_type: adjType,
        variant_id: adjVariantId,
        reason: adjReason,
        reference_code: adjRef,
      };
      if (adjType === 'PHYSICAL_COUNT') {
        payload.counted_quantity = Number(adjQty);
      } else {
        payload.quantity = Number(adjQty);
      }
      await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/adjustments/`,
        payload,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setShowAdjustForm(false);
      setAdjReason('');
      setAdjRef('');
      await loadInventory();
      setNotice('Stock adjustment recorded in immutable ledger.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to record stock adjustment.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreateTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canCreateTransfers || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/inventory/transfers/`,
        {
          source_branch_id: trfSourceId,
          destination_branch_id: trfDestId,
          notes: trfNotes,
          items: [{ variant_id: trfVariantId, quantity: Number(trfQty) }],
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setShowTransferForm(false);
      setTrfQty('1');
      setTrfNotes('');
      await loadInventory();
      setNotice('Draft branch transfer created.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to create branch transfer.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleTransferAction = async (
    transferId: string,
    action: 'dispatch' | 'receive' | 'cancel' | 'return',
    body: Record<string, any> = {}
  ) => {
    if (isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/inventory/transfers/${transferId}/${action}/`,
        body,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await loadInventory();
      setNotice(`Transfer ${action} completed.`);
    } catch (err: any) {
      setError(extractErr(err, `Unable to ${action} transfer.`));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRedirectTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!redirectTransferId || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/inventory/transfers/${redirectTransferId}/redirect/`,
        {
          target_branch_id: redirectBranchId,
          reason: redirectReason,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setRedirectTransferId(null);
      setRedirectBranchId('');
      setRedirectReason('');
      await loadInventory();
      setNotice('Dispatched transfer redirected and received.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to redirect transfer.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleReverseMovement = async (movementId: string) => {
    if (isSubmitting) return;
    const reason = window.prompt('Enter mandatory reversal reason:');
    if (!reason || !reason.trim()) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/inventory/movements/${movementId}/reverse/`,
        { reason: reason.trim() },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await loadInventory();
      setNotice('Compensating movement reversal recorded.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to reverse movement.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const eligibleActiveSkus = stockItems.filter((s) => s.is_active && s.product_status === 'ACTIVE');

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">
          {error}
        </div>
      )}
      {notice && (
        <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-700 text-sm rounded-lg">
          {notice}
        </div>
      )}

      {/* Sub-navigation & Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center space-x-2">
          <button
            type="button"
            onClick={() => setSubTab('stock')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'stock'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <Boxes className="w-3.5 h-3.5" />
            <span>Stock Levels</span>
          </button>
          <button
            type="button"
            onClick={() => setSubTab('transfers')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'transfers'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <ArrowLeftRight className="w-3.5 h-3.5" />
            <span>Transfers ({transfersCount})</span>
          </button>
          <button
            type="button"
            onClick={() => setSubTab('movements')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'movements'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <History className="w-3.5 h-3.5" />
            <span>Movement Ledger ({movementsCount})</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={activeBranch?.id || ''}
            onChange={(e) => {
              const found = branches.find((b) => b.id === e.target.value) || null;
              onSelectBranch(found);
              setStockPage(1);
              setMovementsPage(1);
            }}
            className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
          >
            <option value="">All Permitted Branches (Summary)</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name} ({b.code}) · {b.status}
              </option>
            ))}
          </select>

          <div className="relative">
            <Search className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-2" />
            <input
              type="text"
              placeholder="Search SKU or product..."
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
                setStockPage(1);
                setMovementsPage(1);
              }}
              className="pl-8 pr-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
            />
          </div>

          <button
            type="button"
            onClick={loadInventory}
            className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* STOCK LEVELS TAB */}
      {subTab === 'stock' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="inline-flex items-center space-x-2 text-xs text-gray-600">
              <input
                type="checkbox"
                checked={inStockOnly}
                onChange={(e) => {
                  setInStockOnly(e.target.checked);
                  setStockPage(1);
                }}
              />
              <span>In-stock SKUs only (uncheck to show zero-stock SKUs)</span>
            </label>

            <div className="flex items-center space-x-2">
              {canWriteBranch && (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      setShowReceiptForm((v) => !v);
                      setShowAdjustForm(false);
                    }}
                    className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
                  >
                    <PackagePlus className="w-3.5 h-3.5" />
                    <span>Receive Stock</span>
                  </button>
                  {shop.status === 'ACTIVE' && (
                    <button
                      type="button"
                      onClick={() => {
                        setShowAdjustForm((v) => !v);
                        setShowReceiptForm(false);
                      }}
                      className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium border border-gray-300 rounded-lg hover:bg-gray-50"
                    >
                      <SlidersHorizontal className="w-3.5 h-3.5" />
                      <span>Adjust Stock</span>
                    </button>
                  )}
                </>
              )}
              {!activeBranch && shopWritable && (
                <span className="text-xs text-gray-500">Select a branch to record receipts or adjustments.</span>
              )}
            </div>
          </div>

          {/* Receipt Form */}
          {showReceiptForm && canWriteBranch && activeBranch && (
            <form
              onSubmit={handleRecordReceipt}
              className="bg-gray-50 border border-gray-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-5 gap-3 items-end"
            >
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Receipt Type</label>
                <select
                  value={shop.status === 'PENDING_SETUP' ? 'OPENING_STOCK' : receiptType}
                  onChange={(e) => setReceiptType(e.target.value as 'PURCHASE_RECEIPT' | 'OPENING_STOCK')}
                  disabled={shop.status === 'PENDING_SETUP'}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="PURCHASE_RECEIPT">Purchase Receipt</option>
                  <option value="OPENING_STOCK">Opening Stock</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Variant / SKU *</label>
                <select
                  required
                  value={receiptVariantId}
                  onChange={(e) => setReceiptVariantId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Select SKU...</option>
                  {eligibleActiveSkus.map((s) => (
                    <option key={s.variant_id} value={s.variant_id}>
                      {s.sku} ({s.product_name} · {s.size}/{s.color})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Quantity *</label>
                <input
                  type="number"
                  min={1}
                  required
                  value={receiptQty}
                  onChange={(e) => setReceiptQty(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Reference / Note</label>
                <input
                  type="text"
                  placeholder="PO-1024 / Note"
                  value={receiptRef}
                  onChange={(e) => {
                    setReceiptRef(e.target.value);
                    setReceiptReason(e.target.value);
                  }}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <button
                type="submit"
                disabled={isSubmitting || !receiptVariantId}
                className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
              >
                Post Receipt ({activeBranch.code})
              </button>
            </form>
          )}

          {/* Adjustment Form */}
          {showAdjustForm && canWriteBranch && activeBranch && (
            <form
              onSubmit={handleRecordAdjustment}
              className="bg-gray-50 border border-gray-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-5 gap-3 items-end"
            >
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Adjustment Type</label>
                <select
                  value={adjType}
                  onChange={(e) => setAdjType(e.target.value as any)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="PHYSICAL_COUNT">Physical Count</option>
                  <option value="DAMAGE">Damage (-)</option>
                  <option value="LOSS">Loss / Shrinkage (-)</option>
                  <option value="FOUND">Found Stock (+)</option>
                  <option value="CORRECTION">Manual Correction (+/-)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Variant / SKU *</label>
                <select
                  required
                  value={adjVariantId}
                  onChange={(e) => setAdjVariantId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Select SKU...</option>
                  {stockItems.map((s) => (
                    <option key={s.variant_id} value={s.variant_id}>
                      {s.sku} (On Hand: {s.on_hand})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">
                  {adjType === 'PHYSICAL_COUNT' ? 'Counted Qty *' : 'Delta / Qty *'}
                </label>
                <input
                  type="number"
                  required
                  min={adjType === 'CORRECTION' ? undefined : adjType === 'PHYSICAL_COUNT' ? 0 : 1}
                  value={adjQty}
                  onChange={(e) => setAdjQty(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Reason *</label>
                <input
                  type="text"
                  required
                  placeholder="Audit / Damage reason..."
                  value={adjReason}
                  onChange={(e) => setAdjReason(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <button
                type="submit"
                disabled={isSubmitting || !adjVariantId || !adjReason.trim()}
                className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
              >
                Post Adjustment
              </button>
            </form>
          )}

          {/* Stock Table */}
          {isLoading && stockItems.length === 0 ? (
            <div className="flex items-center justify-center py-10 text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin mr-2" />
              Loading stock levels...
            </div>
          ) : stockItems.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No matching SKUs found. Create active products/variants in the Catalog tab first.
            </div>
          ) : (
            <div className="overflow-x-auto border border-gray-200 rounded-xl bg-white">
              <table className="min-w-full text-xs">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="text-left px-3 py-2.5 font-medium">SKU</th>
                    <th className="text-left px-3 py-2.5 font-medium">Product</th>
                    <th className="text-left px-3 py-2.5 font-medium">Size / Color</th>
                    <th className="text-right px-3 py-2.5 font-medium">On Hand</th>
                    <th className="text-right px-3 py-2.5 font-medium">Reserved</th>
                    <th className="text-right px-3 py-2.5 font-medium">Available</th>
                    <th className="text-right px-3 py-2.5 font-medium">Incoming</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {stockItems.map((item) => (
                    <tr key={item.variant_id}>
                      <td className="px-3 py-2 font-mono text-gray-900">{item.sku}</td>
                      <td className="px-3 py-2 text-gray-800">{item.product_name}</td>
                      <td className="px-3 py-2 text-gray-600">
                        {item.size} / {item.color}
                      </td>
                      <td className="px-3 py-2 text-right font-semibold text-gray-900">
                        {item.on_hand}
                      </td>
                      <td className="px-3 py-2 text-right text-gray-500">{item.reserved}</td>
                      <td
                        className={`px-3 py-2 text-right font-semibold ${
                          item.available > 0 ? 'text-emerald-700' : 'text-gray-400'
                        }`}
                      >
                        {item.available}
                      </td>
                      <td className="px-3 py-2 text-right text-blue-600">{item.incoming}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {stockCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {stockCount} SKUs</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={stockPage <= 1}
                  onClick={() => setStockPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={stockPage * 50 >= stockCount}
                  onClick={() => setStockPage((p) => p + 1)}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* TRANSFERS TAB */}
      {subTab === 'transfers' && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <p className="text-xs text-gray-500">
              Intra-shop stock transfers deduct source on dispatch and credit destination on receipt.
            </p>
            {canCreateTransfers && branches.length >= 2 && (
              <button
                type="button"
                onClick={() => setShowTransferForm((v) => !v)}
                className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
              >
                <Truck className="w-3.5 h-3.5" />
                <span>New Transfer</span>
              </button>
            )}
          </div>

          {showTransferForm && canCreateTransfers && (
            <form
              onSubmit={handleCreateTransfer}
              className="bg-gray-50 border border-gray-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-5 gap-3 items-end"
            >
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Source Branch *</label>
                <select
                  required
                  value={trfSourceId}
                  onChange={(e) => setTrfSourceId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Source...</option>
                  {branches
                    .filter((b) => b.status === 'ACTIVE')
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.code})
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Destination Branch *</label>
                <select
                  required
                  value={trfDestId}
                  onChange={(e) => setTrfDestId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Destination...</option>
                  {branches
                    .filter((b) => b.status === 'ACTIVE' && b.id !== trfSourceId)
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.code})
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Variant / SKU *</label>
                <select
                  required
                  value={trfVariantId}
                  onChange={(e) => setTrfVariantId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Select SKU...</option>
                  {eligibleActiveSkus.map((s) => (
                    <option key={s.variant_id} value={s.variant_id}>
                      {s.sku} ({s.product_name})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Qty *</label>
                <input
                  type="number"
                  min={1}
                  required
                  value={trfQty}
                  onChange={(e) => setTrfQty(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <button
                type="submit"
                disabled={isSubmitting || !trfSourceId || !trfDestId || !trfVariantId}
                className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
              >
                Create Draft
              </button>
            </form>
          )}

          {redirectTransferId && canRecoverTransfers && (
            <form
              onSubmit={handleRedirectTransfer}
              className="bg-amber-50 border border-amber-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-4 gap-3 items-end"
            >
              <div>
                <label className="block text-xs font-medium text-gray-700 mb-1">
                  Target Active Branch *
                </label>
                <select
                  required
                  value={redirectBranchId}
                  onChange={(e) => setRedirectBranchId(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                >
                  <option value="">Select active branch...</option>
                  {branches
                    .filter((b) => b.status === 'ACTIVE')
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.code})
                      </option>
                    ))}
                </select>
              </div>
              <div className="md:col-span-2">
                <label className="block text-xs font-medium text-gray-700 mb-1">Recovery Reason *</label>
                <input
                  type="text"
                  required
                  placeholder="Destination offline; redirecting shipment..."
                  value={redirectReason}
                  onChange={(e) => setRedirectReason(e.target.value)}
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
              <div className="flex space-x-2">
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-3 py-1.5 text-xs font-medium bg-amber-600 text-white rounded-lg"
                >
                  Redirect &amp; Receive
                </button>
                <button
                  type="button"
                  onClick={() => setRedirectTransferId(null)}
                  className="px-2.5 py-1.5 text-xs text-gray-600"
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          {transfers.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No branch transfers recorded yet.
            </div>
          ) : (
            <div className="space-y-2.5">
              {transfers.map((trf) => (
                <div
                  key={trf.id}
                  className="border border-gray-200 rounded-xl p-4 bg-white flex flex-wrap items-center justify-between gap-3"
                >
                  <div>
                    <div className="flex items-center space-x-2">
                      <span className="font-mono text-xs font-bold text-gray-900">
                        {trf.transfer_number}
                      </span>
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                          TRANSFER_BADGE[trf.status] || ''
                        }`}
                      >
                        {trf.status}
                      </span>
                    </div>
                    <p className="text-xs text-gray-700 mt-1">
                      {trf.source_branch_name} ({trf.source_branch_code}) →{' '}
                      {trf.destination_branch_name} ({trf.destination_branch_code})
                      {trf.received_branch_code &&
                        trf.received_branch !== trf.destination_branch &&
                        ` · Landed at ${trf.received_branch_code}`}
                    </p>
                    <p className="text-[11px] text-gray-500 mt-0.5">
                      Items: {trf.items.map((it) => `${it.sku} × ${it.quantity}`).join(', ')}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {trf.status === 'DRAFT' && canCreateTransfers && (
                      <>
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => handleTransferAction(trf.id, 'dispatch')}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700"
                        >
                          <Truck className="w-3.5 h-3.5" />
                          <span>Dispatch</span>
                        </button>
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() =>
                            handleTransferAction(trf.id, 'cancel', { reason: 'Cancelled via UI' })
                          }
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-red-200 text-red-700 rounded-lg hover:bg-red-50"
                        >
                          <XCircle className="w-3.5 h-3.5" />
                          <span>Cancel</span>
                        </button>
                      </>
                    )}
                    {trf.status === 'DISPATCHED' && canCreateTransfers && (
                      <button
                        type="button"
                        disabled={isSubmitting}
                        onClick={() => handleTransferAction(trf.id, 'receive')}
                        className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-green-600 text-white rounded-lg hover:bg-green-700"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Receive</span>
                      </button>
                    )}
                    {trf.status === 'DISPATCHED' && canRecoverTransfers && (
                      <>
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => {
                            const rsn = window.prompt('Return-to-source reason:');
                            if (rsn && rsn.trim()) {
                              handleTransferAction(trf.id, 'return', { reason: rsn.trim() });
                            }
                          }}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-purple-200 text-purple-700 rounded-lg hover:bg-purple-50"
                        >
                          <CornerUpLeft className="w-3.5 h-3.5" />
                          <span>Return</span>
                        </button>
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => setRedirectTransferId(trf.id)}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-amber-300 text-amber-800 rounded-lg hover:bg-amber-50"
                        >
                          <ArrowLeftRight className="w-3.5 h-3.5" />
                          <span>Redirect</span>
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {transfersCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {transfersCount} transfers</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={transfersPage <= 1}
                  onClick={() => setTransfersPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={transfersPage * 50 >= transfersCount}
                  onClick={() => setTransfersPage((p) => p + 1)}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* MOVEMENT LEDGER TAB */}
      {subTab === 'movements' && (
        <div className="space-y-3">
          {movements.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No stock movements recorded yet.
            </div>
          ) : (
            <div className="overflow-x-auto border border-gray-200 rounded-xl bg-white">
              <table className="min-w-full text-xs">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="text-left px-3 py-2 font-medium">When</th>
                    <th className="text-left px-3 py-2 font-medium">Branch</th>
                    <th className="text-left px-3 py-2 font-medium">SKU</th>
                    <th className="text-left px-3 py-2 font-medium">Type</th>
                    <th className="text-right px-3 py-2 font-medium">Delta</th>
                    <th className="text-right px-3 py-2 font-medium">Balance</th>
                    <th className="text-left px-3 py-2 font-medium">Reason / Ref</th>
                    <th className="text-left px-3 py-2 font-medium">Actor</th>
                    {(isShopWideManager || isCurrentBranchManager) && shop.status === 'ACTIVE' && (
                      <th className="text-right px-3 py-2 font-medium">Action</th>
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {movements.map((mv) => {
                    const eligibleForReversal =
                      !mv.reversal_movement_id &&
                      !['TRANSFER_OUT', 'TRANSFER_IN', 'REVERSAL_IN', 'REVERSAL_OUT'].includes(
                        mv.movement_type
                      );
                    return (
                      <tr key={mv.id}>
                        <td className="px-3 py-2 text-gray-500 whitespace-nowrap">
                          {new Date(mv.created_at).toLocaleString()}
                        </td>
                        <td className="px-3 py-2 font-medium text-gray-800">{mv.branch_code}</td>
                        <td className="px-3 py-2 font-mono text-gray-900">{mv.sku}</td>
                        <td className="px-3 py-2 text-gray-700">{mv.movement_type}</td>
                        <td
                          className={`px-3 py-2 text-right font-semibold ${
                            mv.quantity_delta > 0 ? 'text-emerald-700' : 'text-red-700'
                          }`}
                        >
                          {mv.quantity_delta > 0 ? `+${mv.quantity_delta}` : mv.quantity_delta}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-gray-700">
                          {mv.before_on_hand} → {mv.after_on_hand}
                        </td>
                        <td className="px-3 py-2 text-gray-600 max-w-xs truncate">
                          {mv.reason}
                          {mv.reference_code ? ` (${mv.reference_code})` : ''}
                        </td>
                        <td className="px-3 py-2 text-gray-500">{mv.actor_email}</td>
                        {(isShopWideManager || isCurrentBranchManager) && shop.status === 'ACTIVE' && (
                          <td className="px-3 py-2 text-right">
                            {eligibleForReversal ? (
                              <button
                                type="button"
                                disabled={isSubmitting}
                                onClick={() => handleReverseMovement(mv.id)}
                                className="inline-flex items-center space-x-1 text-xs text-amber-700 hover:underline"
                              >
                                <RotateCcw className="w-3 h-3" />
                                <span>Reverse</span>
                              </button>
                            ) : mv.reversal_movement_id ? (
                              <span className="text-[11px] text-gray-400">Reversed</span>
                            ) : (
                              <span className="text-[11px] text-gray-400">—</span>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {movementsCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {movementsCount} movements</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={movementsPage <= 1}
                  onClick={() => setMovementsPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={movementsPage * 50 >= movementsCount}
                  onClick={() => setMovementsPage((p) => p + 1)}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
