import React, { useCallback, useEffect, useState } from 'react';
import {
  Building2,
  CheckCircle2,
  ClipboardCheck,
  FileText,
  Link2,
  Loader2,
  PackageCheck,
  Plus,
  Power,
  RefreshCw,
  Search,
  Send,
  Trash2,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Product, ProductVariant } from '../catalog/types';
import { Branch, Shop } from '../shops/types';
import {
  PaginatedResponse,
  PurchaseOrder,
  PurchaseReceipt,
  Supplier,
  SupplierProduct,
} from './types';

interface PurchasingWorkspaceProps {
  shop: Shop;
  branches: Branch[];
  activeBranch: Branch | null;
  isShopWideManager: boolean;
  isCurrentBranchManager: boolean;
}

interface DraftPOLine {
  variant_id: string;
  ordered_quantity: string;
  unit_cost: string;
  tax_amount: string;
}

interface ReceiveLineInput {
  purchase_order_item_id: string;
  accepted_quantity: string;
  damaged_quantity: string;
  rejected_quantity: string;
  discrepancy_reason: string;
}

const PO_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  SUBMITTED: 'bg-blue-50 text-blue-700 border-blue-200',
  APPROVED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  PARTIALLY_RECEIVED: 'bg-cyan-50 text-cyan-700 border-cyan-200',
  RECEIVED: 'bg-green-50 text-green-700 border-green-200',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
  CLOSED_SHORT: 'bg-orange-50 text-orange-700 border-orange-200',
};

const SUPPLIER_BADGE: Record<string, string> = {
  ACTIVE: 'bg-green-50 text-green-700 border-green-200',
  INACTIVE: 'bg-gray-100 text-gray-600 border-gray-300',
};

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `po-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
};

const extractErr = (err: unknown, fallback: string): string => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data.non_field_errors === 'string') return data.non_field_errors;
  if (Array.isArray(data.non_field_errors) && typeof data.non_field_errors[0] === 'string') {
    return data.non_field_errors[0];
  }
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const PurchasingWorkspace: React.FC<PurchasingWorkspaceProps> = ({
  shop,
  branches,
  activeBranch,
  isShopWideManager,
  isCurrentBranchManager,
}) => {
  const [prevShopId, setPrevShopId] = useState(shop.id);
  const [subTab, setSubTab] = useState<'orders' | 'suppliers' | 'receipts'>('orders');

  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [activeSuppliersList, setActiveSuppliersList] = useState<Supplier[]>([]);
  const [suppliersCount, setSuppliersCount] = useState(0);
  const [suppliersPage, setSuppliersPage] = useState(1);

  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [ordersCount, setOrdersCount] = useState(0);
  const [ordersPage, setOrdersPage] = useState(1);

  const [receipts, setReceipts] = useState<PurchaseReceipt[]>([]);
  const [receiptsCount, setReceiptsCount] = useState(0);
  const [receiptsPage, setReceiptsPage] = useState(1);

  const [catalogVariants, setCatalogVariants] = useState<
    Array<ProductVariant & { product_name: string }>
  >([]);

  const [searchQuery, setSearchQuery] = useState('');
  const [supplierFilterId, setSupplierFilterId] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Supplier create/edit form
  const [showSupplierForm, setShowSupplierForm] = useState(false);
  const [editingSupplierId, setEditingSupplierId] = useState<string | null>(null);
  const [supName, setSupName] = useState('');
  const [supCode, setSupCode] = useState('');
  const [supContact, setSupContact] = useState('');
  const [supEmail, setSupEmail] = useState('');
  const [supPhone, setSupPhone] = useState('');
  const [supTaxId, setSupTaxId] = useState('');
  const [supCity, setSupCity] = useState('');
  const [supTerms, setSupTerms] = useState('');

  // Supplier-product mapping
  const [mappingSupplierId, setMappingSupplierId] = useState<string | null>(null);
  const [supplierProducts, setSupplierProducts] = useState<SupplierProduct[]>([]);
  const [mapVariantId, setMapVariantId] = useState('');
  const [mapSupplierSku, setMapSupplierSku] = useState('');
  const [mapCostPrice, setMapCostPrice] = useState('');
  const [mapLeadDays, setMapLeadDays] = useState('');
  const [mapMoq, setMapMoq] = useState('1');

  // PO create form
  const [showPOForm, setShowPOForm] = useState(false);
  const [poSupplierId, setPoSupplierId] = useState('');
  const [poBranchId, setPoBranchId] = useState('');
  const [poSupplierRef, setPoSupplierRef] = useState('');
  const [poNotes, setPoNotes] = useState('');
  const [poLines, setPoLines] = useState<DraftPOLine[]>([
    { variant_id: '', ordered_quantity: '1', unit_cost: '0.00', tax_amount: '0.00' },
  ]);

  // Receiving modal/panel state
  const [receivingPo, setReceivingPo] = useState<PurchaseOrder | null>(null);
  const [recInvoiceNum, setRecInvoiceNum] = useState('');
  const [recNotes, setRecNotes] = useState('');
  const [recLines, setRecLines] = useState<ReceiveLineInput[]>([]);

  if (shop.id !== prevShopId) {
    setPrevShopId(shop.id);
    setSuppliersPage(1);
    setOrdersPage(1);
    setReceiptsPage(1);
    setReceivingPo(null);
    setMappingSupplierId(null);
    setSupplierFilterId('');
  }

  const canManageSuppliers =
    shop.status !== 'INACTIVE' && shop.status !== 'SUSPENDED' && isShopWideManager;
  const canManagePOs =
    shop.status === 'ACTIVE' && (isShopWideManager || isCurrentBranchManager);
  const canApprovePOs = shop.status === 'ACTIVE' && isShopWideManager;

  const loadActiveSuppliers = useCallback(async () => {
    try {
      const res = await apiClient.get<PaginatedResponse<Supplier>>(
        `/api/v1/shops/${shop.id}/purchasing/suppliers/`,
        { params: { status: 'ACTIVE', page_size: 200 } }
      );
      setActiveSuppliersList(res.data.results);
    } catch {
      // Errors surface in main loadPurchasingData if unreadable
    }
  }, [shop.id]);

  const loadPurchasingData = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const supParams: Record<string, string | number> = { page: suppliersPage, page_size: 50 };
      const poParams: Record<string, string | number> = { page: ordersPage, page_size: 50 };
      const recParams: Record<string, string | number> = { page: receiptsPage, page_size: 50 };

      if (searchQuery.trim()) {
        supParams.search = searchQuery.trim();
        poParams.search = searchQuery.trim();
        recParams.search = searchQuery.trim();
      }
      if (activeBranch) {
        poParams.branch = activeBranch.id;
        recParams.branch = activeBranch.id;
      }
      if (supplierFilterId) {
        poParams.supplier = supplierFilterId;
        recParams.supplier = supplierFilterId;
      }

      const [supRes, poRes, recRes, prodRes] = await Promise.all([
        apiClient.get<PaginatedResponse<Supplier>>(
          `/api/v1/shops/${shop.id}/purchasing/suppliers/`,
          { params: supParams }
        ),
        apiClient.get<PaginatedResponse<PurchaseOrder>>(
          `/api/v1/shops/${shop.id}/purchasing/purchase-orders/`,
          { params: poParams }
        ),
        apiClient.get<PaginatedResponse<PurchaseReceipt>>(
          `/api/v1/shops/${shop.id}/purchasing/receipts/`,
          { params: recParams }
        ),
        apiClient.get<Product[]>(`/api/v1/shops/${shop.id}/products/`, {
          params: { status: 'ACTIVE' },
        }),
      ]);

      setSuppliers(supRes.data.results);
      setSuppliersCount(supRes.data.count);
      setOrders(poRes.data.results);
      setOrdersCount(poRes.data.count);
      setReceipts(recRes.data.results);
      setReceiptsCount(recRes.data.count);

      const variants: Array<ProductVariant & { product_name: string }> = [];
      for (const p of prodRes.data) {
        if (p.status !== 'ACTIVE') continue;
        for (const v of p.variants || []) {
          if (v.is_active) {
            variants.push({ ...v, product_name: p.name });
          }
        }
      }
      setCatalogVariants(variants);
    } catch (err) {
      setError(extractErr(err, 'Failed to load purchasing data.'));
    } finally {
      setIsLoading(false);
    }
  }, [shop.id, activeBranch, searchQuery, supplierFilterId, suppliersPage, ordersPage, receiptsPage]);

  useEffect(() => {
    loadPurchasingData();
  }, [loadPurchasingData]);

  useEffect(() => {
    loadActiveSuppliers();
  }, [loadActiveSuppliers]);

  const loadSupplierProducts = async (supplierId: string) => {
    try {
      const res = await apiClient.get<PaginatedResponse<SupplierProduct>>(
        `/api/v1/shops/${shop.id}/purchasing/suppliers/${supplierId}/products/`,
        { params: { page_size: 200 } }
      );
      setSupplierProducts(res.data.results);
      setMappingSupplierId(supplierId);
    } catch (err) {
      setError(extractErr(err, 'Failed to load supplier product mappings.'));
    }
  };

  const resetSupplierForm = () => {
    setShowSupplierForm(false);
    setEditingSupplierId(null);
    setSupName('');
    setSupCode('');
    setSupContact('');
    setSupEmail('');
    setSupPhone('');
    setSupTaxId('');
    setSupCity('');
    setSupTerms('');
  };

  const handleSaveSupplier = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canManageSuppliers || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, string> = {
        name: supName,
        contact_person: supContact,
        email: supEmail,
        phone: supPhone,
        tax_identifier: supTaxId,
        city: supCity,
        payment_terms: supTerms,
      };
      if (!editingSupplierId && supCode.trim()) {
        payload.supplier_code = supCode.trim();
      }
      if (editingSupplierId) {
        await apiClient.patch(
          `/api/v1/shops/${shop.id}/purchasing/suppliers/${editingSupplierId}/`,
          payload,
          { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
        );
        setNotice('Supplier updated.');
      } else {
        await apiClient.post(`/api/v1/shops/${shop.id}/purchasing/suppliers/`, payload, {
          headers: { 'Idempotency-Key': makeIdempotencyKey() },
        });
        setNotice('Supplier created.');
      }
      resetSupplierForm();
      await Promise.all([loadPurchasingData(), loadActiveSuppliers()]);
    } catch (err) {
      setError(extractErr(err, 'Unable to save supplier.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleToggleSupplierStatus = async (sup: Supplier) => {
    if (!canManageSuppliers || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    const action = sup.status === 'ACTIVE' ? 'deactivate' : 'activate';
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/purchasing/suppliers/${sup.id}/${action}/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await Promise.all([loadPurchasingData(), loadActiveSuppliers()]);
      setNotice(`Supplier ${sup.supplier_code} ${action}d.`);
    } catch (err) {
      setError(extractErr(err, `Unable to ${action} supplier.`));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleAddSupplierProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mappingSupplierId || !canManageSuppliers || isSubmitting) return;
    setError(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/purchasing/suppliers/${mappingSupplierId}/products/`,
        {
          variant_id: mapVariantId,
          supplier_sku: mapSupplierSku,
          last_cost_price: mapCostPrice.trim() ? mapCostPrice.trim() : null,
          lead_time_days: mapLeadDays.trim() ? Number(mapLeadDays) : null,
          min_order_quantity: Number(mapMoq || 1),
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setMapVariantId('');
      setMapSupplierSku('');
      setMapCostPrice('');
      setMapLeadDays('');
      setMapMoq('1');
      await loadSupplierProducts(mappingSupplierId);
      setNotice('Supplier SKU mapping added.');
    } catch (err) {
      setError(extractErr(err, 'Unable to add supplier product mapping.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeleteSupplierProduct = async (linkId: string) => {
    if (!mappingSupplierId || !canManageSuppliers || isSubmitting) return;
    setError(null);
    setIsSubmitting(true);
    try {
      await apiClient.delete(
        `/api/v1/shops/${shop.id}/purchasing/suppliers/${mappingSupplierId}/products/${linkId}/`,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await loadSupplierProducts(mappingSupplierId);
    } catch (err) {
      setError(extractErr(err, 'Unable to remove mapping.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreatePO = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canManagePOs || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/purchasing/purchase-orders/`,
        {
          supplier_id: poSupplierId,
          destination_branch_id: poBranchId,
          supplier_reference: poSupplierRef,
          notes: poNotes,
          items: poLines.map((line) => ({
            variant_id: line.variant_id,
            ordered_quantity: Number(line.ordered_quantity),
            unit_cost: line.unit_cost,
            tax_amount: line.tax_amount || '0.00',
          })),
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setShowPOForm(false);
      setPoSupplierRef('');
      setPoNotes('');
      setPoLines([{ variant_id: '', ordered_quantity: '1', unit_cost: '0.00', tax_amount: '0.00' }]);
      await loadPurchasingData();
      setNotice('Draft purchase order created (inventory unchanged until goods are received).');
    } catch (err) {
      setError(extractErr(err, 'Unable to create purchase order.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handlePOAction = async (
    poId: string,
    action: 'submit' | 'approve' | 'cancel' | 'close-short',
    body: Record<string, string> = {}
  ) => {
    if (isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/purchasing/purchase-orders/${poId}/${action}/`,
        body,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      await loadPurchasingData();
      setNotice(`Purchase order ${action} completed.`);
    } catch (err) {
      setError(extractErr(err, `Unable to ${action} purchase order.`));
    } finally {
      setIsSubmitting(false);
    }
  };

  const openReceiveModal = (po: PurchaseOrder) => {
    setReceivingPo(po);
    setRecInvoiceNum('');
    setRecNotes('');
    setRecLines(
      po.items
        .filter((it) => it.remaining_quantity > 0)
        .map((it) => ({
          purchase_order_item_id: it.id,
          accepted_quantity: String(it.remaining_quantity),
          damaged_quantity: '0',
          rejected_quantity: '0',
          discrepancy_reason: '',
        }))
    );
  };

  const handleReceivePO = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!receivingPo || isSubmitting) return;
    const payloadItems = recLines
      .map((l) => ({
        purchase_order_item_id: l.purchase_order_item_id,
        accepted_quantity: Number(l.accepted_quantity || 0),
        damaged_quantity: Number(l.damaged_quantity || 0),
        rejected_quantity: Number(l.rejected_quantity || 0),
        discrepancy_reason: l.discrepancy_reason.trim(),
      }))
      .filter((l) => l.accepted_quantity + l.damaged_quantity + l.rejected_quantity > 0);

    if (payloadItems.length === 0) {
      setError('Enter at least one accepted, damaged, or rejected quantity.');
      return;
    }

    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/purchasing/purchase-orders/${receivingPo.id}/receive/`,
        {
          supplier_invoice_number: recInvoiceNum,
          delivery_notes: recNotes,
          items: payloadItems,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setReceivingPo(null);
      await loadPurchasingData();
      setNotice('Goods receipt recorded and accepted quantities posted to Inventory.');
    } catch (err) {
      setError(extractErr(err, 'Unable to record goods receipt.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const activeBranches = branches.filter((b) => b.status === 'ACTIVE');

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

      {/* Header controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center space-x-2">
          <button
            type="button"
            onClick={() => setSubTab('orders')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'orders'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <FileText className="w-3.5 h-3.5" />
            <span>Purchase Orders ({ordersCount})</span>
          </button>
          <button
            type="button"
            onClick={() => setSubTab('suppliers')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'suppliers'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <Building2 className="w-3.5 h-3.5" />
            <span>Suppliers ({suppliersCount})</span>
          </button>
          <button
            type="button"
            onClick={() => setSubTab('receipts')}
            className={`inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg ${
              subTab === 'receipts'
                ? 'bg-brand-600 text-white'
                : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
            }`}
          >
            <ClipboardCheck className="w-3.5 h-3.5" />
            <span>Goods Receipts ({receiptsCount})</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {supplierFilterId && (
            <button
              type="button"
              onClick={() => {
                setSupplierFilterId('');
                setOrdersPage(1);
                setReceiptsPage(1);
              }}
              className="px-2.5 py-1.5 text-xs bg-indigo-50 text-indigo-700 border border-indigo-200 rounded-lg"
            >
              Clear Supplier Filter
            </button>
          )}
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-2" />
            <input
              type="text"
              placeholder="Search PO, supplier, GRN..."
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
                setSuppliersPage(1);
                setOrdersPage(1);
                setReceiptsPage(1);
              }}
              className="pl-8 pr-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
            />
          </div>
          <button
            type="button"
            onClick={loadPurchasingData}
            className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* PURCHASE ORDERS TAB */}
      {subTab === 'orders' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-gray-500">
              Manual tax fields only (automated GST tax engine is not active). Inventory increases strictly upon goods receiving.
            </p>
            {canManagePOs && (
              <button
                type="button"
                onClick={() => {
                  if (!poBranchId && activeBranch) setPoBranchId(activeBranch.id);
                  setShowPOForm((v) => !v);
                }}
                className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>New Purchase Order</span>
              </button>
            )}
          </div>

          {showPOForm && canManagePOs && (
            <form
              onSubmit={handleCreatePO}
              className="bg-gray-50 border border-gray-200 rounded-xl p-4 space-y-3"
            >
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <div>
                  <label className="block text-xs font-medium text-gray-600 mb-1">Supplier *</label>
                  <select
                    required
                    value={poSupplierId}
                    onChange={(e) => setPoSupplierId(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                  >
                    <option value="">Select active supplier...</option>
                    {activeSuppliersList.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.supplier_code})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-600 mb-1">
                    Destination Branch *
                  </label>
                  <select
                    required
                    value={poBranchId}
                    onChange={(e) => setPoBranchId(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                  >
                    <option value="">Select active branch...</option>
                    {activeBranches.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.code})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-600 mb-1">
                    Supplier Ref / Quote
                  </label>
                  <input
                    type="text"
                    value={poSupplierRef}
                    onChange={(e) => setPoSupplierRef(e.target.value)}
                    placeholder="QTN-2026-01"
                    className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-600 mb-1">Notes</label>
                  <input
                    type="text"
                    value={poNotes}
                    onChange={(e) => setPoNotes(e.target.value)}
                    placeholder="Season restock..."
                    className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                  />
                </div>
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-gray-700">Order Line Items</span>
                  <button
                    type="button"
                    onClick={() =>
                      setPoLines((prev) => [
                        ...prev,
                        {
                          variant_id: '',
                          ordered_quantity: '1',
                          unit_cost: '0.00',
                          tax_amount: '0.00',
                        },
                      ])
                    }
                    className="text-xs text-brand-700 hover:underline"
                  >
                    + Add Line
                  </button>
                </div>
                {poLines.map((line, idx) => (
                  <div key={idx} className="grid grid-cols-1 md:grid-cols-5 gap-2 items-center">
                    <select
                      required
                      value={line.variant_id}
                      onChange={(e) =>
                        setPoLines((prev) =>
                          prev.map((l, i) => (i === idx ? { ...l, variant_id: e.target.value } : l))
                        )
                      }
                      className="md:col-span-2 px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    >
                      <option value="">Select active SKU...</option>
                      {catalogVariants.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.sku} ({v.product_name} · {v.size}/{v.color})
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min={1}
                      required
                      placeholder="Qty"
                      value={line.ordered_quantity}
                      onChange={(e) =>
                        setPoLines((prev) =>
                          prev.map((l, i) =>
                            i === idx ? { ...l, ordered_quantity: e.target.value } : l
                          )
                        )
                      }
                      className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    />
                    <input
                      type="number"
                      step="0.01"
                      min={0}
                      required
                      placeholder="Unit Cost"
                      value={line.unit_cost}
                      onChange={(e) =>
                        setPoLines((prev) =>
                          prev.map((l, i) => (i === idx ? { ...l, unit_cost: e.target.value } : l))
                        )
                      }
                      className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                    />
                    <div className="flex items-center space-x-2">
                      <input
                        type="number"
                        step="0.01"
                        min={0}
                        placeholder="Manual Tax"
                        value={line.tax_amount}
                        onChange={(e) =>
                          setPoLines((prev) =>
                            prev.map((l, i) =>
                              i === idx ? { ...l, tax_amount: e.target.value } : l
                            )
                          )
                        }
                        className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      />
                      {poLines.length > 1 && (
                        <button
                          type="button"
                          onClick={() => setPoLines((prev) => prev.filter((_, i) => i !== idx))}
                          className="text-red-600 p-1"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="flex justify-end space-x-2">
                <button
                  type="button"
                  onClick={() => setShowPOForm(false)}
                  className="px-3 py-1.5 text-xs border border-gray-300 rounded-lg"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
                >
                  Create Draft PO
                </button>
              </div>
            </form>
          )}

          {/* Receiving Modal / Inline Form */}
          {receivingPo && (
            <form
              onSubmit={handleReceivePO}
              className="bg-blue-50 border border-blue-200 rounded-xl p-4 space-y-3"
            >
              <div className="flex items-center justify-between">
                <h5 className="text-sm font-bold text-blue-900">
                  Receive Goods against {receivingPo.po_number} ({receivingPo.destination_branch_code})
                </h5>
                <button
                  type="button"
                  onClick={() => setReceivingPo(null)}
                  className="text-xs text-gray-600 hover:underline"
                >
                  Close
                </button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <input
                  type="text"
                  placeholder="Supplier Invoice / Delivery Note #"
                  value={recInvoiceNum}
                  onChange={(e) => setRecInvoiceNum(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
                <input
                  type="text"
                  placeholder="Delivery Notes"
                  value={recNotes}
                  onChange={(e) => setRecNotes(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>

              <div className="space-y-2">
                {recLines.map((rl, idx) => {
                  const poItem = receivingPo.items.find((x) => x.id === rl.purchase_order_item_id);
                  if (!poItem) return null;
                  return (
                    <div
                      key={rl.purchase_order_item_id}
                      className="bg-white border border-blue-100 rounded-lg p-2.5 grid grid-cols-1 md:grid-cols-6 gap-2 items-center text-xs"
                    >
                      <div className="md:col-span-2">
                        <div className="font-mono font-semibold text-gray-900">{poItem.sku}</div>
                        <div className="text-[11px] text-gray-500">
                          Remaining: {poItem.remaining_quantity} of {poItem.ordered_quantity}
                        </div>
                      </div>
                      <div>
                        <label className="block text-[10px] text-gray-500">Accepted</label>
                        <input
                          type="number"
                          min={0}
                          max={poItem.remaining_quantity}
                          value={rl.accepted_quantity}
                          onChange={(e) =>
                            setRecLines((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, accepted_quantity: e.target.value } : row
                              )
                            )
                          }
                          className="w-full px-2 py-1 border border-gray-300 rounded"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-gray-500">Damaged</label>
                        <input
                          type="number"
                          min={0}
                          max={poItem.remaining_quantity}
                          value={rl.damaged_quantity}
                          onChange={(e) =>
                            setRecLines((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, damaged_quantity: e.target.value } : row
                              )
                            )
                          }
                          className="w-full px-2 py-1 border border-gray-300 rounded"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-gray-500">Rejected</label>
                        <input
                          type="number"
                          min={0}
                          value={rl.rejected_quantity}
                          onChange={(e) =>
                            setRecLines((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, rejected_quantity: e.target.value } : row
                              )
                            )
                          }
                          className="w-full px-2 py-1 border border-gray-300 rounded"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-gray-500">
                          Discrepancy Reason
                        </label>
                        <input
                          type="text"
                          placeholder="Required if dmg/rej > 0"
                          value={rl.discrepancy_reason}
                          onChange={(e) =>
                            setRecLines((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, discrepancy_reason: e.target.value } : row
                              )
                            )
                          }
                          className="w-full px-2 py-1 border border-gray-300 rounded"
                        />
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                >
                  <PackageCheck className="w-3.5 h-3.5" />
                  <span>Confirm Receipt</span>
                </button>
              </div>
            </form>
          )}

          {isLoading && orders.length === 0 ? (
            <div className="flex items-center justify-center py-10 text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin mr-2" />
              Loading purchase orders...
            </div>
          ) : orders.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No purchase orders found.
            </div>
          ) : (
            <div className="space-y-2.5">
              {orders.map((po) => (
                <div
                  key={po.id}
                  className="border border-gray-200 rounded-xl p-4 bg-white space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center space-x-2">
                        <span className="font-mono text-xs font-bold text-gray-900">
                          {po.po_number}
                        </span>
                        <span
                          className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                            PO_BADGE[po.status] || ''
                          }`}
                        >
                          {po.status}
                        </span>
                        <span className="text-xs text-gray-600">
                          {po.supplier_name} → {po.destination_branch_name} ({po.destination_branch_code})
                        </span>
                      </div>
                      <p className="text-[11px] text-gray-500 mt-0.5">
                        Total: {po.currency} {po.total_amount} (Subtotal {po.subtotal_amount} + Configured Tax {po.tax_amount})
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {po.status === 'DRAFT' && canManagePOs && (
                        <>
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => handlePOAction(po.id, 'submit')}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700"
                          >
                            <Send className="w-3 h-3" />
                            <span>Submit</span>
                          </button>
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() =>
                              handlePOAction(po.id, 'cancel', { reason: 'Cancelled before submit' })
                            }
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-red-200 text-red-700 rounded-lg hover:bg-red-50"
                          >
                            <XCircle className="w-3 h-3" />
                            <span>Cancel</span>
                          </button>
                        </>
                      )}
                      {(po.status === 'DRAFT' || po.status === 'SUBMITTED') && canApprovePOs && (
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => handlePOAction(po.id, 'approve')}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-indigo-600 text-white rounded-lg hover:bg-indigo-700"
                        >
                          <CheckCircle2 className="w-3 h-3" />
                          <span>Approve</span>
                        </button>
                      )}
                      {(po.status === 'APPROVED' || po.status === 'PARTIALLY_RECEIVED') &&
                        canManagePOs && (
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => openReceiveModal(po)}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-emerald-600 text-white rounded-lg hover:bg-emerald-700"
                          >
                            <PackageCheck className="w-3 h-3" />
                            <span>Receive Goods</span>
                          </button>
                        )}
                      {po.status === 'PARTIALLY_RECEIVED' && canApprovePOs && (
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => {
                            const rsn = window.prompt('Reason for closing remaining units short:');
                            if (rsn && rsn.trim()) {
                              handlePOAction(po.id, 'close-short', { reason: rsn.trim() });
                            }
                          }}
                          className="px-2.5 py-1 text-xs border border-orange-200 text-orange-700 rounded-lg hover:bg-orange-50"
                        >
                          Close Short
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="min-w-full text-[11px] text-gray-600">
                      <thead>
                        <tr className="border-t border-gray-100 text-gray-500">
                          <th className="text-left py-1">SKU</th>
                          <th className="text-right py-1">Ordered</th>
                          <th className="text-right py-1">Accepted</th>
                          <th className="text-right py-1">Damaged</th>
                          <th className="text-right py-1">Remaining</th>
                          <th className="text-right py-1">Unit Cost</th>
                          <th className="text-right py-1">Line Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {po.items.map((it) => (
                          <tr key={it.id} className="border-t border-gray-50">
                            <td className="py-1 font-mono text-gray-800">{it.sku}</td>
                            <td className="py-1 text-right">{it.ordered_quantity}</td>
                            <td className="py-1 text-right text-emerald-700">
                              {it.received_accepted_quantity}
                            </td>
                            <td className="py-1 text-right text-amber-700">
                              {it.received_damaged_quantity}
                            </td>
                            <td className="py-1 text-right font-semibold">{it.remaining_quantity}</td>
                            <td className="py-1 text-right">{it.unit_cost}</td>
                            <td className="py-1 text-right font-medium text-gray-800">
                              {it.line_total}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}

          {ordersCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {ordersCount} purchase orders</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={ordersPage <= 1}
                  onClick={() => setOrdersPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={ordersPage * 50 >= ordersCount}
                  onClick={() => setOrdersPage((p) => p + 1)}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* SUPPLIERS TAB */}
      {subTab === 'suppliers' && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <p className="text-xs text-gray-500">
              Shop-scoped vendor records, deactivation, and catalog SKU sourcing links.
            </p>
            {canManageSuppliers && (
              <button
                type="button"
                onClick={() => {
                  resetSupplierForm();
                  setShowSupplierForm(true);
                }}
                className="inline-flex items-center space-x-1 px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Supplier</span>
              </button>
            )}
          </div>

          {showSupplierForm && canManageSuppliers && (
            <form
              onSubmit={handleSaveSupplier}
              className="bg-gray-50 border border-gray-200 rounded-xl p-4 grid grid-cols-1 md:grid-cols-4 gap-3"
            >
              <input
                type="text"
                required
                placeholder="Supplier Name *"
                value={supName}
                onChange={(e) => setSupName(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              {!editingSupplierId && (
                <input
                  type="text"
                  placeholder="Code (optional, auto SUP-XXXX)"
                  value={supCode}
                  onChange={(e) => setSupCode(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              )}
              <input
                type="text"
                placeholder="Contact Person"
                value={supContact}
                onChange={(e) => setSupContact(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="email"
                placeholder="Email"
                value={supEmail}
                onChange={(e) => setSupEmail(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                placeholder="Phone"
                value={supPhone}
                onChange={(e) => setSupPhone(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                placeholder="Tax ID (optional)"
                value={supTaxId}
                onChange={(e) => setSupTaxId(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                placeholder="City"
                value={supCity}
                onChange={(e) => setSupCity(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <input
                type="text"
                placeholder="Payment Terms (e.g. Net 30)"
                value={supTerms}
                onChange={(e) => setSupTerms(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
              />
              <div className="md:col-span-4 flex justify-end space-x-2">
                <button
                  type="button"
                  onClick={resetSupplierForm}
                  className="px-3 py-1.5 text-xs border border-gray-300 rounded-lg"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg"
                >
                  {editingSupplierId ? 'Update Supplier' : 'Create Supplier'}
                </button>
              </div>
            </form>
          )}

          {mappingSupplierId && (
            <div className="bg-gray-50 border border-gray-200 rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h5 className="text-xs font-bold text-gray-800">Supplier SKU Mappings</h5>
                <button
                  type="button"
                  onClick={() => setMappingSupplierId(null)}
                  className="text-xs text-gray-600 hover:underline"
                >
                  Close
                </button>
              </div>
              {canManageSuppliers && (
                <form
                  onSubmit={handleAddSupplierProduct}
                  className="grid grid-cols-1 md:grid-cols-6 gap-2 items-center"
                >
                  <select
                    required
                    value={mapVariantId}
                    onChange={(e) => setMapVariantId(e.target.value)}
                    className="md:col-span-2 px-2 py-1.5 text-xs border border-gray-300 rounded bg-white"
                  >
                    <option value="">Select SKU...</option>
                    {catalogVariants.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.sku} ({v.product_name})
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    placeholder="Supplier SKU"
                    value={mapSupplierSku}
                    onChange={(e) => setMapSupplierSku(e.target.value)}
                    className="px-2 py-1.5 text-xs border border-gray-300 rounded bg-white"
                  />
                  <input
                    type="number"
                    step="0.01"
                    min={0}
                    placeholder="Cost"
                    value={mapCostPrice}
                    onChange={(e) => setMapCostPrice(e.target.value)}
                    className="px-2 py-1.5 text-xs border border-gray-300 rounded bg-white"
                  />
                  <input
                    type="number"
                    min={0}
                    placeholder="Lead Days"
                    value={mapLeadDays}
                    onChange={(e) => setMapLeadDays(e.target.value)}
                    className="px-2 py-1.5 text-xs border border-gray-300 rounded bg-white"
                  />
                  <div className="flex space-x-1">
                    <input
                      type="number"
                      min={1}
                      placeholder="MOQ"
                      value={mapMoq}
                      onChange={(e) => setMapMoq(e.target.value)}
                      className="w-16 px-2 py-1.5 text-xs border border-gray-300 rounded bg-white"
                    />
                    <button
                      type="submit"
                      disabled={isSubmitting}
                      className="px-2.5 py-1.5 text-xs bg-brand-600 text-white rounded"
                    >
                      Map
                    </button>
                  </div>
                </form>
              )}
              <div className="space-y-1 text-xs">
                {supplierProducts.length === 0 ? (
                  <p className="text-gray-500">No SKU mappings yet.</p>
                ) : (
                  supplierProducts.map((sp) => (
                    <div
                      key={sp.id}
                      className="flex items-center justify-between bg-white px-3 py-1.5 rounded border border-gray-200"
                    >
                      <span>
                        <strong className="font-mono">{sp.sku}</strong> ({sp.product_name}) · Vendor SKU:{' '}
                        {sp.supplier_sku || '—'} · Cost: {sp.last_cost_price ?? '—'} · MOQ:{' '}
                        {sp.min_order_quantity}
                      </span>
                      {canManageSuppliers && (
                        <button
                          type="button"
                          onClick={() => handleDeleteSupplierProduct(sp.id)}
                          className="text-red-600 hover:underline"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {suppliers.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No suppliers registered yet.
            </div>
          ) : (
            <div className="space-y-2">
              {suppliers.map((sup) => (
                <div
                  key={sup.id}
                  className="border border-gray-200 rounded-xl p-4 bg-white flex flex-wrap items-center justify-between gap-3"
                >
                  <div>
                    <div className="flex items-center space-x-2">
                      <span className="font-mono text-xs font-bold text-gray-900">
                        {sup.supplier_code}
                      </span>
                      <span className="text-sm font-semibold text-gray-900">{sup.name}</span>
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                          SUPPLIER_BADGE[sup.status] || ''
                        }`}
                      >
                        {sup.status}
                      </span>
                    </div>
                    <p className="text-xs text-gray-500 mt-0.5">
                      {sup.contact_person || 'No contact'} · {sup.phone || '—'} · {sup.email || '—'} · POs:{' '}
                      {sup.purchase_orders_count}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setSupplierFilterId(sup.id);
                        setSubTab('orders');
                        setOrdersPage(1);
                        setReceiptsPage(1);
                      }}
                      className="px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                    >
                      History
                    </button>
                    <button
                      type="button"
                      onClick={() => loadSupplierProducts(sup.id)}
                      className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                    >
                      <Link2 className="w-3 h-3" />
                      <span>SKUs</span>
                    </button>
                    {canManageSuppliers && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setEditingSupplierId(sup.id);
                            setSupName(sup.name);
                            setSupContact(sup.contact_person);
                            setSupEmail(sup.email);
                            setSupPhone(sup.phone);
                            setSupTaxId(sup.tax_identifier);
                            setSupCity(sup.city);
                            setSupTerms(sup.payment_terms);
                            setShowSupplierForm(true);
                          }}
                          className="px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => handleToggleSupplierStatus(sup)}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                        >
                          <Power className="w-3 h-3" />
                          <span>{sup.status === 'ACTIVE' ? 'Deactivate' : 'Activate'}</span>
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {suppliersCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {suppliersCount} suppliers</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={suppliersPage <= 1}
                  onClick={() => setSuppliersPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={suppliersPage * 50 >= suppliersCount}
                  onClick={() => setSuppliersPage((p) => p + 1)}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* RECEIPTS TAB */}
      {subTab === 'receipts' && (
        <div className="space-y-4">
          {receipts.length === 0 ? (
            <div className="p-8 text-center border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
              No goods receipts recorded yet.
            </div>
          ) : (
            <div className="space-y-2.5">
              {receipts.map((grn) => (
                <div
                  key={grn.id}
                  className="border border-gray-200 rounded-xl p-4 bg-white space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center space-x-2">
                      <span className="font-mono text-xs font-bold text-gray-900">
                        {grn.receipt_number}
                      </span>
                      <span className="text-xs text-gray-600">
                        PO: <span className="font-mono">{grn.po_number}</span> · Branch:{' '}
                        {grn.branch_code}
                      </span>
                      {grn.supplier_invoice_number && (
                        <span className="text-[11px] px-2 py-0.5 bg-gray-100 rounded text-gray-700">
                          Inv: {grn.supplier_invoice_number}
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] text-gray-500">
                      {new Date(grn.received_at).toLocaleString()}
                      {grn.inventory_operation ? ' · Stock Posted' : ' · Zero Accepted Stock'}
                    </span>
                  </div>
                  <div className="text-[11px] text-gray-600 space-y-1">
                    {grn.items.map((it) => (
                      <div key={it.id} className="flex flex-wrap justify-between border-t border-gray-50 pt-1">
                        <span>
                          <strong className="font-mono">{it.sku}</strong> — Accepted:{' '}
                          <span className="text-emerald-700 font-semibold">{it.accepted_quantity}</span>,
                          Damaged: <span className="text-amber-700">{it.damaged_quantity}</span>, Rejected:{' '}
                          <span className="text-red-700">{it.rejected_quantity}</span>
                          {it.discrepancy_reason ? ` (${it.discrepancy_reason})` : ''}
                        </span>
                        <span>Cost Snapshot: {it.unit_cost_snapshot}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          {receiptsCount > 50 && (
            <div className="flex items-center justify-between text-xs text-gray-600">
              <span>Total: {receiptsCount} receipts</span>
              <div className="flex space-x-2">
                <button
                  type="button"
                  disabled={receiptsPage <= 1}
                  onClick={() => setReceiptsPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={receiptsPage * 50 >= receiptsCount}
                  onClick={() => setReceiptsPage((p) => p + 1)}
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
