import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  Barcode,
  Boxes,
  CheckCircle2,
  CornerUpLeft,
  Hash,
  History,
  Loader2,
  PackagePlus,
  QrCode,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Truck,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { CodePreviewModal, CodePreviewTarget } from '../catalog/CodePreviewModal';
import { ItemSerialNumber, SerialStatus } from '../catalog/types';
import { Branch, Shop } from '../shops/types';
import {
  BranchSerialReconciliationResponse,
  BranchSerialReconciliationRow,
  BranchTransfer,
  PaginatedResponse,
  StockMovement,
  StockSummaryItem,
} from './types';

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

const parseSerialInput = (raw: string): string[] =>
  raw
    .split(/[\s,;]+/)
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean);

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
  const [subTab, setSubTab] = useState<'stock' | 'transfers' | 'movements' | 'serials'>('stock');
  const [stockItems, setStockItems] = useState<StockSummaryItem[]>([]);
  const [stockCount, setStockCount] = useState(0);
  const [stockPage, setStockPage] = useState(1);
  const [transfers, setTransfers] = useState<BranchTransfer[]>([]);
  const [transfersCount, setTransfersCount] = useState(0);
  const [transfersPage, setTransfersPage] = useState(1);
  const [movements, setMovements] = useState<StockMovement[]>([]);
  const [movementsCount, setMovementsCount] = useState(0);
  const [movementsPage, setMovementsPage] = useState(1);
  const [reconciliationRows, setReconciliationRows] = useState<BranchSerialReconciliationRow[]>([]);
  const [branchSerials, setBranchSerials] = useState<ItemSerialNumber[]>([]);
  const [serialStatusFilter, setSerialStatusFilter] = useState<SerialStatus | ''>('');
  const [serialVariantFilter, setSerialVariantFilter] = useState('');
  const [selectedSerialIds, setSelectedSerialIds] = useState<string[]>([]);
  const [serialActionReason, setSerialActionReason] = useState('');
  const [serialActionRef, setSerialActionRef] = useState('');
  const [regVariantId, setRegVariantId] = useState('');
  const [regQty, setRegQty] = useState('1');
  const [regSerialText, setRegSerialText] = useState('');
  const [regNotes, setRegNotes] = useState('');
  const [regReason, setRegReason] = useState('');
  const [codePreviewTarget, setCodePreviewTarget] = useState<CodePreviewTarget | null>(null);

  if (shop.id !== prevShopId) {
    setPrevShopId(shop.id);
    setStockPage(1);
    setTransfersPage(1);
    setMovementsPage(1);
    setSelectedSerialIds([]);
    setCodePreviewTarget(null);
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
  const [receiptSerialText, setReceiptSerialText] = useState('');
  const [adjSerialText, setAdjSerialText] = useState('');
  const [trfSerialText, setTrfSerialText] = useState('');
  const [dispatchingTransferId, setDispatchingTransferId] = useState<string | null>(null);
  const [dispatchSerialTextByVariant, setDispatchSerialTextByVariant] = useState<Record<string, string>>({});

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

      if (activeBranch) {
        const serialParams: Record<string, string> = { branch_id: activeBranch.id };
        if (serialStatusFilter) serialParams.status = serialStatusFilter;
        if (serialVariantFilter) serialParams.variant_id = serialVariantFilter;
        if (searchQuery.trim()) serialParams.search = searchQuery.trim();
        const [recRes, serRes] = await Promise.all([
          apiClient.get<BranchSerialReconciliationResponse>(
            `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/serial-reconciliation/`
          ),
          apiClient.get<ItemSerialNumber[]>(`/api/v1/shops/${shop.id}/serials/`, {
            params: serialParams,
          }),
        ]);
        setReconciliationRows(recRes.data.results || []);
        setBranchSerials(serRes.data || []);
      } else {
        setReconciliationRows([]);
        setBranchSerials([]);
      }
      setSelectedSerialIds([]);
    } catch (err: any) {
      setError(extractErr(err, 'Failed to load inventory data.'));
    } finally {
      setIsLoading(false);
    }
  }, [
    shop.id,
    activeBranch,
    searchQuery,
    inStockOnly,
    stockPage,
    transfersPage,
    movementsPage,
    serialStatusFilter,
    serialVariantFilter,
  ]);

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
      const parsedSerials = parseSerialInput(receiptSerialText);
      const itemPayload: Record<string, any> = {
        variant_id: receiptVariantId,
        quantity: Number(receiptQty),
      };
      if (parsedSerials.length > 0) {
        itemPayload.serial_numbers = parsedSerials;
      }
      const res = await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/receipts/`,
        {
          receipt_type: shop.status === 'PENDING_SETUP' ? 'OPENING_STOCK' : receiptType,
          reference_code: receiptRef,
          reason: receiptReason,
          items: [itemPayload],
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      const mintedSerials: string[] = res.data?.movements?.[0]?.serial_numbers || [];
      setShowReceiptForm(false);
      setReceiptQty('1');
      setReceiptRef('');
      setReceiptReason('');
      setReceiptSerialText('');
      await loadInventory();
      setNotice(
        mintedSerials.length > 0
          ? `Stock receipt recorded (${mintedSerials.length} serials: ${mintedSerials.slice(0, 4).join(', ')}${mintedSerials.length > 4 ? '...' : ''}).`
          : 'Stock receipt recorded cleanly.'
      );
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
      const parsedSerials = parseSerialInput(adjSerialText);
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
      if (parsedSerials.length > 0) {
        payload.serial_numbers = parsedSerials;
      }
      const res = await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/adjustments/`,
        payload,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      const affectedSerials: string[] = res.data?.movements?.[0]?.serial_numbers || [];
      setShowAdjustForm(false);
      setAdjReason('');
      setAdjRef('');
      setAdjSerialText('');
      await loadInventory();
      setNotice(
        affectedSerials.length > 0
          ? `Stock adjustment recorded (${affectedSerials.length} serials affected).`
          : 'Stock adjustment recorded in immutable ledger.'
      );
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
      const parsedSerials = parseSerialInput(trfSerialText);
      const itemPayload: Record<string, any> = {
        variant_id: trfVariantId,
        quantity: Number(trfQty),
      };
      if (parsedSerials.length > 0) {
        itemPayload.serial_numbers = parsedSerials;
      }
      await apiClient.post(
        `/api/v1/shops/${shop.id}/inventory/transfers/`,
        {
          source_branch_id: trfSourceId,
          destination_branch_id: trfDestId,
          notes: trfNotes,
          items: [itemPayload],
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setShowTransferForm(false);
      setTrfQty('1');
      setTrfNotes('');
      setTrfSerialText('');
      await loadInventory();
      setNotice('Draft branch transfer created.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to create branch transfer.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRegisterBranchSerials = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeBranch || !canWriteBranch || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const parsed = parseSerialInput(regSerialText);
      const payload: Record<string, any> = {
        variant_id: regVariantId,
        notes: regNotes.trim(),
        reason: regReason.trim() || 'Branch serial registration',
      };
      if (parsed.length > 0) {
        payload.serial_numbers = parsed;
      } else {
        payload.quantity = Number(regQty);
      }
      const res = await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/serials/register/`,
        payload,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setRegSerialText('');
      setRegNotes('');
      setRegReason('');
      await loadInventory();
      setNotice(`Registered ${res.data?.registered_count ?? 0} serial(s) at ${activeBranch.code}.`);
    } catch (err: any) {
      setError(extractErr(err, 'Unable to register branch serials.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleBulkSerialLifecycle = async (
    action: 'reserve' | 'release' | 'mark-damaged' | 'restock-returned'
  ) => {
    if (!activeBranch || !canWriteBranch || selectedSerialIds.length === 0 || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, any> = {
        serial_ids: selectedSerialIds,
        reason: serialActionReason.trim(),
        reference_code: serialActionRef.trim(),
      };
      if (action === 'reserve') payload.reference_type = 'MANUAL_HOLD';
      await apiClient.post(
        `/api/v1/shops/${shop.id}/branches/${activeBranch.id}/inventory/serials/${action}/`,
        payload,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedSerialIds([]);
      setSerialActionReason('');
      setSerialActionRef('');
      await loadInventory();
      setNotice(`Completed ${action} for selected serial(s).`);
    } catch (err: any) {
      setError(extractErr(err, `Unable to ${action} selected serials.`));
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
  const unserializedGapRows = reconciliationRows.filter((r) => r.unserialized_on_hand_gap > 0);
  const selectedReceiptSku = eligibleActiveSkus.find((s) => s.variant_id === receiptVariantId) || null;
  const selectedAdjSku = stockItems.find((s) => s.variant_id === adjVariantId) || null;
  const selectedTrfSku = eligibleActiveSkus.find((s) => s.variant_id === trfVariantId) || null;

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
          <button
            type="button"
            onClick={() => setSubTab('serials')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'serials'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <Hash className="w-3.5 h-3.5" />
            <span>
              Serials &amp; Reconciliation
              {unserializedGapRows.length > 0 ? ` (${unserializedGapRows.length} gap)` : ''}
            </span>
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
              {selectedReceiptSku?.track_serial_numbers && (
                <div className="md:col-span-5">
                  <label className="block text-xs font-medium text-indigo-800 mb-1">
                    Serial Numbers for {selectedReceiptSku.sku} (optional — leave blank to auto-mint ITEM-######)
                  </label>
                  <textarea
                    rows={2}
                    placeholder="ITEM-000101, ITEM-000102 (or leave empty to auto-generate)"
                    value={receiptSerialText}
                    onChange={(e) => setReceiptSerialText(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs font-mono border border-indigo-200 rounded-lg bg-white"
                  />
                </div>
              )}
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
              {selectedAdjSku?.track_serial_numbers && (
                <div className="md:col-span-5">
                  <label className="block text-xs font-medium text-indigo-800 mb-1">
                    Serial Numbers for {selectedAdjSku.sku} (required when decreasing / optional auto-mint on increase)
                  </label>
                  <textarea
                    rows={2}
                    placeholder="ITEM-000101, ITEM-000102..."
                    value={adjSerialText}
                    onChange={(e) => setAdjSerialText(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs font-mono border border-indigo-200 rounded-lg bg-white"
                  />
                </div>
              )}
            </form>
          )}

          {activeBranch && unserializedGapRows.length > 0 && (
            <div className="p-3 bg-amber-50 border border-amber-200 rounded-xl flex flex-wrap items-center justify-between gap-2 text-xs text-amber-900">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
                <span>
                  {unserializedGapRows.length} serialized SKU(s) at {activeBranch.code} have on-hand stock missing registered serial numbers.
                </span>
              </div>
              <button
                type="button"
                onClick={() => {
                  setRegVariantId(unserializedGapRows[0].variant_id);
                  setRegQty(String(unserializedGapRows[0].unserialized_on_hand_gap));
                  setSubTab('serials');
                }}
                className="px-2.5 py-1 bg-amber-600 text-white rounded-lg font-medium hover:bg-amber-700"
              >
                Reconcile Serials
              </button>
            </div>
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
            <div className="overflow-x-auto border border-stone-200 rounded-xl bg-white shadow-card">
              <table className="min-w-full text-xs r1-tabular">
                <thead className="bg-stone-50 text-ink-500 border-b border-stone-200">
                  <tr>
                    <th className="text-left px-3.5 py-2.5 font-semibold">SKU</th>
                    <th className="text-left px-3.5 py-2.5 font-semibold">Product</th>
                    <th className="text-left px-3.5 py-2.5 font-semibold">Size / Color</th>
                    <th className="text-left px-3.5 py-2.5 font-semibold">Health</th>
                    <th className="text-right px-3.5 py-2.5 font-semibold">On Hand</th>
                    <th className="text-right px-3.5 py-2.5 font-semibold">Reserved</th>
                    <th className="text-right px-3.5 py-2.5 font-semibold">Available</th>
                    <th className="text-right px-3.5 py-2.5 font-semibold">Incoming</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-100">
                  {stockItems.map((item) => {
                    const healthBadge =
                      item.available <= 0
                        ? { label: 'Out of Stock', cls: 'bg-rose-50 text-rose-700 border-rose-200' }
                        : item.available <= 5
                        ? { label: 'Low Stock', cls: 'bg-amber-50 text-amber-800 border-amber-200' }
                        : { label: 'Healthy', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' };
                    return (
                      <tr key={item.variant_id} className="hover:bg-stone-50/70 transition-colors">
                        <td className="px-3.5 py-2.5 font-mono text-ink-900">
                          <div className="flex items-center gap-1.5">
                            <span>{item.sku}</span>
                            {item.track_serial_numbers && (
                              <span className="px-1.5 py-0.5 text-[10px] font-sans rounded bg-indigo-50 text-indigo-700 border border-indigo-200">
                                Serial
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-3.5 py-2.5 font-medium text-ink-900">{item.product_name}</td>
                        <td className="px-3.5 py-2.5 text-ink-500">
                          {item.size} / {item.color}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <span className={`inline-flex items-center px-2 py-0.5 text-[10px] font-semibold rounded-full border ${healthBadge.cls}`}>
                            {healthBadge.label}
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-semibold text-ink-900">
                          {item.on_hand}
                        </td>
                        <td className="px-3.5 py-2.5 text-right text-ink-500">{item.reserved}</td>
                        <td
                          className={`px-3.5 py-2.5 text-right font-bold ${
                            item.available > 5
                              ? 'text-emerald-700'
                              : item.available > 0
                              ? 'text-amber-700'
                              : 'text-rose-600'
                          }`}
                        >
                          {item.available}
                        </td>
                        <td className="px-3.5 py-2.5 text-right text-sky-700 font-medium">{item.incoming}</td>
                      </tr>
                    );
                  })}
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
              {selectedTrfSku?.track_serial_numbers && (
                <div className="md:col-span-5">
                  <label className="block text-xs font-medium text-indigo-800 mb-1">
                    Serial Numbers to Reserve for {selectedTrfSku.sku} (optional — or select/auto-FIFO at dispatch)
                  </label>
                  <textarea
                    rows={2}
                    placeholder="ITEM-000101, ITEM-000102..."
                    value={trfSerialText}
                    onChange={(e) => setTrfSerialText(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs font-mono border border-indigo-200 rounded-lg bg-white"
                  />
                </div>
              )}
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
              {transfers.map((trf) => {
                const hasSerializedLine = trf.items.some((it) => it.track_serial_numbers);
                const isPickingDispatch = dispatchingTransferId === trf.id;
                return (
                  <div
                    key={trf.id}
                    className="border border-gray-200 rounded-xl p-4 bg-white space-y-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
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
                          Items:{' '}
                          {trf.items
                            .map((it) =>
                              it.serial_numbers && it.serial_numbers.length > 0
                                ? `${it.sku} × ${it.quantity} [${it.serial_numbers.join(', ')}]`
                                : `${it.sku} × ${it.quantity}`
                            )
                            .join('; ')}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {trf.status === 'DRAFT' && canCreateTransfers && (
                          <>
                            <button
                              type="button"
                              disabled={isSubmitting}
                              onClick={() => {
                                if (hasSerializedLine) {
                                  const missingLine = trf.items.find(
                                    (it) =>
                                      it.track_serial_numbers &&
                                      (it.serial_numbers || []).length !== it.quantity
                                  );
                                  if (missingLine) {
                                    const init: Record<string, string> = {};
                                    trf.items.forEach((it) => {
                                      if (it.track_serial_numbers) {
                                        init[it.variant] = (it.serial_numbers || []).join(', ');
                                      }
                                    });
                                    setDispatchSerialTextByVariant(init);
                                    setDispatchingTransferId(trf.id);
                                    setError(
                                      `Serialized item ${missingLine.sku} requires ${missingLine.quantity} serial number(s) before dispatch.`
                                    );
                                    return;
                                  }
                                }
                                handleTransferAction(trf.id, 'dispatch');
                              }}
                              className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                            >
                              <Truck className="w-3.5 h-3.5" />
                              <span>Dispatch</span>
                            </button>
                            {hasSerializedLine && (
                              <button
                                type="button"
                                disabled={isSubmitting}
                                onClick={() => {
                                  if (isPickingDispatch) {
                                    setDispatchingTransferId(null);
                                  } else {
                                    const init: Record<string, string> = {};
                                    trf.items.forEach((it) => {
                                      if (it.track_serial_numbers) {
                                        init[it.variant] = (it.serial_numbers || []).join(', ');
                                      }
                                    });
                                    setDispatchSerialTextByVariant(init);
                                    setDispatchingTransferId(trf.id);
                                  }
                                }}
                                className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-indigo-200 text-indigo-700 rounded-lg hover:bg-indigo-50"
                              >
                                <Hash className="w-3.5 h-3.5" />
                                <span>{isPickingDispatch ? 'Close Serials' : 'Pick Dispatch Serials'}</span>
                              </button>
                            )}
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

                    {trf.status === 'DRAFT' && isPickingDispatch && (
                      <div className="border-t border-gray-100 pt-3 bg-indigo-50/40 rounded-lg p-3 space-y-2">
                        <div className="text-xs font-medium text-indigo-900">
                          Specify exact IN_STOCK serial numbers for each serialized item before dispatching:
                        </div>
                        {trf.items
                          .filter((it) => it.track_serial_numbers)
                          .map((it) => (
                            <div key={it.id} className="grid grid-cols-1 md:grid-cols-4 gap-2 items-center text-xs">
                              <span className="font-mono text-gray-800">
                                {it.sku} (Need {it.quantity})
                              </span>
                              <input
                                type="text"
                                placeholder="ITEM-000101, ITEM-000102..."
                                value={dispatchSerialTextByVariant[it.variant] || ''}
                                onChange={(e) =>
                                  setDispatchSerialTextByVariant((prev) => ({
                                    ...prev,
                                    [it.variant]: e.target.value,
                                  }))
                                }
                                className="md:col-span-3 px-2.5 py-1 text-xs font-mono border border-indigo-200 rounded bg-white"
                              />
                            </div>
                          ))}
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={async () => {
                              const itemsPayload: { variant_id: string; serial_numbers: string[] }[] = [];
                              for (const it of trf.items) {
                                if (!it.track_serial_numbers) continue;
                                const snums = parseSerialInput(dispatchSerialTextByVariant[it.variant] || '');
                                if (snums.length !== it.quantity) {
                                  setError(
                                    `Enter exactly ${it.quantity} IN_STOCK serial number(s) for ${it.sku} (got ${snums.length}).`
                                  );
                                  return;
                                }
                                itemsPayload.push({ variant_id: it.variant, serial_numbers: snums });
                              }
                              await handleTransferAction(
                                trf.id,
                                'dispatch',
                                itemsPayload.length > 0 ? { items: itemsPayload } : {}
                              );
                              setDispatchingTransferId(null);
                            }}
                            className="px-3 py-1 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                          >
                            Confirm Dispatch
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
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
                      ![
                        'TRANSFER_OUT',
                        'TRANSFER_IN',
                        'REVERSAL_IN',
                        'REVERSAL_OUT',
                        'SALE_DEDUCTION',
                        'CUSTOMER_RETURN',
                        'ONLINE_ORDER_OUT',
                      ].includes(mv.movement_type);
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

      {/* SERIALS & RECONCILIATION TAB */}
      {subTab === 'serials' && (
        <div className="space-y-4">
          {!activeBranch ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              Select a specific branch in the top selector to view serial reconciliation, register unserialized on-hand units, or manage branch serial states.
            </div>
          ) : (
            <>
              {/* Serial Reconciliation Summary */}
              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
                <h4 className="text-xs font-semibold text-gray-900 uppercase tracking-wide">
                  Branch Serial Reconciliation — {activeBranch.name} ({activeBranch.code})
                </h4>
                {reconciliationRows.length === 0 ? (
                  <div className="text-xs text-gray-500">
                    No serialized SKUs (products with Track Item Serial Numbers enabled) found.
                  </div>
                ) : (
                  <div className="overflow-x-auto border border-gray-200 rounded-lg">
                    <table className="min-w-full text-xs">
                      <thead className="bg-gray-50 text-gray-600">
                        <tr>
                          <th className="text-left px-3 py-2 font-medium">SKU / Product</th>
                          <th className="text-right px-3 py-2 font-medium">On Hand</th>
                          <th className="text-right px-3 py-2 font-medium">In Stock Serials</th>
                          <th className="text-right px-3 py-2 font-medium">Reserved</th>
                          <th className="text-right px-3 py-2 font-medium">Returned / Damaged / Sold</th>
                          <th className="text-right px-3 py-2 font-medium">Unserialized Gap</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100">
                        {reconciliationRows.map((row) => (
                          <tr key={row.variant_id}>
                            <td className="px-3 py-2">
                              <div className="font-mono text-gray-900">{row.sku}</div>
                              <div className="text-[11px] text-gray-500">{row.product_name}</div>
                            </td>
                            <td className="px-3 py-2 text-right font-semibold">{row.on_hand}</td>
                            <td className="px-3 py-2 text-right">{row.in_stock_serials}</td>
                            <td className="px-3 py-2 text-right">
                              {row.reserved_serials} (Res: {row.reserved})
                            </td>
                            <td className="px-3 py-2 text-right text-gray-600">
                              {row.returned_serials} / {row.damaged_serials} / {row.sold_serials}
                            </td>
                            <td className="px-3 py-2 text-right">
                              {row.is_reconciled ? (
                                <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 text-[11px] font-medium">
                                  Reconciled
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setRegVariantId(row.variant_id);
                                    if (row.unserialized_on_hand_gap > 0) {
                                      setRegQty(String(row.unserialized_on_hand_gap));
                                    }
                                  }}
                                  className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 text-[11px] font-semibold hover:bg-amber-200"
                                >
                                  Gap: {row.unserialized_on_hand_gap} (Register)
                                </button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {/* Register Missing Serials for Unserialized On-Hand Stock */}
              {canWriteBranch && reconciliationRows.length > 0 && (
                <form
                  onSubmit={handleRegisterBranchSerials}
                  className="bg-gray-50 border border-gray-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-5 gap-3 items-end"
                >
                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">Serialized SKU *</label>
                    <select
                      required
                      value={regVariantId}
                      onChange={(e) => setRegVariantId(e.target.value)}
                      className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    >
                      <option value="">Select serialized SKU...</option>
                      {reconciliationRows.map((r) => (
                        <option key={r.variant_id} value={r.variant_id}>
                          {r.sku} (Gap: {r.unserialized_on_hand_gap})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">
                      Quantity (or enter serials)
                    </label>
                    <input
                      type="number"
                      min={1}
                      disabled={parseSerialInput(regSerialText).length > 0}
                      value={regQty}
                      onChange={(e) => setRegQty(e.target.value)}
                      className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">Notes</label>
                    <input
                      type="text"
                      value={regNotes}
                      onChange={(e) => setRegNotes(e.target.value)}
                      placeholder="Optional note"
                      className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">Reason</label>
                    <input
                      type="text"
                      value={regReason}
                      onChange={(e) => setRegReason(e.target.value)}
                      placeholder="Initial serial tagging"
                      className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={isSubmitting || !regVariantId}
                    className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
                  >
                    Register Serials
                  </button>
                  <div className="md:col-span-5">
                    <label className="block text-xs font-medium text-gray-600 mb-1">
                      Manual Serial Numbers (optional — leave blank to auto-generate ITEM-000001)
                    </label>
                    <input
                      type="text"
                      value={regSerialText}
                      onChange={(e) => setRegSerialText(e.target.value)}
                      placeholder="ITEM-000501, ITEM-000502..."
                      className="w-full px-2.5 py-1.5 text-xs font-mono border border-gray-300 rounded-lg bg-white"
                    />
                  </div>
                </form>
              )}

              {/* Branch Serials Ledger & Bulk Actions */}
              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-xs font-semibold text-gray-900 uppercase tracking-wide">
                    Branch Serial Ledger ({branchSerials.length})
                  </h4>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={serialStatusFilter}
                      onChange={(e) => setSerialStatusFilter(e.target.value as SerialStatus | '')}
                      className="px-2 py-1 text-xs border border-gray-300 rounded-lg bg-white"
                    >
                      <option value="">All Statuses</option>
                      <option value="IN_STOCK">IN_STOCK</option>
                      <option value="RESERVED">RESERVED</option>
                      <option value="RETURNED">RETURNED</option>
                      <option value="DAMAGED">DAMAGED</option>
                      <option value="SOLD">SOLD</option>
                    </select>
                    <select
                      value={serialVariantFilter}
                      onChange={(e) => setSerialVariantFilter(e.target.value)}
                      className="px-2 py-1 text-xs border border-gray-300 rounded-lg bg-white"
                    >
                      <option value="">All SKUs</option>
                      {reconciliationRows.map((r) => (
                        <option key={r.variant_id} value={r.variant_id}>
                          {r.sku}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {canWriteBranch && selectedSerialIds.length > 0 && (
                  <div className="bg-indigo-50 border border-indigo-200 rounded-lg p-3 flex flex-wrap items-center gap-2 text-xs">
                    <span className="font-semibold text-indigo-900">
                      {selectedSerialIds.length} selected:
                    </span>
                    <input
                      type="text"
                      value={serialActionRef}
                      onChange={(e) => setSerialActionRef(e.target.value)}
                      placeholder="Ref code (optional)"
                      className="px-2 py-1 border border-indigo-200 rounded bg-white w-32"
                    />
                    <input
                      type="text"
                      value={serialActionReason}
                      onChange={(e) => setSerialActionReason(e.target.value)}
                      placeholder="Reason (required for Damaged)"
                      className="px-2 py-1 border border-indigo-200 rounded bg-white flex-1 min-w-[160px]"
                    />
                    <button
                      type="button"
                      disabled={isSubmitting || shop.status !== 'ACTIVE'}
                      onClick={() => handleBulkSerialLifecycle('reserve')}
                      className="px-2.5 py-1 bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-40"
                    >
                      Reserve
                    </button>
                    <button
                      type="button"
                      disabled={isSubmitting || shop.status !== 'ACTIVE'}
                      onClick={() => handleBulkSerialLifecycle('release')}
                      className="px-2.5 py-1 border border-blue-300 bg-white text-blue-700 rounded hover:bg-blue-50 disabled:opacity-40"
                    >
                      Release
                    </button>
                    <button
                      type="button"
                      disabled={isSubmitting || shop.status !== 'ACTIVE'}
                      onClick={() => handleBulkSerialLifecycle('restock-returned')}
                      className="px-2.5 py-1 bg-emerald-600 text-white rounded hover:bg-emerald-700 disabled:opacity-40"
                    >
                      Restock Returned
                    </button>
                    <button
                      type="button"
                      disabled={isSubmitting || !serialActionReason.trim()}
                      onClick={() => handleBulkSerialLifecycle('mark-damaged')}
                      className="px-2.5 py-1 bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-40"
                    >
                      Mark Damaged
                    </button>
                  </div>
                )}

                {branchSerials.length === 0 ? (
                  <div className="text-xs text-gray-500 py-4 text-center">
                    No serial numbers match the current branch/filter.
                  </div>
                ) : (
                  <div className="overflow-x-auto border border-gray-200 rounded-lg max-h-80 overflow-y-auto">
                    <table className="min-w-full text-xs">
                      <thead className="bg-gray-50 text-gray-600 sticky top-0">
                        <tr>
                          {canWriteBranch && <th className="px-3 py-2 w-8">Sel</th>}
                          <th className="text-left px-3 py-2 font-medium">Serial #</th>
                          <th className="text-left px-3 py-2 font-medium">SKU</th>
                          <th className="text-left px-3 py-2 font-medium">Product</th>
                          <th className="text-left px-3 py-2 font-medium">Status</th>
                          <th className="text-left px-3 py-2 font-medium">Ref</th>
                          <th className="text-right px-3 py-2 font-medium">Codes</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100">
                        {branchSerials.map((ser) => {
                          const checked = selectedSerialIds.includes(ser.id);
                          return (
                            <tr key={ser.id}>
                              {canWriteBranch && (
                                <td className="px-3 py-2">
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={(e) =>
                                      setSelectedSerialIds((prev) =>
                                        e.target.checked
                                          ? [...prev, ser.id]
                                          : prev.filter((id) => id !== ser.id)
                                      )
                                    }
                                  />
                                </td>
                              )}
                              <td className="px-3 py-2 font-mono font-semibold text-gray-900">
                                {ser.serial_number}
                              </td>
                              <td className="px-3 py-2 font-mono text-gray-700">
                                {ser.variant_sku || '—'}
                              </td>
                              <td className="px-3 py-2 text-gray-700">{ser.product_name}</td>
                              <td className="px-3 py-2">
                                <span className="px-1.5 py-0.5 rounded bg-gray-100 text-gray-800 text-[11px] font-medium">
                                  {ser.status}
                                </span>
                              </td>
                              <td className="px-3 py-2 text-gray-500">
                                {ser.reference_code || ser.reference_type || '—'}
                              </td>
                              <td className="px-3 py-2 text-right">
                                <div className="inline-flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setCodePreviewTarget({
                                        kind: 'BARCODE',
                                        shopId: shop.id,
                                        productId: ser.product,
                                        variantId: ser.variant || undefined,
                                        serialId: ser.id,
                                        title: ser.product_name,
                                        subtitle: `Serial ${ser.serial_number}${ser.variant_sku ? ` · ${ser.variant_sku}` : ''}`,
                                        codeText: ser.serial_number,
                                        shopName: shop.name,
                                      })
                                    }
                                    className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                  >
                                    <Barcode className="w-3.5 h-3.5" />
                                    <span>Barcode</span>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setCodePreviewTarget({
                                        kind: 'QR',
                                        shopId: shop.id,
                                        productId: ser.product,
                                        variantId: ser.variant || undefined,
                                        serialId: ser.id,
                                        title: ser.product_name,
                                        subtitle: `Serial ${ser.serial_number}${ser.variant_sku ? ` · ${ser.variant_sku}` : ''}`,
                                        codeText: ser.serial_number,
                                        shopName: shop.name,
                                      })
                                    }
                                    className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                  >
                                    <QrCode className="w-3.5 h-3.5" />
                                    <span>QR</span>
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      )}

      <CodePreviewModal
        target={codePreviewTarget}
        onClose={() => setCodePreviewTarget(null)}
      />
    </div>
  );
};
