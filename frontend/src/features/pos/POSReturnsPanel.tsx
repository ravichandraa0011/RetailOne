import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Loader2,
  Plus,
  Printer,
  Receipt,
  RefreshCw,
  RotateCcw,
  Trash2,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { PaginationBar } from '../../components/PaginationBar';
import { Branch, Shop } from '../shops/types';
import {
  PaginatedResponse,
  POSPaymentMethod,
  POSRefund,
  POSReturn,
  POSReturnDetailCondition,
  POSReturnDisposition,
  POSReturnReceipt,
  POSSale,
  POSSaleReturnEligibility,
} from './types';

interface POSReturnsPanelProps {
  shop: Shop;
  currentBranch: Branch | null;
  completedSales: POSSale[];
  canOperatePOS: boolean;
  isCurrentBranchManager: boolean;
  initialSaleIdForReturn: string | null;
  onClearInitialSaleId: () => void;
  onRefreshParentSales: () => Promise<void>;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
  makeIdempotencyKey: () => string;
  extractErr: (err: unknown, fallback: string) => string;
}

interface InspectionDetailDraftRow {
  condition: POSReturnDetailCondition;
  disposition: POSReturnDisposition;
  quantity: number;
  reason_code: string;
  notes: string;
}

interface SerialInspectionDraftRow {
  serial_id: string;
  serial_number: string;
  condition: POSReturnDetailCondition;
  disposition: POSReturnDisposition;
  reason_code: string;
  notes: string;
}

const VALID_CONDITION_DISPOSITIONS: Record<POSReturnDetailCondition, POSReturnDisposition[]> = {
  NEW_UNWORN_TAGGED: ['RESTOCK_SELLABLE', 'QUARANTINE_REVIEW'],
  OPENED_SELLABLE: ['RESTOCK_SELLABLE', 'QUARANTINE_REVIEW'],
  DEFECTIVE: ['QUARANTINE_REVIEW', 'DAMAGED_UNSELLABLE', 'RETURN_TO_SUPPLIER', 'DISPOSE_WRITEOFF'],
  CUSTOMER_DAMAGED: ['QUARANTINE_REVIEW', 'DAMAGED_UNSELLABLE', 'DISPOSE_WRITEOFF'],
  USED_UNTAGGED: ['QUARANTINE_REVIEW', 'DAMAGED_UNSELLABLE', 'DISPOSE_WRITEOFF'],
};

const DISPOSITION_REASON_REQUIRED: POSReturnDisposition[] = [
  'QUARANTINE_REVIEW',
  'DAMAGED_UNSELLABLE',
  'RETURN_TO_SUPPLIER',
  'DISPOSE_WRITEOFF',
];

const RETURN_STATUS_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  INSPECTED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  APPROVED: 'bg-blue-50 text-blue-700 border-blue-200',
  COMPLETED: 'bg-green-50 text-green-700 border-green-200',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
};

const REFUND_STATUS_BADGE: Record<string, string> = {
  UNREFUNDED: 'bg-gray-100 text-gray-700 border-gray-300',
  PENDING: 'bg-amber-50 text-amber-700 border-amber-200',
  PARTIALLY_RECORDED: 'bg-sky-50 text-sky-700 border-sky-200',
  PARTIALLY_SETTLED: 'bg-cyan-50 text-cyan-700 border-cyan-200',
  AWAITING_EXTERNAL_CONFIRMATION: 'bg-purple-50 text-purple-700 border-purple-200',
  SETTLED: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  FAILED: 'bg-red-50 text-red-700 border-red-200',
};

export const POSReturnsPanel: React.FC<POSReturnsPanelProps> = ({
  shop,
  currentBranch,
  completedSales,
  canOperatePOS,
  isCurrentBranchManager,
  initialSaleIdForReturn,
  onClearInitialSaleId,
  onRefreshParentSales,
  onError,
  onNotice,
  makeIdempotencyKey,
  extractErr,
}) => {
  const [returnsList, setReturnsList] = useState<POSReturn[]>([]);
  const [returnsPage, setReturnsPage] = useState(1);
  const [returnsCount, setReturnsCount] = useState(0);
  const [branchCompletedSales, setBranchCompletedSales] = useState<POSSale[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [refundStatusFilter, setRefundStatusFilter] = useState('');
  const [onlyReconciliation, setOnlyReconciliation] = useState(false);

  const [selectedReturn, setSelectedReturn] = useState<POSReturn | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  // Start / Edit Draft Return state
  const [lookupSaleId, setLookupSaleId] = useState('');
  const [eligibility, setEligibility] = useState<POSSaleReturnEligibility | null>(null);
  const [eligibilityLoading, setEligibilityLoading] = useState(false);
  const [draftQtyBySaleItem, setDraftQtyBySaleItem] = useState<Record<string, number>>({});
  const [draftSerialIdsBySaleItem, setDraftSerialIdsBySaleItem] = useState<Record<string, string[]>>({});
  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');
  const [returnReason, setReturnReason] = useState('');
  const [returnNotes, setReturnNotes] = useState('');
  const [overrideWindow, setOverrideWindow] = useState(false);
  const [windowOverrideReason, setWindowOverrideReason] = useState('');

  // Structured inspection editor per return_item_id
  const [inspectionDrafts, setInspectionDrafts] = useState<Record<string, InspectionDetailDraftRow[]>>({});
  const [serialInspectionDrafts, setSerialInspectionDrafts] = useState<Record<string, SerialInspectionDraftRow[]>>({});

  // Refund request & action states
  const [selectedOrigPaymentId, setSelectedOrigPaymentId] = useState('');
  const [refundAmount, setRefundAmount] = useState('');
  const [refundMethod, setRefundMethod] = useState<POSPaymentMethod>('CASH');
  const [methodOverrideReason, setMethodOverrideReason] = useState('');
  const [payoutNotesInput, setPayoutNotesInput] = useState('');
  const [refundActionRefById, setRefundActionRefById] = useState<Record<string, string>>({});
  const [refundActionReasonById, setRefundActionReasonById] = useState<Record<string, string>>({});
  const [cancelReturnReason, setCancelReturnReason] = useState('');
  const [returnReceiptModal, setReturnReceiptModal] = useState<POSReturnReceipt | null>(null);

  const loadReturns = useCallback(async () => {
    setListLoading(true);
    try {
      const params: Record<string, string | number> = { page: returnsPage };
      if (currentBranch) params.branch_id = currentBranch.id;
      if (searchQuery.trim()) params.search = searchQuery.trim();
      if (statusFilter) params.status = statusFilter;
      if (refundStatusFilter) params.refund_status = refundStatusFilter;
      if (onlyReconciliation) params.reconciliation_required = 'true';
      const res = await apiClient.get<PaginatedResponse<POSReturn>>(
        `/api/v1/shops/${shop.id}/pos/returns/`,
        { params }
      );
      setReturnsList(res.data.results || []);
      setReturnsCount(res.data.count || 0);
    } catch (err) {
      onError(extractErr(err, 'Failed to load POS returns.'));
    } finally {
      setListLoading(false);
    }
  }, [
    shop.id,
    currentBranch,
    returnsPage,
    searchQuery,
    statusFilter,
    refundStatusFilter,
    onlyReconciliation,
    onError,
    extractErr,
  ]);

  useEffect(() => {
    setReturnsPage(1);
  }, [shop.id, currentBranch?.id, searchQuery, statusFilter, refundStatusFilter, onlyReconciliation]);

  const loadBranchCompletedSales = useCallback(async () => {
    if (!currentBranch) {
      setBranchCompletedSales([]);
      return;
    }
    try {
      const res = await apiClient.get<PaginatedResponse<POSSale>>(
        `/api/v1/shops/${shop.id}/pos/sales/`,
        { params: { status: 'COMPLETED', branch_id: currentBranch.id } }
      );
      setBranchCompletedSales(res.data.results || []);
    } catch {
      setBranchCompletedSales([]);
    }
  }, [shop.id, currentBranch]);

  useEffect(() => {
    loadReturns();
    loadBranchCompletedSales();
  }, [loadReturns, loadBranchCompletedSales]);

  const syncInspectionDraftsFromReturn = useCallback((ret: POSReturn) => {
    const next: Record<string, InspectionDetailDraftRow[]> = {};
    const nextSerials: Record<string, SerialInspectionDraftRow[]> = {};
    for (const item of ret.items) {
      if (item.track_serial_numbers && item.serials && item.serials.length > 0) {
        const detailByPair = new Map<string, { reason_code: string; notes: string }>();
        for (const d of item.inspection_details || []) {
          detailByPair.set(`${d.condition}|${d.disposition}`, {
            reason_code: d.reason_code || '',
            notes: d.notes || '',
          });
        }
        nextSerials[item.id] = item.serials.map((s) => {
          const cond = (s.condition || 'NEW_UNWORN_TAGGED') as POSReturnDetailCondition;
          const disp = (s.disposition || 'RESTOCK_SELLABLE') as POSReturnDisposition;
          const matchedDetail = detailByPair.get(`${cond}|${disp}`);
          return {
            serial_id: s.serial_id,
            serial_number: s.serial_number,
            condition: cond,
            disposition: disp,
            reason_code: matchedDetail?.reason_code || '',
            notes: matchedDetail?.notes || '',
          };
        });
      }
      if (item.inspection_details.length > 0) {
        next[item.id] = item.inspection_details.map((d) => ({
          condition: d.condition,
          disposition: d.disposition,
          quantity: d.quantity,
          reason_code: d.reason_code,
          notes: d.notes,
        }));
      } else {
        next[item.id] = [
          {
            condition: 'NEW_UNWORN_TAGGED',
            disposition: 'RESTOCK_SELLABLE',
            quantity: item.returned_quantity,
            reason_code: '',
            notes: '',
          },
        ];
      }
    }
    setInspectionDrafts(next);
    setSerialInspectionDrafts(nextSerials);
  }, []);

  const loadEligibility = useCallback(
    async (saleId: string, existingDraft?: POSReturn) => {
      if (!saleId) return;
      setEligibilityLoading(true);
      onError(null);
      try {
        const params: Record<string, string> = {};
        if (currentBranch) params.branch_id = currentBranch.id;
        const res = await apiClient.get<POSSaleReturnEligibility>(
          `/api/v1/shops/${shop.id}/pos/sales/${saleId}/return-eligibility/`,
          { params }
        );
        const data = res.data;
        setEligibility(data);
        setLookupSaleId(saleId);
        if (existingDraft) {
          setEditingDraftId(existingDraft.id);
          const qMap: Record<string, number> = {};
          const sMap: Record<string, string[]> = {};
          for (const item of existingDraft.items) {
            qMap[item.sale_item_id] = item.returned_quantity;
            if (item.serials && item.serials.length > 0) {
              sMap[item.sale_item_id] = item.serials.map((s) => s.serial_id);
            }
          }
          setDraftQtyBySaleItem(qMap);
          setDraftSerialIdsBySaleItem(sMap);
          setCustomerName(existingDraft.customer_name);
          setCustomerPhone(existingDraft.customer_phone);
          setReturnReason(existingDraft.return_reason);
          setReturnNotes(existingDraft.notes);
          setOverrideWindow(existingDraft.window_override_used);
          setWindowOverrideReason(existingDraft.window_override_reason);
        } else {
          setEditingDraftId(null);
          const qMap: Record<string, number> = {};
          for (const item of data.items) {
            qMap[item.sale_item_id] = 0;
          }
          setDraftQtyBySaleItem(qMap);
          setDraftSerialIdsBySaleItem({});
          setCustomerName(data.customer_name || '');
          setCustomerPhone(data.customer_phone || '');
          setReturnReason('');
          setReturnNotes('');
          setOverrideWindow(false);
          setWindowOverrideReason('');
        }
        if (data.payments.length > 0) {
          setSelectedOrigPaymentId(data.payments[0].payment_id);
          setRefundMethod(data.payments[0].payment_method);
        }
      } catch (err) {
        onError(extractErr(err, 'Unable to check sale return eligibility.'));
      } finally {
        setEligibilityLoading(false);
      }
    },
    [shop.id, currentBranch, onError, extractErr]
  );

  useEffect(() => {
    if (initialSaleIdForReturn) {
      loadEligibility(initialSaleIdForReturn);
      onClearInitialSaleId();
    }
  }, [initialSaleIdForReturn, loadEligibility, onClearInitialSaleId]);

  const selectReturn = useCallback(
    async (ret: POSReturn) => {
      setSelectedReturn(ret);
      syncInspectionDraftsFromReturn(ret);
      setCancelReturnReason('');
      await loadEligibility(ret.original_sale_id, ret.status === 'DRAFT' ? ret : undefined);
    },
    [syncInspectionDraftsFromReturn, loadEligibility]
  );

  const handleSaveDraftReturn = async () => {
    if (!eligibility || !currentBranch || isBusy) return;
    const eligibilityMap = new Map(eligibility.items.map((it) => [it.sale_item_id, it]));
    const items: Array<Record<string, unknown>> = [];
    for (const [sale_item_id, qty] of Object.entries(draftQtyBySaleItem)) {
      if (qty <= 0) continue;
      const meta = eligibilityMap.get(sale_item_id);
      if (meta?.track_serial_numbers) {
        const chosenSerialIds = draftSerialIdsBySaleItem[sale_item_id] || [];
        if (chosenSerialIds.length !== qty) {
          onError(`Select exact ${qty} sold serial number(s) for ${meta.sku_snapshot}.`);
          return;
        }
        items.push({ sale_item_id, quantity: qty, serial_ids: chosenSerialIds });
      } else {
        items.push({ sale_item_id, quantity: qty });
      }
    }
    if (items.length === 0) {
      onError('Select a positive return quantity for at least one line item.');
      return;
    }

    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      let resData: POSReturn;
      if (editingDraftId) {
        const res = await apiClient.patch<POSReturn>(
          `/api/v1/shops/${shop.id}/pos/returns/${editingDraftId}/`,
          {
            branch_id: currentBranch.id,
            customer_name: customerName,
            customer_phone: customerPhone,
            return_reason: returnReason,
            notes: returnNotes,
            items,
          },
          { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
        );
        resData = res.data;
        onNotice(`Updated draft return ${resData.return_number}.`);
      } else {
        const res = await apiClient.post<POSReturn>(
          `/api/v1/shops/${shop.id}/pos/returns/`,
          {
            branch_id: currentBranch.id,
            original_sale_id: eligibility.sale_id,
            override_return_window: overrideWindow,
            window_override_reason: windowOverrideReason,
            customer_name: customerName,
            customer_phone: customerPhone,
            return_reason: returnReason,
            notes: returnNotes,
            items,
          },
          { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
        );
        resData = res.data;
        onNotice(`Created draft return ${resData.return_number}. Next step: item inspection.`);
      }
      setSelectedReturn(resData);
      syncInspectionDraftsFromReturn(resData);
      await Promise.all([loadReturns(), loadEligibility(resData.original_sale_id)]);
    } catch (err) {
      onError(extractErr(err, 'Failed to save draft return.'));
    } finally {
      setIsBusy(false);
    }
  };

  const addInspectionRow = (returnItemId: string) => {
    setInspectionDrafts((prev) => ({
      ...prev,
      [returnItemId]: [
        ...(prev[returnItemId] || []),
        {
          condition: 'DEFECTIVE',
          disposition: 'QUARANTINE_REVIEW',
          quantity: 1,
          reason_code: 'DEFECTIVE_UNIT',
          notes: '',
        },
      ],
    }));
  };

  const updateInspectionRow = (
    returnItemId: string,
    idx: number,
    patch: Partial<InspectionDetailDraftRow>
  ) => {
    setInspectionDrafts((prev) => {
      const list = [...(prev[returnItemId] || [])];
      const current = { ...list[idx], ...patch };
      if (patch.condition) {
        const allowed = VALID_CONDITION_DISPOSITIONS[patch.condition];
        if (!allowed.includes(current.disposition)) {
          current.disposition = allowed[0];
        }
      }
      list[idx] = current;
      return { ...prev, [returnItemId]: list };
    });
  };

  const removeInspectionRow = (returnItemId: string, idx: number) => {
    setInspectionDrafts((prev) => {
      const list = (prev[returnItemId] || []).filter((_, i) => i !== idx);
      return { ...prev, [returnItemId]: list };
    });
  };

  const updateSerialInspectionRow = (
    returnItemId: string,
    idx: number,
    patch: Partial<SerialInspectionDraftRow>
  ) => {
    setSerialInspectionDrafts((prev) => {
      const list = [...(prev[returnItemId] || [])];
      const current = { ...list[idx], ...patch };
      if (patch.condition) {
        const allowed = VALID_CONDITION_DISPOSITIONS[patch.condition];
        if (!allowed.includes(current.disposition)) {
          current.disposition = allowed[0];
        }
      }
      list[idx] = current;
      return { ...prev, [returnItemId]: list };
    });
  };

  const handleSubmitInspection = async () => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const itemsPayload = selectedReturn.items.map((item) => {
        if (item.track_serial_numbers && item.serials && item.serials.length > 0) {
          return {
            return_item_id: item.id,
            serial_dispositions: (serialInspectionDrafts[item.id] || []).map((sd) => ({
              serial_id: sd.serial_id,
              condition: sd.condition,
              disposition: sd.disposition,
              reason_code: sd.reason_code,
              notes: sd.notes,
            })),
          };
        }
        return {
          return_item_id: item.id,
          details: inspectionDrafts[item.id] || [],
        };
      });
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/inspect/`,
        { items: itemsPayload },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      syncInspectionDraftsFromReturn(res.data);
      onNotice(`Inspection recorded for ${res.data.return_number}.`);
      await loadReturns();
    } catch (err) {
      onError(extractErr(err, 'Failed to submit item inspection.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleApproveReturn = async () => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/approve/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      onNotice(`Approved ${res.data.return_number}. Approved refund: ${res.data.currency} ${res.data.approved_refund_amount}.`);
      await loadReturns();
    } catch (err) {
      onError(extractErr(err, 'Failed to approve return.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleCancelReturn = async () => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/cancel/`,
        { cancellation_reason: cancelReturnReason },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      setCancelReturnReason('');
      onNotice(`Cancelled ${res.data.return_number}; reserved quantities released.`);
      await Promise.all([loadReturns(), loadEligibility(res.data.original_sale_id)]);
    } catch (err) {
      onError(extractErr(err, 'Failed to cancel return.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleRequestRefund = async () => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/refunds/`,
        {
          original_payment_id: selectedOrigPaymentId,
          amount: refundAmount,
          refund_method: refundMethod,
          method_override_reason: methodOverrideReason,
          payout_notes: payoutNotesInput,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      setRefundAmount('');
      setMethodOverrideReason('');
      setPayoutNotesInput('');
      onNotice(`Requested refund on ${res.data.return_number}.`);
      await Promise.all([loadReturns(), loadEligibility(res.data.original_sale_id)]);
    } catch (err) {
      onError(extractErr(err, 'Failed to request refund.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleRefundStep = async (
    refund: POSRefund,
    action: 'approve' | 'record-manual' | 'confirm-external' | 'fail' | 'cancel'
  ) => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const body: Record<string, string> = {};
      if (action === 'record-manual' || action === 'confirm-external') {
        body.external_reference = (refundActionRefById[refund.id] ?? refund.external_reference) || '';
        body.payout_notes = refundActionReasonById[refund.id] || '';
      } else if (action === 'fail') {
        body.failure_reason = refundActionReasonById[refund.id] || '';
      } else if (action === 'cancel') {
        body.payout_notes = refundActionReasonById[refund.id] || '';
      }
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/refunds/${refund.id}/${action}/`,
        body,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      onNotice(`Updated refund (${action}) on ${res.data.return_number}.`);
      await Promise.all([loadReturns(), loadEligibility(res.data.original_sale_id)]);
    } catch (err) {
      onError(extractErr(err, `Failed to ${action} refund.`));
    } finally {
      setIsBusy(false);
    }
  };

  const handleCompleteReturn = async () => {
    if (!selectedReturn || isBusy) return;
    setIsBusy(true);
    onError(null);
    onNotice(null);
    try {
      const res = await apiClient.post<POSReturn>(
        `/api/v1/shops/${shop.id}/pos/returns/${selectedReturn.id}/complete/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedReturn(res.data);
      onNotice(
        `Completed ${res.data.return_number} · Return Receipt ${res.data.return_receipt_number}`
      );
      await Promise.all([loadReturns(), onRefreshParentSales()]);
    } catch (err: unknown) {
      const axiosErr = err as { response?: { status?: number; data?: POSReturn } };
      if (axiosErr.response?.status === 409 && axiosErr.response.data) {
        setSelectedReturn(axiosErr.response.data);
        await loadReturns();
        onError(
          axiosErr.response.data.reconciliation_reason ||
            'Restock blocked at completion (409). Reactivate SKU or re-inspect to quarantine.'
        );
      } else {
        onError(extractErr(err, 'Failed to complete return.'));
      }
    } finally {
      setIsBusy(false);
    }
  };

  const handleOpenReturnReceipt = async (returnId: string) => {
    if (isBusy) return;
    setIsBusy(true);
    onError(null);
    try {
      const res = await apiClient.get<POSReturnReceipt>(
        `/api/v1/shops/${shop.id}/pos/returns/${returnId}/receipt/`
      );
      setReturnReceiptModal(res.data);
    } catch (err) {
      onError(extractErr(err, 'Unable to load Sales Return Receipt.'));
    } finally {
      setIsBusy(false);
    }
  };

  const canEditInspection = Boolean(
    selectedReturn &&
      (selectedReturn.status === 'DRAFT' ||
        selectedReturn.status === 'INSPECTED' ||
        (selectedReturn.status === 'APPROVED' && selectedReturn.reconciliation_required)) &&
      (selectedReturn.status === 'APPROVED' && selectedReturn.reconciliation_required
        ? isCurrentBranchManager
        : canOperatePOS)
  );

  return (
    <div className="space-y-4">
      {/* Top: Start New Return from Completed Sale */}
      <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="text-sm font-semibold text-gray-900">
              Start Customer Return (Same-Branch · 10-Day Policy)
            </h4>
            <p className="text-xs text-gray-500">
              Blind returns are disabled. Select a completed sale at{' '}
              <strong>{currentBranch ? currentBranch.name : 'active branch'}</strong> to inspect remaining quantities.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={lookupSaleId}
              onChange={(e) => {
                setLookupSaleId(e.target.value);
                if (e.target.value) loadEligibility(e.target.value);
              }}
              className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white min-w-[240px]"
            >
              <option value="">Select completed sale...</option>
              {(currentBranch
                ? branchCompletedSales
                : completedSales.filter((s) => s.status === 'COMPLETED')
              ).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.sale_number} ({s.branch_code}) · {s.currency} {s.total_amount}
                </option>
              ))}
            </select>
          </div>
        </div>

        {eligibilityLoading && (
          <div className="py-4 flex items-center text-xs text-gray-500">
            <Loader2 className="w-4 h-4 animate-spin mr-2" />
            Checking return window and remaining returnable quantities...
          </div>
        )}

        {eligibility && (
          <div className="border border-gray-200 rounded-lg p-3 space-y-3 bg-gray-50">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div>
                <span className="font-semibold text-gray-900">{eligibility.sale_number}</span>
                <span className="text-gray-500 ml-2">
                  Receipt: {eligibility.receipt_number || '-'} · Sale Branch: {eligibility.sale_branch_name}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {!eligibility.same_branch_eligible && (
                  <span className="px-2 py-0.5 rounded bg-red-50 border border-red-200 text-red-700 font-medium">
                    Cross-branch blocked (must process at {eligibility.sale_branch_name})
                  </span>
                )}
                {eligibility.is_within_return_window ? (
                  <span className="px-2 py-0.5 rounded bg-green-50 border border-green-200 text-green-700 font-medium">
                    Within {eligibility.return_window_days}-day window
                  </span>
                ) : (
                  <span className="px-2 py-0.5 rounded bg-amber-50 border border-amber-200 text-amber-800 font-medium">
                    Expired ({eligibility.return_window_days}d passed) · Manager Override Required
                  </span>
                )}
              </div>
            </div>

            <div className="overflow-x-auto bg-white border border-gray-200 rounded-lg">
              <table className="min-w-full divide-y divide-gray-200 text-xs">
                <thead className="bg-gray-50">
                  <tr>
                    <th className="px-2.5 py-2 text-left">SKU / Item</th>
                    <th className="px-2.5 py-2 text-right">Unit Price</th>
                    <th className="px-2.5 py-2 text-right">Sold / Reserved / Remaining</th>
                    <th className="px-2.5 py-2 text-right">Return Qty</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {eligibility.items.map((item) => (
                    <tr key={item.sale_item_id}>
                      <td className="px-2.5 py-2">
                        <div className="font-medium text-gray-900">{item.product_name_snapshot}</div>
                        <div className="text-[11px] text-gray-500">
                          {item.sku_snapshot}
                          {!item.sku_restock_eligible && (
                            <span className="ml-1.5 text-amber-700 font-medium">
                              (Inactive/Archived — Quarantine/Damaged only)
                            </span>
                          )}
                        </div>
                        {item.track_serial_numbers && item.sold_serials && item.sold_serials.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {item.sold_serials.map((ser) => {
                              const selectedIds = draftSerialIdsBySaleItem[item.sale_item_id] || [];
                              const isChecked = selectedIds.includes(ser.serial_id);
                              const disabled = ser.is_returned_or_in_return && !isChecked;
                              return (
                                <label
                                  key={ser.serial_id}
                                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border font-mono text-[11px] ${
                                    disabled
                                      ? 'bg-gray-100 text-gray-400 border-gray-200 cursor-not-allowed'
                                      : isChecked
                                        ? 'bg-indigo-50 text-indigo-800 border-indigo-300 cursor-pointer'
                                        : 'bg-white text-gray-700 border-gray-300 cursor-pointer'
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    disabled={disabled}
                                    checked={isChecked}
                                    onChange={(e) => {
                                      const next = e.target.checked
                                        ? [...selectedIds, ser.serial_id]
                                        : selectedIds.filter((id) => id !== ser.serial_id);
                                      setDraftSerialIdsBySaleItem((prev) => ({
                                        ...prev,
                                        [item.sale_item_id]: next,
                                      }));
                                      setDraftQtyBySaleItem((prev) => ({
                                        ...prev,
                                        [item.sale_item_id]: next.length,
                                      }));
                                    }}
                                  />
                                  <span>{ser.serial_number}</span>
                                  {disabled && <span className="font-sans text-[10px]">({ser.status})</span>}
                                </label>
                              );
                            })}
                          </div>
                        )}
                      </td>
                      <td className="px-2.5 py-2 text-right">{item.unit_price}</td>
                      <td className="px-2.5 py-2 text-right">
                        {item.sold_quantity} / {item.reserved_or_returned_quantity} /{' '}
                        <strong>{item.remaining_returnable_quantity}</strong>
                      </td>
                      <td className="px-2.5 py-2 text-right">
                        <input
                          type="number"
                          min={0}
                          disabled={Boolean(item.track_serial_numbers)}
                          max={
                            editingDraftId
                              ? item.remaining_returnable_quantity + (draftQtyBySaleItem[item.sale_item_id] || 0)
                              : item.remaining_returnable_quantity
                          }
                          value={draftQtyBySaleItem[item.sale_item_id] || 0}
                          onChange={(e) => {
                            const val = Math.max(0, parseInt(e.target.value || '0', 10) || 0);
                            setDraftQtyBySaleItem((prev) => ({ ...prev, [item.sale_item_id]: val }));
                          }}
                          className="w-20 px-2 py-1 text-right border border-gray-300 rounded disabled:bg-gray-100"
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-2 text-xs">
              <input
                type="text"
                value={customerName}
                onChange={(e) => setCustomerName(e.target.value)}
                placeholder="Customer Name"
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                value={customerPhone}
                onChange={(e) => setCustomerPhone(e.target.value)}
                placeholder="Customer Phone"
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                value={returnReason}
                onChange={(e) => setReturnReason(e.target.value)}
                placeholder="Return Reason"
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                value={returnNotes}
                onChange={(e) => setReturnNotes(e.target.value)}
                placeholder="Notes"
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
            </div>

            {eligibility.requires_manager_window_override && !editingDraftId && (
              <div className="flex flex-wrap items-center gap-2 bg-amber-50 border border-amber-200 p-2 rounded-lg text-xs">
                <label className="flex items-center gap-1.5 font-medium text-amber-900">
                  <input
                    type="checkbox"
                    checked={overrideWindow}
                    disabled={!isCurrentBranchManager}
                    onChange={(e) => setOverrideWindow(e.target.checked)}
                  />
                  Branch Manager Return-Window Override (10+ days)
                </label>
                <input
                  type="text"
                  value={windowOverrideReason}
                  disabled={!overrideWindow}
                  onChange={(e) => setWindowOverrideReason(e.target.value)}
                  placeholder="Mandatory manager override reason"
                  className="flex-1 min-w-[200px] px-2.5 py-1 border border-amber-300 rounded bg-white"
                />
              </div>
            )}

            <div className="flex justify-end gap-2">
              {editingDraftId && (
                <button
                  type="button"
                  onClick={() => {
                    setEditingDraftId(null);
                    setEligibility(null);
                  }}
                  className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
                >
                  Cancel Edit
                </button>
              )}
              <button
                type="button"
                disabled={isBusy || !canOperatePOS || !eligibility.same_branch_eligible}
                onClick={handleSaveDraftReturn}
                className="px-3 py-1.5 bg-brand-600 text-white text-xs font-medium rounded-lg disabled:opacity-50"
              >
                {editingDraftId ? 'Update Draft Return' : 'Create Draft Return'}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Middle: Returns Queue + Selected Return Workflow */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-5 bg-white border border-gray-200 rounded-xl p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search RET-#, RRC-#, POS-#..."
              className="flex-1 min-w-[140px] px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
            />
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-2 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Status</option>
              <option value="DRAFT">DRAFT</option>
              <option value="INSPECTED">INSPECTED</option>
              <option value="APPROVED">APPROVED</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
            <select
              value={refundStatusFilter}
              onChange={(e) => setRefundStatusFilter(e.target.value)}
              className="px-2 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Refund</option>
              <option value="UNREFUNDED">UNREFUNDED</option>
              <option value="PENDING">PENDING</option>
              <option value="PARTIALLY_RECORDED">PARTIALLY_RECORDED</option>
              <option value="PARTIALLY_SETTLED">PARTIALLY_SETTLED</option>
              <option value="AWAITING_EXTERNAL_CONFIRMATION">AWAITING_EXTERNAL</option>
              <option value="SETTLED">SETTLED</option>
              <option value="FAILED">FAILED</option>
            </select>
            <button
              type="button"
              onClick={loadReturns}
              className="p-1.5 bg-gray-900 text-white rounded-lg"
              title="Refresh returns"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>
          <label className="flex items-center gap-1.5 text-xs text-gray-700">
            <input
              type="checkbox"
              checked={onlyReconciliation}
              onChange={(e) => setOnlyReconciliation(e.target.checked)}
            />
            Needs Restock Recovery (409)
          </label>

          {listLoading ? (
            <div className="py-8 flex justify-center text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin mr-2" />
              Loading returns...
            </div>
          ) : returnsList.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No returns recorded yet.</div>
          ) : (
            <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg max-h-[520px] overflow-y-auto">
              {returnsList.map((ret) => (
                <button
                  key={ret.id}
                  type="button"
                  onClick={() => selectReturn(ret)}
                  className={`w-full text-left p-3 hover:bg-gray-50 space-y-1 ${
                    selectedReturn?.id === ret.id ? 'bg-brand-50/50' : 'bg-white'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-gray-900">
                      {ret.return_number} ← {ret.original_sale_number}
                    </span>
                    <span className="font-semibold text-gray-800">
                      {ret.currency} {ret.return_subtotal_amount}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className={`px-1.5 py-0.5 rounded border ${RETURN_STATUS_BADGE[ret.status] || ''}`}>
                      {ret.status}
                    </span>
                    <span className={`px-1.5 py-0.5 rounded border ${REFUND_STATUS_BADGE[ret.refund_status] || ''}`}>
                      {ret.refund_status}
                    </span>
                    {ret.reconciliation_required && (
                      <span className="px-1.5 py-0.5 rounded bg-red-100 text-red-700 font-medium">
                        409 Recovery
                      </span>
                    )}
                  </div>
                </button>
              ))}
            </div>
          )}
          <PaginationBar
            page={returnsPage}
            count={returnsCount}
            onPageChange={setReturnsPage}
            disabled={listLoading}
            label="returns"
          />
        </div>

        {/* Right: Active Return Workflow Detail */}
        <div className="lg:col-span-7 bg-white border border-gray-200 rounded-xl p-4 space-y-4">
          {!selectedReturn ? (
            <div className="py-14 text-center text-xs text-gray-500">
              Select a return from the list or start a new return from a completed sale above.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-gray-200 pb-3">
                <div>
                  <h4 className="text-sm font-bold text-gray-900">
                    {selectedReturn.return_number} · Orig {selectedReturn.original_sale_number} (
                    {selectedReturn.return_branch_code})
                  </h4>
                  <div className="text-xs text-gray-500">
                    Subtotal: {selectedReturn.currency} {selectedReturn.return_subtotal_amount} · Approved:{' '}
                    {selectedReturn.approved_refund_amount} · Settled: {selectedReturn.settled_refund_amount} · Restock Qty:{' '}
                    {selectedReturn.restock_total_quantity}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className={`px-2 py-0.5 rounded border ${RETURN_STATUS_BADGE[selectedReturn.status] || ''}`}>
                    {selectedReturn.status}
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded border ${
                      REFUND_STATUS_BADGE[selectedReturn.refund_status] || ''
                    }`}
                  >
                    {selectedReturn.refund_status}
                  </span>
                  {selectedReturn.status === 'COMPLETED' && (
                    <button
                      type="button"
                      onClick={() => handleOpenReturnReceipt(selectedReturn.id)}
                      className="px-2.5 py-1 bg-brand-600 text-white rounded-lg inline-flex items-center gap-1"
                    >
                      <Receipt className="w-3.5 h-3.5" />
                      Return Receipt
                    </button>
                  )}
                </div>
              </div>

              {selectedReturn.reconciliation_required && (
                <div className="bg-amber-50 border border-amber-300 text-amber-900 p-3 rounded-lg text-xs space-y-1">
                  <div className="font-semibold flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4 text-amber-600" />
                    Restock Reconciliation Required (409 Conflict)
                  </div>
                  <p>{selectedReturn.reconciliation_reason}</p>
                  <p className="text-[11px] text-amber-800">
                    Reactivate the SKU in Catalog and click Complete Return, OR re-inspect the affected item to
                    QUARANTINE_REVIEW and re-approve before completing.
                  </p>
                </div>
              )}

              {/* Structured Multi-Condition Inspection Editor */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h5 className="text-xs font-semibold text-gray-800 uppercase tracking-wide flex items-center gap-1.5">
                    <ClipboardCheck className="w-3.5 h-3.5" />
                    Item Inspection &amp; Disposition Breakdown
                  </h5>
                  {canEditInspection && (canOperatePOS || isCurrentBranchManager) && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleSubmitInspection}
                      className="px-3 py-1 bg-indigo-600 text-white text-xs rounded-lg disabled:opacity-50"
                    >
                      Submit Inspection
                    </button>
                  )}
                </div>

                {selectedReturn.items.map((item) => {
                  const draftRows = inspectionDrafts[item.id] || [];
                  const rowSum = draftRows.reduce((acc, r) => acc + (r.quantity || 0), 0);
                  return (
                    <div key={item.id} className="border border-gray-200 rounded-lg p-3 space-y-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <span className="font-semibold text-gray-900">{item.product_name_snapshot}</span>{' '}
                          <span className="text-gray-500">
                            ({item.sku_snapshot}) · Qty {item.returned_quantity} · Refund Line {item.refund_line_amount}
                          </span>
                        </div>
                        <span className="text-[11px] px-2 py-0.5 rounded bg-gray-100 text-gray-700">
                          {item.inspection_condition}
                        </span>
                      </div>

                      {canEditInspection ? (
                        item.track_serial_numbers && item.serials && item.serials.length > 0 ? (
                          <div className="space-y-1.5">
                            {(serialInspectionDrafts[item.id] || []).map((srow, idx) => (
                              <div key={srow.serial_id} className="grid grid-cols-1 md:grid-cols-12 gap-1.5 items-center bg-indigo-50/40 p-1.5 rounded">
                                <span className="md:col-span-3 font-mono font-semibold text-indigo-900 px-1">
                                  {srow.serial_number}
                                </span>
                                <select
                                  value={srow.condition}
                                  onChange={(e) =>
                                    updateSerialInspectionRow(item.id, idx, {
                                      condition: e.target.value as POSReturnDetailCondition,
                                    })
                                  }
                                  className="md:col-span-3 px-2 py-1 border border-gray-300 rounded bg-white"
                                >
                                  <option value="NEW_UNWORN_TAGGED">NEW_UNWORN_TAGGED</option>
                                  <option value="OPENED_SELLABLE">OPENED_SELLABLE</option>
                                  <option value="DEFECTIVE">DEFECTIVE</option>
                                  <option value="CUSTOMER_DAMAGED">CUSTOMER_DAMAGED (Mgr)</option>
                                  <option value="USED_UNTAGGED">USED_UNTAGGED (Mgr)</option>
                                </select>
                                <select
                                  value={srow.disposition}
                                  onChange={(e) =>
                                    updateSerialInspectionRow(item.id, idx, {
                                      disposition: e.target.value as POSReturnDisposition,
                                    })
                                  }
                                  className="md:col-span-3 px-2 py-1 border border-gray-300 rounded bg-white"
                                >
                                  {VALID_CONDITION_DISPOSITIONS[srow.condition].map((disp) => (
                                    <option key={disp} value={disp}>
                                      {['DAMAGED_UNSELLABLE', 'RETURN_TO_SUPPLIER', 'DISPOSE_WRITEOFF'].includes(disp)
                                        ? `${disp} (Mgr)`
                                        : disp}
                                    </option>
                                  ))}
                                </select>
                                <input
                                  type="text"
                                  value={srow.reason_code}
                                  onChange={(e) =>
                                    updateSerialInspectionRow(item.id, idx, { reason_code: e.target.value })
                                  }
                                  placeholder={
                                    DISPOSITION_REASON_REQUIRED.includes(srow.disposition)
                                      ? 'Required reason code'
                                      : 'Optional reason code'
                                  }
                                  className="md:col-span-3 px-2 py-1 border border-gray-300 rounded bg-white"
                                />
                              </div>
                            ))}
                          </div>
                        ) : (
                        <div className="space-y-1.5">
                          {draftRows.map((row, idx) => (
                            <div key={idx} className="grid grid-cols-1 md:grid-cols-12 gap-1.5 items-center">
                              <select
                                value={row.condition}
                                onChange={(e) =>
                                  updateInspectionRow(item.id, idx, {
                                    condition: e.target.value as POSReturnDetailCondition,
                                  })
                                }
                                className="md:col-span-3 px-2 py-1 border border-gray-300 rounded bg-white"
                              >
                                <option value="NEW_UNWORN_TAGGED">NEW_UNWORN_TAGGED</option>
                                <option value="OPENED_SELLABLE">OPENED_SELLABLE</option>
                                <option value="DEFECTIVE">DEFECTIVE</option>
                                <option value="CUSTOMER_DAMAGED">CUSTOMER_DAMAGED (Mgr)</option>
                                <option value="USED_UNTAGGED">USED_UNTAGGED (Mgr)</option>
                              </select>
                              <select
                                value={row.disposition}
                                onChange={(e) =>
                                  updateInspectionRow(item.id, idx, {
                                    disposition: e.target.value as POSReturnDisposition,
                                  })
                                }
                                className="md:col-span-3 px-2 py-1 border border-gray-300 rounded bg-white"
                              >
                                {VALID_CONDITION_DISPOSITIONS[row.condition].map((disp) => (
                                  <option key={disp} value={disp}>
                                    {['DAMAGED_UNSELLABLE', 'RETURN_TO_SUPPLIER', 'DISPOSE_WRITEOFF'].includes(disp)
                                      ? `${disp} (Mgr)`
                                      : disp}
                                  </option>
                                ))}
                              </select>
                              <input
                                type="number"
                                min={1}
                                value={row.quantity}
                                onChange={(e) =>
                                  updateInspectionRow(item.id, idx, {
                                    quantity: Math.max(1, parseInt(e.target.value || '1', 10) || 1),
                                  })
                                }
                                className="md:col-span-2 px-2 py-1 border border-gray-300 rounded text-right"
                              />
                              <input
                                type="text"
                                value={row.reason_code}
                                onChange={(e) =>
                                  updateInspectionRow(item.id, idx, { reason_code: e.target.value })
                                }
                                placeholder={
                                  DISPOSITION_REASON_REQUIRED.includes(row.disposition)
                                    ? 'Required reason code'
                                    : 'Optional reason code'
                                }
                                className="md:col-span-3 px-2 py-1 border border-gray-300 rounded"
                              />
                              <div className="md:col-span-1 flex justify-end">
                                {draftRows.length > 1 && (
                                  <button
                                    type="button"
                                    onClick={() => removeInspectionRow(item.id, idx)}
                                    className="text-red-500 hover:text-red-700 p-1"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                )}
                              </div>
                            </div>
                          ))}
                          <div className="flex items-center justify-between pt-1">
                            <span
                              className={`text-[11px] ${
                                rowSum === item.returned_quantity ? 'text-emerald-700' : 'text-red-600 font-medium'
                              }`}
                            >
                              Detail Sum: {rowSum} / {item.returned_quantity}
                            </span>
                            <button
                              type="button"
                              onClick={() => addInspectionRow(item.id)}
                              className="text-[11px] text-brand-700 hover:underline inline-flex items-center gap-1"
                            >
                              <Plus className="w-3 h-3" />
                              Split Condition/Disposition
                            </button>
                          </div>
                        </div>
                        )
                      ) : (
                        <div className="space-y-1">
                          <div className="grid grid-cols-5 gap-1 text-[11px] bg-gray-50 p-2 rounded">
                            <div>Restock: {item.qty_restock_sellable}</div>
                            <div>Quarantine: {item.qty_quarantine}</div>
                            <div>Damaged: {item.qty_damaged}</div>
                            <div>Supplier: {item.qty_return_to_supplier}</div>
                            <div>Dispose: {item.qty_dispose}</div>
                          </div>
                          {item.serials && item.serials.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                              {item.serials.map((s) => (
                                <span
                                  key={s.id}
                                  className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-800 border border-indigo-200 font-mono text-[11px]"
                                >
                                  {s.serial_number}: {s.disposition || 'UNINSPECTED'}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {/* Lifecycle Controls */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-gray-200 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  {selectedReturn.status === 'INSPECTED' && isCurrentBranchManager && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleApproveReturn}
                      className="px-3 py-1.5 bg-blue-600 text-white rounded-lg inline-flex items-center gap-1 disabled:opacity-50"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Approve Return &amp; Lock Full Refund
                    </button>
                  )}
                  {selectedReturn.status === 'APPROVED' &&
                    selectedReturn.refund_status === 'SETTLED' &&
                    isCurrentBranchManager && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={handleCompleteReturn}
                        className="px-3 py-1.5 bg-emerald-600 text-white rounded-lg inline-flex items-center gap-1 disabled:opacity-50"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                        {selectedReturn.reconciliation_required ? 'Retry Complete Return' : 'Complete Return & Restock'}
                      </button>
                    )}
                </div>

                {['DRAFT', 'INSPECTED', 'APPROVED'].includes(selectedReturn.status) &&
                  !(
                    selectedReturn.status !== 'DRAFT' &&
                    selectedReturn.items.some(
                      (it) => it.track_serial_numbers && (it.serials?.length || 0) > 0
                    )
                  ) &&
                  (selectedReturn.status === 'DRAFT' ? canOperatePOS : isCurrentBranchManager) && (
                    <div className="flex items-center gap-1.5">
                      <input
                        type="text"
                        value={cancelReturnReason}
                        onChange={(e) => setCancelReturnReason(e.target.value)}
                        placeholder="Cancellation reason"
                        className="px-2 py-1 border border-gray-300 rounded text-xs"
                      />
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={handleCancelReturn}
                        className="px-2.5 py-1 border border-red-300 text-red-600 rounded hover:bg-red-50 inline-flex items-center gap-1"
                      >
                        <XCircle className="w-3.5 h-3.5" />
                        Cancel Return
                      </button>
                    </div>
                  )}
              </div>

              {/* Refund Management (Strictly After Approval) */}
              {['APPROVED', 'COMPLETED'].includes(selectedReturn.status) && (
                <div className="border-t border-gray-200 pt-3 space-y-3">
                  <div className="flex items-center justify-between">
                    <h5 className="text-xs font-semibold text-gray-800 uppercase tracking-wide">
                      Refund Settlement Ledger
                    </h5>
                    <span className="text-[11px] text-gray-500">
                      Manual &amp; staff-confirmed external tracking only (no gateway payout)
                    </span>
                  </div>

                  {selectedReturn.status === 'APPROVED' && canOperatePOS && eligibility && (
                    <div className="bg-gray-50 border border-gray-200 rounded-lg p-3 space-y-2 text-xs">
                      <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
                        <select
                          value={selectedOrigPaymentId}
                          onChange={(e) => {
                            setSelectedOrigPaymentId(e.target.value);
                            const p = eligibility.payments.find((x) => x.payment_id === e.target.value);
                            if (p) setRefundMethod(p.payment_method);
                          }}
                          className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                        >
                          {eligibility.payments.map((p) => (
                            <option key={p.payment_id} value={p.payment_id}>
                              {p.payment_method} · Cap {p.remaining_refundable_amount} / {p.confirmed_amount}
                            </option>
                          ))}
                        </select>
                        <input
                          type="number"
                          step="0.01"
                          value={refundAmount}
                          onChange={(e) => setRefundAmount(e.target.value)}
                          placeholder="Refund amount"
                          className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                        />
                        <select
                          value={refundMethod}
                          onChange={(e) => setRefundMethod(e.target.value as POSPaymentMethod)}
                          className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                        >
                          <option value="CASH">CASH</option>
                          <option value="EXTERNAL_UPI">UPI</option>
                          <option value="EXTERNAL_CARD">CARD</option>
                        </select>
                        <button
                          type="button"
                          disabled={isBusy || !selectedOrigPaymentId || !refundAmount}
                          onClick={handleRequestRefund}
                          className="px-3 py-1.5 bg-gray-900 text-white rounded font-medium disabled:opacity-50"
                        >
                          Request Refund
                        </button>
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                        <input
                          type="text"
                          value={methodOverrideReason}
                          onChange={(e) => setMethodOverrideReason(e.target.value)}
                          placeholder="Method override reason (required if overriding original method · Mgr+)"
                          className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                        />
                        <input
                          type="text"
                          value={payoutNotesInput}
                          onChange={(e) => setPayoutNotesInput(e.target.value)}
                          placeholder="Optional payout notes"
                          className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                        />
                      </div>
                    </div>
                  )}

                  {selectedReturn.refunds.length === 0 ? (
                    <div className="text-xs text-gray-500 py-2">No refund requests yet.</div>
                  ) : (
                    <div className="space-y-2">
                      {selectedReturn.refunds.map((ref) => (
                        <div key={ref.id} className="border border-gray-200 rounded-lg p-2.5 text-xs space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              <span className="font-semibold">
                                {ref.refund_method} · {selectedReturn.currency} {ref.amount}
                              </span>
                              <span className="text-gray-500 ml-2">
                                (Orig: {ref.original_payment_method}
                                {ref.method_override_reason ? ` · Override: ${ref.method_override_reason}` : ''})
                              </span>
                            </div>
                            <span className="px-2 py-0.5 rounded bg-gray-100 border border-gray-300 font-medium">
                              {ref.status}
                            </span>
                          </div>
                          {ref.external_reference && (
                            <div className="text-[11px] text-gray-600">
                              External Reference: <strong>{ref.external_reference}</strong>
                            </div>
                          )}
                          {ref.failure_reason && (
                            <div className="text-[11px] text-red-600">Failure Reason: {ref.failure_reason}</div>
                          )}
                          {isCurrentBranchManager &&
                            selectedReturn.status === 'APPROVED' &&
                            !['CONFIRMED_EXTERNAL', 'FAILED', 'CANCELLED'].includes(ref.status) && (
                              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                {(ref.status === 'APPROVED' || ref.status === 'RECORDED_MANUAL') && (
                                  <input
                                    type="text"
                                    value={refundActionRefById[ref.id] ?? ref.external_reference}
                                    onChange={(e) =>
                                      setRefundActionRefById((prev) => ({
                                        ...prev,
                                        [ref.id]: e.target.value,
                                      }))
                                    }
                                    placeholder="External settlement ref (UPI/Card)"
                                    className="px-2 py-1 border border-gray-300 rounded text-[11px]"
                                  />
                                )}
                                <input
                                  type="text"
                                  value={refundActionReasonById[ref.id] || ''}
                                  onChange={(e) =>
                                    setRefundActionReasonById((prev) => ({
                                      ...prev,
                                      [ref.id]: e.target.value,
                                    }))
                                  }
                                  placeholder="Notes / Failure reason"
                                  className="px-2 py-1 border border-gray-300 rounded text-[11px]"
                                />
                                {ref.status === 'REQUESTED' && (
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRefundStep(ref, 'approve')}
                                    className="px-2 py-1 bg-blue-600 text-white rounded text-[11px]"
                                  >
                                    Approve
                                  </button>
                                )}
                                {ref.status === 'APPROVED' && (
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRefundStep(ref, 'record-manual')}
                                    className="px-2 py-1 bg-indigo-600 text-white rounded text-[11px]"
                                  >
                                    Record Manual
                                  </button>
                                )}
                                {ref.status === 'RECORDED_MANUAL' && ref.refund_method !== 'CASH' && (
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRefundStep(ref, 'confirm-external')}
                                    className="px-2 py-1 bg-emerald-600 text-white rounded text-[11px]"
                                  >
                                    Confirm External
                                  </button>
                                )}
                                {['REQUESTED', 'APPROVED', 'RECORDED_MANUAL'].includes(ref.status) && (
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRefundStep(ref, 'fail')}
                                    className="px-2 py-1 border border-red-300 text-red-600 rounded text-[11px]"
                                  >
                                    Mark Failed
                                  </button>
                                )}
                                {['REQUESTED', 'APPROVED'].includes(ref.status) && (
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRefundStep(ref, 'cancel')}
                                    className="px-2 py-1 border border-gray-300 text-gray-700 rounded text-[11px]"
                                  >
                                    Cancel
                                  </button>
                                )}
                              </div>
                            )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Immutable Inspection Log History */}
              {selectedReturn.inspection_logs.length > 0 && (
                <div className="border-t border-gray-200 pt-3 space-y-1.5">
                  <h5 className="text-xs font-semibold text-gray-700 uppercase">Inspection History Log</h5>
                  <div className="space-y-1 max-h-40 overflow-y-auto text-[11px] text-gray-600">
                    {selectedReturn.inspection_logs.map((log) => (
                      <div key={log.id} className="bg-gray-50 px-2.5 py-1.5 rounded flex justify-between gap-2">
                        <span>
                          Round {log.inspection_round} · {log.sku_snapshot} · {log.summary_condition} (Restock:{' '}
                          {log.qty_restock_sellable}, Quar: {log.qty_quarantine}, Dmg: {log.qty_damaged}, Sup:{' '}
                          {log.qty_return_to_supplier}, Disp: {log.qty_dispose})
                        </span>
                        <span>{log.inspected_by_email}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* Printable Sales Return Receipt Modal */}
      {returnReceiptModal && (
        <div
          className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
          role="dialog"
          aria-modal="true"
          aria-label={returnReceiptModal.document_title}
        >
          <div className="bg-white rounded-xl max-w-md w-full p-5 space-y-4 shadow-xl max-h-[90vh] overflow-y-auto">
            <div className="flex items-start justify-between border-b border-gray-200 pb-3">
              <div>
                <h4 className="text-base font-bold text-gray-900">{returnReceiptModal.document_title}</h4>
                <div className="text-xs text-gray-600">
                  {returnReceiptModal.shop.name} · {returnReceiptModal.branch.name} (
                  {returnReceiptModal.branch.code})
                </div>
              </div>
              <button
                type="button"
                onClick={() => setReturnReceiptModal(null)}
                className="text-xs text-gray-500 hover:text-gray-800"
              >
                Close
              </button>
            </div>

            <div className="text-xs space-y-1">
              <div className="flex justify-between">
                <span>Return Receipt #</span>
                <span className="font-semibold">{returnReceiptModal.return_receipt_number}</span>
              </div>
              <div className="flex justify-between">
                <span>Return #</span>
                <span>{returnReceiptModal.return_number}</span>
              </div>
              <div className="flex justify-between">
                <span>Original Sale / Receipt #</span>
                <span>
                  {returnReceiptModal.original_sale_number} /{' '}
                  {returnReceiptModal.original_receipt_number || '-'}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Issued</span>
                <span>
                  {returnReceiptModal.issued_at
                    ? new Date(returnReceiptModal.issued_at).toLocaleString()
                    : '-'}
                </span>
              </div>
            </div>

            <div className="border-t border-b border-gray-200 py-2 divide-y divide-gray-100 text-xs">
              {returnReceiptModal.items.map((item) => (
                <div key={item.id} className="py-1.5 flex justify-between gap-2">
                  <div>
                    <div className="font-medium text-gray-900">{item.product_name_snapshot}</div>
                    <div className="text-gray-500">
                      {item.sku_snapshot} · {item.returned_quantity} x {item.original_unit_price} (
                      {item.inspection_condition})
                    </div>
                    {item.serial_numbers && item.serial_numbers.length > 0 && (
                      <div className="text-[11px] font-mono text-indigo-700 mt-0.5">
                        Serials: {item.serial_numbers.join(', ')}
                      </div>
                    )}
                  </div>
                  <div className="font-semibold">
                    {returnReceiptModal.currency} {item.refund_line_amount}
                  </div>
                </div>
              ))}
            </div>

            <div className="space-y-1 text-xs">
              <div className="flex justify-between font-bold text-sm">
                <span>Settled Refund Total</span>
                <span>
                  {returnReceiptModal.currency} {returnReceiptModal.settled_refund_amount}
                </span>
              </div>
              {returnReceiptModal.refunds.map((ref) => (
                <div key={ref.id} className="flex justify-between text-gray-600">
                  <span>
                    {ref.refund_method} ({ref.status})
                    {ref.external_reference ? ` · Ref: ${ref.external_reference}` : ''}
                  </span>
                  <span>
                    {returnReceiptModal.currency} {ref.amount}
                  </span>
                </div>
              ))}
            </div>

            <p className="text-[11px] text-gray-500 bg-gray-50 p-2 rounded">
              {returnReceiptModal.tax_disclaimer}
            </p>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => window.print()}
                className="px-3 py-1.5 bg-gray-900 text-white text-xs rounded-lg flex items-center gap-1"
              >
                <Printer className="w-3.5 h-3.5" />
                Print Return Receipt
              </button>
              <button
                type="button"
                onClick={() => setReturnReceiptModal(null)}
                className="px-3 py-1.5 border border-gray-300 text-xs rounded-lg"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
