import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Barcode,
  CheckCircle2,
  CreditCard,
  Hash,
  History,
  Loader2,
  Minus,
  Plus,
  Printer,
  QrCode,
  Receipt,
  RefreshCw,
  RotateCcw,
  Search,
  ShoppingCart,
  Trash2,
  Wallet,
  XCircle,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { PaginationBar } from '../../components/PaginationBar';
import { CustomerSummary } from '../customers/types';
import { Branch, Shop } from '../shops/types';
import { CodePreviewModal, CodePreviewTarget } from '../catalog/CodePreviewModal';
import { POSReturnsPanel } from './POSReturnsPanel';
import {
  PaginatedResponse,
  POSCatalogItem,
  POSPaymentMethod,
  POSReceipt,
  POSSale,
  POSSerialSummary,
} from './types';

interface POSWorkspaceProps {
  shop: Shop;
  branches: Branch[];
  activeBranch: Branch | null;
  canOperatePOS: boolean;
  isCurrentBranchManager?: boolean;
  onSelectBranch: (branch: Branch) => void;
}

interface LocalCartLine {
  variant_id: string;
  product_name: string;
  product_code: string;
  sku: string;
  internal_barcode: string;
  size: string;
  color: string;
  unit_price: string;
  available: number;
  quantity: number;
  track_serial_numbers: boolean;
  selected_serials: POSSerialSummary[];
  available_serials: POSSerialSummary[];
}

const SALE_STATUS_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  COMPLETED: 'bg-green-50 text-green-700 border-green-200',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
};

const PAY_STATUS_BADGE: Record<string, string> = {
  UNPAID: 'bg-gray-100 text-gray-700 border-gray-300',
  PARTIAL: 'bg-blue-50 text-blue-700 border-blue-200',
  FAILED: 'bg-red-50 text-red-700 border-red-200',
  PAID: 'bg-emerald-50 text-emerald-700 border-emerald-200',
};

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `pos-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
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

export const POSWorkspace: React.FC<POSWorkspaceProps> = ({
  shop,
  branches,
  activeBranch,
  canOperatePOS,
  isCurrentBranchManager = false,
  onSelectBranch,
}) => {
  const activeBranches = useMemo(
    () => branches.filter((b) => b.status === 'ACTIVE'),
    [branches]
  );

  const [subTab, setSubTab] = useState<'register' | 'history' | 'returns'>('register');
  const [returnSaleIdPrefill, setReturnSaleIdPrefill] = useState<string | null>(null);
  const [selectedBranchId, setSelectedBranchId] = useState<string>(
    activeBranch?.status === 'ACTIVE'
      ? activeBranch.id
      : activeBranches[0]?.id || ''
  );

  useEffect(() => {
    setCustomerId(null);
    setSelectedCustomerCode('');
    setCustomerName('');
    setCustomerPhone('');
    setCustomerLookupQuery('');
    setCustomerResults([]);
    setShowQuickCustomer(false);
    setActiveDraft(null);
    setCart([]);
    setReturnSaleIdPrefill(null);
    setCodePreviewTarget(null);
  }, [shop.id]);

  useEffect(() => {
    if (activeBranch && activeBranch.status === 'ACTIVE') {
      setSelectedBranchId(activeBranch.id);
    } else if (!activeBranches.some((b) => b.id === selectedBranchId)) {
      setSelectedBranchId(activeBranches[0]?.id || '');
    }
  }, [activeBranch, activeBranches, selectedBranchId]);

  const currentBranch = useMemo(
    () => activeBranches.find((b) => b.id === selectedBranchId) || null,
    [activeBranches, selectedBranchId]
  );

  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  // Catalog lookup state
  const [catalogSearch, setCatalogSearch] = useState('');
  const [inStockOnly, setInStockOnly] = useState(false);
  const [catalogItems, setCatalogItems] = useState<POSCatalogItem[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [serialScanInput, setSerialScanInput] = useState('');
  const [serialLookupBusy, setSerialLookupBusy] = useState(false);

  // Local Cart + Active Draft state
  const [cart, setCart] = useState<LocalCartLine[]>([]);
  const [activeDraft, setActiveDraft] = useState<POSSale | null>(null);
  const [customerId, setCustomerId] = useState<string | null>(null);
  const [selectedCustomerCode, setSelectedCustomerCode] = useState('');
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');
  const [saleNotes, setSaleNotes] = useState('');
  const [customerLookupQuery, setCustomerLookupQuery] = useState('');
  const [customerResults, setCustomerResults] = useState<CustomerSummary[]>([]);
  const [customerSearching, setCustomerSearching] = useState(false);
  const [showQuickCustomer, setShowQuickCustomer] = useState(false);
  const [quickCustName, setQuickCustName] = useState('');
  const [quickCustPhone, setQuickCustPhone] = useState('');
  const [quickCustEmail, setQuickCustEmail] = useState('');

  // Payment form state
  const [paymentMethod, setPaymentMethod] = useState<POSPaymentMethod>('CASH');
  const [tenderedAmount, setTenderedAmount] = useState('');
  const [externalConfirmed, setExternalConfirmed] = useState(false);
  const [externalReference, setExternalReference] = useState('');
  const [confirmationNotes, setConfirmationNotes] = useState('');

  // History & Receipt modal state
  const [sales, setSales] = useState<POSSale[]>([]);
  const [salesPage, setSalesPage] = useState(1);
  const [salesCount, setSalesCount] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyStatusFilter, setHistoryStatusFilter] = useState('');
  const [historySearch, setHistorySearch] = useState('');
  const [onlyRecovery, setOnlyRecovery] = useState(false);
  const [receiptModal, setReceiptModal] = useState<POSReceipt | null>(null);
  const [codePreviewTarget, setCodePreviewTarget] = useState<CodePreviewTarget | null>(null);

  const loadCatalog = useCallback(
    async (queryOverride?: string) => {
      if (!currentBranch) {
        setCatalogItems([]);
        return;
      }
      setCatalogLoading(true);
      try {
        const params: Record<string, string> = {};
        const q = queryOverride !== undefined ? queryOverride : catalogSearch;
        if (q.trim()) params.search = q.trim();
        if (inStockOnly) params.in_stock_only = 'true';
        const res = await apiClient.get<PaginatedResponse<POSCatalogItem>>(
          `/api/v1/shops/${shop.id}/pos/branches/${currentBranch.id}/catalog/`,
          { params }
        );
        const items = res.data.results || [];
        setCatalogItems(items);
        setCart((prev) =>
          prev.map((line) => {
            const refreshed = items.find((it) => it.variant_id === line.variant_id);
            if (!refreshed) return line;
            return {
              ...line,
              available: refreshed.available,
              track_serial_numbers: Boolean(refreshed.track_serial_numbers),
              available_serials: refreshed.available_serials || line.available_serials,
            };
          })
        );
      } catch (err) {
        setCatalogItems([]);
        setError(extractErr(err, 'Failed to load branch catalog for POS.'));
      } finally {
        setCatalogLoading(false);
      }
    },
    [shop.id, currentBranch, catalogSearch, inStockOnly]
  );

  const handleLoadVariantSerials = async (variantId: string) => {
    if (!currentBranch) return;
    setError(null);
    try {
      const res = await apiClient.get<
        PaginatedResponse<{
          id: string;
          serial_number: string;
          notes: string;
          status: string;
          branch_id: string | null;
        }>
      >(`/api/v1/shops/${shop.id}/pos/branches/${currentBranch.id}/serials/`, {
        params: { variant_id: variantId, status: 'IN_STOCK', page_size: '200' },
      });
      const fetched: POSSerialSummary[] = (res.data.results || []).map((r) => ({
        id: r.id,
        serial_number: r.serial_number,
        notes: r.notes,
        status: r.status,
        branch_id: r.branch_id,
      }));
      setCart((prev) =>
        prev.map((line) =>
          line.variant_id === variantId ? { ...line, available_serials: fetched } : line
        )
      );
    } catch (err) {
      setError(extractErr(err, 'Unable to load available branch serials.'));
    }
  };

  const handleScanSerialLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const raw = serialScanInput.trim();
    if (!currentBranch || !raw || serialLookupBusy) return;
    if (!canOperatePOS) return;
    if (hasConfirmedPaymentOnDraft) {
      setError('Cannot modify cart after confirmed payment on the active draft.');
      return;
    }
    setSerialLookupBusy(true);
    setError(null);
    setNotice(null);
    try {
      const isQr =
        raw.toLowerCase().startsWith('http') ||
        raw.toUpperCase().startsWith('RETAILONE') ||
        raw.startsWith('/api/');
      const res = await apiClient.get<
        PaginatedResponse<{
          id: string;
          serial_number: string;
          status: string;
          product_id: string;
          product_code: string;
          product_name: string;
          variant_id: string;
          sku: string;
          size: string;
          color: string;
          unit_price: string | null;
          branch_id: string | null;
          notes: string;
        }>
      >(`/api/v1/shops/${shop.id}/pos/branches/${currentBranch.id}/serials/`, {
        params: isQr ? { qr: raw, status: 'ALL' } : { barcode: raw, status: 'ALL' },
      });
      const rows = res.data.results || [];
      if (rows.length === 0) {
        setError(`No serial or SKU matching '${raw}' was found at branch ${currentBranch.code}.`);
        return;
      }

      if (rows.length > 1) {
        const inStockRows = rows.filter((r) => r.status === 'IN_STOCK');
        if (inStockRows.length === 0) {
          setError(
            `All ${rows.length} serials matching '${raw}' at ${currentBranch.code} are unavailable for sale.`
          );
          return;
        }
        const first = inStockRows[0];
        const availSummaries: POSSerialSummary[] = inStockRows.map((r) => ({
          id: r.id,
          serial_number: r.serial_number,
          notes: r.notes,
          status: r.status,
          branch_id: r.branch_id,
        }));
        const autoSelected = availSummaries.length === 1 ? [availSummaries[0]] : [];
        setCart((prev) => {
          const existing = prev.find((c) => c.variant_id === first.variant_id);
          if (existing) {
            return prev.map((c) =>
              c.variant_id === first.variant_id
                ? {
                    ...c,
                    available: Math.max(c.available, availSummaries.length),
                    track_serial_numbers: true,
                    available_serials: availSummaries,
                    selected_serials:
                      autoSelected.length === 1 && !c.selected_serials.some((s) => s.id === autoSelected[0].id)
                        ? [...c.selected_serials, autoSelected[0]]
                        : c.selected_serials,
                  }
                : c
            );
          }
          return [
            ...prev,
            {
              variant_id: first.variant_id,
              product_name: first.product_name,
              product_code: first.product_code,
              sku: first.sku,
              internal_barcode: '',
              size: first.size,
              color: first.color,
              unit_price: first.unit_price || '0.00',
              available: availSummaries.length,
              quantity: 1,
              track_serial_numbers: true,
              selected_serials: autoSelected,
              available_serials: availSummaries,
            },
          ];
        });
        setSerialScanInput('');
        setNotice(
          availSummaries.length === 1
            ? `Scanned & added serial ${availSummaries[0].serial_number} (${first.sku}).`
            : `Found ${availSummaries.length} IN_STOCK serials for ${first.sku}; pick serial(s) in the cart.`
        );
        return;
      }

      const match = rows[0];
      if (match.status !== 'IN_STOCK') {
        setError(
          `Serial ${match.serial_number} (${match.sku}) has status ${match.status} at ${currentBranch.code} and cannot be sold.`
        );
        return;
      }
      const serialSummary: POSSerialSummary = {
        id: match.id,
        serial_number: match.serial_number,
        notes: match.notes,
        status: match.status,
        branch_id: match.branch_id,
      };
      setCart((prev) => {
        const existing = prev.find((c) => c.variant_id === match.variant_id);
        if (existing) {
          if (existing.selected_serials.some((s) => s.id === serialSummary.id)) {
            return prev;
          }
          const nextSerials = [...existing.selected_serials, serialSummary];
          return prev.map((c) =>
            c.variant_id === match.variant_id
              ? {
                  ...c,
                  track_serial_numbers: true,
                  selected_serials: nextSerials,
                  quantity: Math.max(c.quantity, nextSerials.length),
                }
              : c
          );
        }
        return [
          ...prev,
          {
            variant_id: match.variant_id,
            product_name: match.product_name,
            product_code: match.product_code,
            sku: match.sku,
            internal_barcode: '',
            size: match.size,
            color: match.color,
            unit_price: match.unit_price || '0.00',
            available: 1,
            quantity: 1,
            track_serial_numbers: true,
            selected_serials: [serialSummary],
            available_serials: [serialSummary],
          },
        ];
      });
      setSerialScanInput('');
      setNotice(`Scanned & added serial ${match.serial_number} (${match.sku}).`);
    } catch (err) {
      setError(extractErr(err, 'Serial lookup failed.'));
    } finally {
      setSerialLookupBusy(false);
    }
  };

  const loadSales = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const params: Record<string, string | number> = { page: salesPage };
      if (historyStatusFilter) params.status = historyStatusFilter;
      if (historySearch.trim()) params.search = historySearch.trim();
      if (onlyRecovery) params.reconciliation_required = 'true';
      const res = await apiClient.get<PaginatedResponse<POSSale>>(
        `/api/v1/shops/${shop.id}/pos/sales/`,
        { params }
      );
      setSales(res.data.results || []);
      setSalesCount(res.data.count || 0);
    } catch (err) {
      setError(extractErr(err, 'Failed to load POS sales history.'));
    } finally {
      setHistoryLoading(false);
    }
  }, [shop.id, historyStatusFilter, historySearch, onlyRecovery, salesPage]);

  useEffect(() => {
    setSalesPage(1);
  }, [shop.id, historyStatusFilter, historySearch, onlyRecovery]);

  useEffect(() => {
    loadCatalog();
  }, [loadCatalog]);

  useEffect(() => {
    loadSales();
  }, [loadSales]);

  const cartTotalNumber = useMemo(() => {
    if (activeDraft) return parseFloat(activeDraft.total_amount);
    return cart.reduce((acc, line) => acc + parseFloat(line.unit_price) * line.quantity, 0);
  }, [activeDraft, cart]);

  const remainingDueNumber = useMemo(() => {
    if (activeDraft) return parseFloat(activeDraft.remaining_due_amount);
    return cartTotalNumber;
  }, [activeDraft, cartTotalNumber]);

  const cashChangeNumber = useMemo(() => {
    if (paymentMethod !== 'CASH') return 0;
    const t = parseFloat(tenderedAmount);
    if (Number.isNaN(t)) return 0;
    return Math.max(0, t - remainingDueNumber);
  }, [paymentMethod, tenderedAmount, remainingDueNumber]);

  const hasConfirmedPaymentOnDraft = Boolean(
    activeDraft && activeDraft.payments.some((p) => p.status === 'CONFIRMED')
  );

  const handleAddToCart = (item: POSCatalogItem) => {
    if (!canOperatePOS) return;
    if (hasConfirmedPaymentOnDraft) {
      setError('Cannot modify cart after confirmed payment on the active draft. Complete or start a new sale.');
      return;
    }
    setError(null);
    const matched =
      item.matched_serial && item.matched_serial.status === 'IN_STOCK'
        ? {
            id: item.matched_serial.id,
            serial_number: item.matched_serial.serial_number,
            status: item.matched_serial.status,
            branch_id: item.matched_serial.branch_id,
          }
        : null;
    if (item.matched_serial && item.matched_serial.status !== 'IN_STOCK') {
      setError(
        `Scanned serial ${item.matched_serial.serial_number} is ${item.matched_serial.status}; select an IN_STOCK serial instead.`
      );
    }
    setCart((prev) => {
      const existing = prev.find((c) => c.variant_id === item.variant_id);
      if (existing) {
        const nextSerials =
          matched && !existing.selected_serials.some((s) => s.id === matched.id)
            ? [...existing.selected_serials, matched]
            : existing.selected_serials;
        return prev.map((c) =>
          c.variant_id === item.variant_id
            ? {
                ...c,
                quantity: Math.max(c.quantity + 1, nextSerials.length),
                available: item.available,
                track_serial_numbers: Boolean(item.track_serial_numbers),
                selected_serials: nextSerials,
                available_serials: item.available_serials || c.available_serials,
              }
            : c
        );
      }
      return [
        ...prev,
        {
          variant_id: item.variant_id,
          product_name: item.product_name,
          product_code: item.product_code,
          sku: item.sku,
          internal_barcode: item.internal_barcode,
          size: item.size,
          color: item.color,
          unit_price: item.unit_price,
          available: item.available,
          quantity: 1,
          track_serial_numbers: Boolean(item.track_serial_numbers),
          selected_serials: matched ? [matched] : [],
          available_serials: item.available_serials || [],
        },
      ];
    });
  };

  const handleUpdateQty = (variantId: string, delta: number) => {
    if (hasConfirmedPaymentOnDraft) {
      setError('Cannot modify cart quantities after a confirmed payment is recorded.');
      return;
    }
    setCart((prev) =>
      prev
        .map((c) => {
          if (c.variant_id !== variantId) return c;
          const nextQty = c.quantity + delta;
          return {
            ...c,
            quantity: nextQty,
            selected_serials:
              nextQty > 0 && c.selected_serials.length > nextQty
                ? c.selected_serials.slice(0, nextQty)
                : c.selected_serials,
          };
        })
        .filter((c) => c.quantity > 0)
    );
  };

  const handleAssignSerialToLine = (variantId: string, serial: POSSerialSummary) => {
    if (hasConfirmedPaymentOnDraft) return;
    setError(null);
    setCart((prev) =>
      prev.map((c) => {
        if (c.variant_id !== variantId) return c;
        if (c.selected_serials.some((s) => s.id === serial.id)) return c;
        if (c.selected_serials.length >= c.quantity) {
          return {
            ...c,
            selected_serials: [...c.selected_serials, serial],
            quantity: c.selected_serials.length + 1,
          };
        }
        return { ...c, selected_serials: [...c.selected_serials, serial] };
      })
    );
  };

  const handleRemoveSerialFromLine = (variantId: string, serialId: string) => {
    if (hasConfirmedPaymentOnDraft) return;
    setError(null);
    setCart((prev) =>
      prev.map((c) =>
        c.variant_id === variantId
          ? { ...c, selected_serials: c.selected_serials.filter((s) => s.id !== serialId) }
          : c
      )
    );
  };

  const resetRegister = () => {
    setCart([]);
    setActiveDraft(null);
    setCustomerId(null);
    setSelectedCustomerCode('');
    setCustomerName('');
    setCustomerPhone('');
    setCustomerLookupQuery('');
    setCustomerResults([]);
    setShowQuickCustomer(false);
    setSaleNotes('');
    setTenderedAmount('');
    setExternalConfirmed(false);
    setExternalReference('');
    setConfirmationNotes('');
  };

  const syncDraftFromResponse = (sale: POSSale) => {
    setActiveDraft(sale);
    setCustomerId(sale.customer_id || null);
    setSelectedCustomerCode(sale.customer_code || '');
    setCustomerName(sale.customer_name || '');
    setCustomerPhone(sale.customer_phone || '');
    setSaleNotes(sale.notes || '');
    setCart((prevCart) =>
      sale.items.map((it) => {
        const oldLine = prevCart.find((c) => c.variant_id === it.variant_id);
        return {
          variant_id: it.variant_id,
          product_name: it.product_name_snapshot,
          product_code: it.product_code_snapshot,
          sku: it.sku_snapshot,
          internal_barcode: it.barcode_snapshot,
          size: it.size_snapshot,
          color: it.color_snapshot,
          unit_price: it.unit_price,
          available: oldLine?.available ?? 0,
          quantity: it.quantity,
          track_serial_numbers: Boolean(it.track_serial_numbers),
          selected_serials: (it.serials || []).map((s) => ({
            id: s.id,
            serial_number: s.serial_number,
          })),
          available_serials: oldLine?.available_serials || [],
        };
      })
    );
  };

  const handleSearchCustomers = async (q: string) => {
    setCustomerLookupQuery(q);
    const trimmed = q.trim();
    if (!trimmed) {
      setCustomerResults([]);
      return;
    }
    setCustomerSearching(true);
    try {
      const res = await apiClient.get<PaginatedResponse<CustomerSummary>>(
        `/api/v1/shops/${shop.id}/customers/`,
        { params: { status: 'ACTIVE', search: trimmed } }
      );
      setCustomerResults(res.data.results || []);
    } catch {
      setCustomerResults([]);
    } finally {
      setCustomerSearching(false);
    }
  };

  const handleSelectCustomer = (cust: CustomerSummary) => {
    setCustomerId(cust.id);
    setSelectedCustomerCode(cust.customer_code);
    setCustomerName(cust.full_name);
    setCustomerPhone(cust.phone);
    setCustomerResults([]);
    setCustomerLookupQuery('');
  };

  const handleClearCustomer = () => {
    setCustomerId(null);
    setSelectedCustomerCode('');
  };

  const handleQuickCreateCustomer = async () => {
    if (!quickCustName.trim() || isBusy) return;
    setError(null);
    setIsBusy(true);
    try {
      const res = await apiClient.post<CustomerSummary>(
        `/api/v1/shops/${shop.id}/customers/`,
        {
          full_name: quickCustName.trim(),
          phone: quickCustPhone.trim(),
          email: quickCustEmail.trim(),
          home_branch_id: currentBranch?.id || null,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      handleSelectCustomer(res.data);
      setQuickCustName('');
      setQuickCustPhone('');
      setQuickCustEmail('');
      setShowQuickCustomer(false);
      setNotice(`Linked new customer ${res.data.customer_code} · ${res.data.full_name}`);
    } catch (err) {
      setError(extractErr(err, 'Unable to create customer profile.'));
    } finally {
      setIsBusy(false);
    }
  };

  const buildValidatedCartItemsPayload = () => {
    for (const c of cart) {
      if (c.track_serial_numbers && c.selected_serials.length !== c.quantity) {
        setError(
          `Serialized SKU ${c.sku} requires exactly ${c.quantity} serial number(s) (${c.selected_serials.length} selected).`
        );
        return null;
      }
    }
    return cart.map((c) => ({
      variant_id: c.variant_id,
      quantity: c.quantity,
      ...(c.track_serial_numbers
        ? { serial_ids: c.selected_serials.map((s) => s.id) }
        : {}),
    }));
  };

  const handleSaveOrUpdateDraft = async (): Promise<POSSale | null> => {
    if (!currentBranch || cart.length === 0 || isBusy) return null;
    setError(null);
    const itemsPayload = hasConfirmedPaymentOnDraft ? undefined : buildValidatedCartItemsPayload();
    if (!hasConfirmedPaymentOnDraft && !itemsPayload) return null;
    setIsBusy(true);
    try {
      const payload = {
        branch_id: currentBranch.id,
        customer_id: customerId,
        customer_name: customerName,
        customer_phone: customerPhone,
        notes: saleNotes,
        items: itemsPayload,
      };
      const headers = { 'Idempotency-Key': makeIdempotencyKey() };
      const res = activeDraft
        ? await apiClient.patch<POSSale>(
            `/api/v1/shops/${shop.id}/pos/sales/${activeDraft.id}/`,
            hasConfirmedPaymentOnDraft
              ? { customer_name: customerName, customer_phone: customerPhone, notes: saleNotes }
              : {
                  customer_name: customerName,
                  customer_phone: customerPhone,
                  notes: saleNotes,
                  items: payload.items,
                },
            { headers }
          )
        : await apiClient.post<POSSale>(`/api/v1/shops/${shop.id}/pos/sales/`, payload, { headers });
      syncDraftFromResponse(res.data);
      setNotice(`Draft ${res.data.sale_number} saved.`);
      await Promise.all([loadCatalog(), loadSales()]);
      return res.data;
    } catch (err) {
      setError(extractErr(err, 'Unable to save draft sale.'));
      return null;
    } finally {
      setIsBusy(false);
    }
  };

  const handleFastCheckout = async () => {
    if (!currentBranch || cart.length === 0 || isBusy) return;
    if (paymentMethod !== 'CASH' && !externalConfirmed) {
      setError('Check explicit cashier confirmation before completing an external UPI/Card checkout.');
      return;
    }
    setError(null);
    setNotice(null);
    const itemsPayload = buildValidatedCartItemsPayload();
    if (!itemsPayload) return;
    setIsBusy(true);
    try {
      const totalStr = cartTotalNumber.toFixed(2);
      const tenderedStr =
        paymentMethod === 'CASH'
          ? (tenderedAmount.trim() ? parseFloat(tenderedAmount).toFixed(2) : totalStr)
          : totalStr;
      const res = await apiClient.post<{ sale: POSSale; receipt: POSReceipt }>(
        `/api/v1/shops/${shop.id}/pos/branches/${currentBranch.id}/checkout/`,
        {
          customer_id: customerId || undefined,
          customer_name: customerName,
          customer_phone: customerPhone,
          notes: saleNotes,
          items: itemsPayload,
          payment: {
            payment_method: paymentMethod,
            amount: totalStr,
            tendered_amount: tenderedStr,
            confirmed_received: paymentMethod === 'CASH' ? true : externalConfirmed,
            external_reference: externalReference,
            confirmation_notes: confirmationNotes,
          },
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice(`Completed ${res.data.sale.sale_number} · Receipt ${res.data.receipt.receipt_number}`);
      setReceiptModal(res.data.receipt);
      resetRegister();
      await Promise.all([loadCatalog(), loadSales()]);
    } catch (err) {
      setError(extractErr(err, 'Checkout failed. Stock was not deducted.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleRecordPaymentOnDraft = async () => {
    if (!currentBranch || cart.length === 0 || isBusy) return;
    setError(null);
    setNotice(null);

    let draft = activeDraft;
    if (!draft || (!hasConfirmedPaymentOnDraft && draft.status === 'DRAFT')) {
      draft = await handleSaveOrUpdateDraft();
      if (!draft) return;
    }

    setIsBusy(true);
    try {
      const amountStr = draft.remaining_due_amount;
      const tenderedStr =
        paymentMethod === 'CASH'
          ? (tenderedAmount.trim() ? parseFloat(tenderedAmount).toFixed(2) : amountStr)
          : amountStr;
      const res = await apiClient.post<{ payment: unknown; sale: POSSale }>(
        `/api/v1/shops/${shop.id}/pos/sales/${draft.id}/payments/`,
        {
          payment_method: paymentMethod,
          amount: amountStr,
          tendered_amount: tenderedStr,
          confirmed_received: paymentMethod === 'CASH' ? true : externalConfirmed,
          external_reference: externalReference,
          confirmation_notes: confirmationNotes,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      syncDraftFromResponse(res.data.sale);
      setExternalConfirmed(false);
      setExternalReference('');
      setConfirmationNotes('');
      setNotice(
        res.data.sale.payment_status === 'PAID'
          ? `Payment confirmed on ${res.data.sale.sale_number}. Ready to complete & deduct stock.`
          : `Payment recorded as PENDING on ${res.data.sale.sale_number}. Confirm receipt once customer pays.`
      );
      await loadSales();
    } catch (err) {
      setError(extractErr(err, 'Failed to record payment on draft sale.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleConfirmPendingPayment = async (saleId: string, paymentId: string) => {
    if (!activeDraft || isBusy) return;
    setError(null);
    setIsBusy(true);
    try {
      const payload: Record<string, string> = {};
      if (externalReference.trim()) payload.external_reference = externalReference.trim();
      if (confirmationNotes.trim()) payload.confirmation_notes = confirmationNotes.trim();
      const res = await apiClient.post<{ payment: unknown; sale: POSSale }>(
        `/api/v1/shops/${shop.id}/pos/sales/${saleId}/payments/${paymentId}/confirm/`,
        payload,
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      syncDraftFromResponse(res.data.sale);
      setExternalReference('');
      setConfirmationNotes('');
      setNotice(`External payment confirmed on ${res.data.sale.sale_number}.`);
      await loadSales();
    } catch (err) {
      setError(extractErr(err, 'Unable to confirm pending payment.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleFailPendingPayment = async (saleId: string, paymentId: string) => {
    if (!activeDraft || isBusy) return;
    setError(null);
    setIsBusy(true);
    try {
      const res = await apiClient.post<{ payment: unknown; sale: POSSale }>(
        `/api/v1/shops/${shop.id}/pos/sales/${saleId}/payments/${paymentId}/fail/`,
        { failure_reason: 'Declined or not received at counter' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      syncDraftFromResponse(res.data.sale);
      setNotice(`Pending payment marked FAILED on ${res.data.sale.sale_number}.`);
      await loadSales();
    } catch (err) {
      setError(extractErr(err, 'Unable to mark payment failed.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleCompleteDraftSale = async (saleId: string) => {
    if (isBusy) return;
    setError(null);
    setNotice(null);
    setIsBusy(true);
    try {
      const res = await apiClient.post<{ sale: POSSale; receipt: POSReceipt }>(
        `/api/v1/shops/${shop.id}/pos/sales/${saleId}/complete/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice(`Completed ${res.data.sale.sale_number} · Receipt ${res.data.receipt.receipt_number}`);
      setReceiptModal(res.data.receipt);
      if (activeDraft?.id === saleId) resetRegister();
      await Promise.all([loadCatalog(), loadSales()]);
    } catch (err: any) {
      const data = err?.response?.data;
      if (err?.response?.status === 409 && data?.code === 'insufficient_stock_payment_preserved' && data?.sale) {
        syncDraftFromResponse(data.sale as POSSale);
        setError(
          `Payment preserved for ${(data.sale as POSSale).sale_number}, but stock was insufficient: ${data.detail}. Restock the branch and click Retry Complete Sale.`
        );
        await loadSales();
      } else {
        setError(extractErr(err, 'Unable to complete draft sale.'));
      }
    } finally {
      setIsBusy(false);
    }
  };

  const handleCancelDraftSale = async (saleId: string) => {
    if (isBusy) return;
    setError(null);
    setIsBusy(true);
    try {
      const res = await apiClient.post<POSSale>(
        `/api/v1/shops/${shop.id}/pos/sales/${saleId}/cancel/`,
        { reason: 'Cancelled by cashier at POS' },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      if (activeDraft?.id === saleId) resetRegister();
      setNotice(`Cancelled draft ${res.data.sale_number}.`);
      await loadSales();
    } catch (err) {
      setError(extractErr(err, 'Unable to cancel draft sale.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleOpenReceipt = async (saleId: string) => {
    if (isBusy) return;
    setError(null);
    setIsBusy(true);
    try {
      const res = await apiClient.get<POSReceipt>(
        `/api/v1/shops/${shop.id}/pos/sales/${saleId}/receipt/`
      );
      setReceiptModal(res.data);
    } catch (err) {
      setError(extractErr(err, 'Unable to load receipt.'));
    } finally {
      setIsBusy(false);
    }
  };

  const reconciliationCount = useMemo(
    () => sales.filter((s) => s.reconciliation_required).length,
    [sales]
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-gray-200 rounded-xl p-4">
        <div>
          <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
            <ShoppingCart className="w-5 h-5 text-brand-600" />
            Counter POS
          </h3>
          <p className="text-xs text-gray-500">
            Branch-scoped checkout, cash &amp; confirmed external UPI/Card payments, and Sales Receipts.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedBranchId}
            onChange={(e) => {
              const id = e.target.value;
              setSelectedBranchId(id);
              const found = activeBranches.find((b) => b.id === id);
              if (found) onSelectBranch(found);
              resetRegister();
            }}
            className="px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
          >
            {activeBranches.length === 0 && <option value="">No active branch</option>}
            {activeBranches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name} ({b.code})
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setSubTab('register')}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg border ${
              subTab === 'register'
                ? 'bg-brand-600 text-white border-brand-600'
                : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
            }`}
          >
            POS Register
          </button>

          <button
            type="button"
            onClick={() => setSubTab('history')}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg border flex items-center gap-1.5 ${
              subTab === 'history'
                ? 'bg-brand-600 text-white border-brand-600'
                : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
            }`}
          >
            <History className="w-3.5 h-3.5" />
            Sales &amp; Receipts
            {reconciliationCount > 0 && (
              <span className="px-1.5 py-0.5 text-[10px] rounded-full bg-amber-500 text-white">
                {reconciliationCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSubTab('returns')}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg border flex items-center gap-1.5 ${
              subTab === 'returns'
                ? 'bg-brand-600 text-white border-brand-600'
                : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
            }`}
          >
            <RotateCcw className="w-3.5 h-3.5" />
            Returns &amp; Refunds
          </button>
        </div>
      </div>

      {shop.status !== 'ACTIVE' && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-lg text-sm">
          POS checkout requires an ACTIVE shop. Current shop status: <strong>{shop.status}</strong>.
        </div>
      )}

      {!canOperatePOS && shop.status === 'ACTIVE' && (
        <div className="bg-blue-50 border border-blue-200 text-blue-800 px-4 py-3 rounded-lg text-sm">
          Read-only mode: you can inspect sales history and receipts for permitted branches, but checkout requires Branch Staff or Manager access on an ACTIVE branch.
        </div>
      )}

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg text-sm flex items-start justify-between gap-3">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-xs underline">
            Dismiss
          </button>
        </div>
      )}

      {notice && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-700 px-4 py-3 rounded-lg text-sm flex items-start justify-between gap-3">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-xs underline">
            Dismiss
          </button>
        </div>
      )}

      {subTab === 'register' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Left: Product Lookup */}
          <div className="lg:col-span-7 r1-surface p-4 sm:p-5 space-y-3.5">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                loadCatalog();
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <div className="relative flex-1 min-w-[200px]">
                <Barcode className="w-4 h-4 text-gray-400 absolute left-3 top-2.5" />
                <input
                  type="text"
                  value={catalogSearch}
                  onChange={(e) => setCatalogSearch(e.target.value)}
                  placeholder="Scan barcode / QR or search SKU, product code, name..."
                  className="w-full pl-9 pr-3 py-1.5 text-sm border border-gray-300 rounded-lg"
                />
              </div>
              <label className="flex items-center gap-1.5 text-xs text-gray-700">
                <input
                  type="checkbox"
                  checked={inStockOnly}
                  onChange={(e) => setInStockOnly(e.target.checked)}
                />
                In stock only
              </label>
              <button
                type="submit"
                className="px-3 py-1.5 bg-gray-900 text-white text-xs rounded-lg flex items-center gap-1"
              >
                <Search className="w-3.5 h-3.5" />
                Find
              </button>
            </form>

            {canOperatePOS && currentBranch && (
              <form onSubmit={handleScanSerialLookup} className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Hash className="w-3.5 h-3.5 text-indigo-500 absolute left-3 top-2" />
                  <input
                    type="text"
                    value={serialScanInput}
                    onChange={(e) => setSerialScanInput(e.target.value)}
                    placeholder="Quick scan item serial barcode or QR (e.g., ITEM-000001) to add to cart..."
                    className="w-full pl-8 pr-3 py-1.5 text-xs font-mono border border-indigo-200 rounded-lg bg-indigo-50/30"
                  />
                </div>
                <button
                  type="submit"
                  disabled={serialLookupBusy || !serialScanInput.trim()}
                  className="px-3 py-1.5 bg-indigo-600 text-white text-xs rounded-lg hover:bg-indigo-700 disabled:opacity-50"
                >
                  {serialLookupBusy ? 'Checking...' : 'Scan Serial'}
                </button>
              </form>
            )}

            {catalogLoading ? (
              <div className="py-10 flex justify-center text-gray-500 text-sm">
                <Loader2 className="w-5 h-5 animate-spin mr-2" />
                Loading branch catalog...
              </div>
            ) : catalogItems.length === 0 ? (
              <div className="py-10 text-center text-sm text-gray-500">
                No matching active products found for this branch.
              </div>
            ) : (
                <div className="divide-y divide-stone-200 border border-stone-200 rounded-xl max-h-[540px] overflow-y-auto">
                {catalogItems.map((item) => (
                  <div
                    key={item.variant_id}
                    className="p-3.5 flex items-center justify-between gap-3 hover:bg-stone-50/80 transition-colors"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-sm text-gray-900 truncate flex items-center gap-1.5">
                        <span className="truncate">{item.product_name}</span>
                        {item.track_serial_numbers && (
                          <span className="px-1.5 py-0.5 text-[10px] rounded bg-indigo-50 text-indigo-700 border border-indigo-200 shrink-0">
                            Serial ({item.available_serials_count ?? 0})
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-gray-500 flex flex-wrap gap-2">
                        <span>SKU: {item.sku}</span>
                        {item.internal_barcode && <span>Barcode: {item.internal_barcode}</span>}
                        <span>
                          {item.size} / {item.color}
                        </span>
                      </div>
                      {item.matched_serial && (
                        <div
                          className={`text-[11px] font-mono mt-0.5 ${
                            item.matched_serial.status === 'IN_STOCK' ? 'text-indigo-700' : 'text-amber-700'
                          }`}
                        >
                          Matched Serial: {item.matched_serial.serial_number} ({item.matched_serial.status})
                        </div>
                      )}
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <div className="text-right">
                        <div className="text-sm font-semibold text-gray-900">
                          {shop.currency} {item.unit_price}
                        </div>
                        <div
                          className={`text-[11px] font-medium ${
                            item.available > 0 ? 'text-emerald-700' : 'text-red-600'
                          }`}
                        >
                          Avail: {item.available}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={!item.internal_barcode || item.barcode_type === 'NONE'}
                        onClick={() =>
                          setCodePreviewTarget({
                            kind: 'BARCODE',
                            shopId: shop.id,
                            productId: item.product_id,
                            variantId: item.variant_id,
                            title: item.product_name,
                            subtitle: `SKU: ${item.sku} · ${item.size} / ${item.color}`,
                            codeText: item.internal_barcode,
                            shopName: shop.name,
                          })
                        }
                        title={
                          item.internal_barcode
                            ? 'Preview / Print Code-128 Barcode'
                            : 'No internal barcode assigned'
                        }
                        className="p-1.5 border border-gray-200 text-gray-600 rounded-lg hover:bg-gray-100 disabled:opacity-30"
                      >
                        <Barcode className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setCodePreviewTarget({
                            kind: 'QR',
                            shopId: shop.id,
                            productId: item.product_id,
                            variantId: item.variant_id,
                            title: item.product_name,
                            subtitle: `SKU: ${item.sku} · ${item.size} / ${item.color}`,
                            codeText: item.sku,
                            shopName: shop.name,
                          })
                        }
                        title="Preview / Verify Dynamic QR Tag"
                        className="p-1.5 border border-gray-200 text-gray-600 rounded-lg hover:bg-gray-100"
                      >
                        <QrCode className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        disabled={!canOperatePOS || item.available <= 0 || isBusy}
                        onClick={() => handleAddToCart(item)}
                        className="px-2.5 py-1.5 bg-brand-600 text-white text-xs rounded-lg disabled:opacity-40 flex items-center gap-1"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        Add
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Right: Cart + Payment + Recovery */}
          <div className="lg:col-span-5 lg:sticky lg:top-20 r1-surface p-4 sm:p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h4 className="text-sm font-semibold text-gray-900">
                  {activeDraft ? `Active Draft: ${activeDraft.sale_number}` : 'Current Cart'}
                </h4>
                {activeDraft && (
                  <div className="flex items-center gap-1.5 mt-1">
                    <span
                      className={`text-[11px] px-2 py-0.5 rounded border ${
                        SALE_STATUS_BADGE[activeDraft.status] || ''
                      }`}
                    >
                      {activeDraft.status}
                    </span>
                    <span
                      className={`text-[11px] px-2 py-0.5 rounded border ${
                        PAY_STATUS_BADGE[activeDraft.payment_status] || ''
                      }`}
                    >
                      {activeDraft.payment_status}
                    </span>
                  </div>
                )}
              </div>

              {(cart.length > 0 || activeDraft) && (
                <button
                  type="button"
                  onClick={resetRegister}
                  className="text-xs text-gray-500 hover:text-gray-800 underline"
                >
                  New Cart
                </button>
              )}
            </div>

            {activeDraft?.reconciliation_required && (
              <div className="bg-amber-50 border border-amber-300 rounded-lg p-3 space-y-2 text-xs text-amber-900">
                <div className="font-semibold flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4 text-amber-600" />
                  Stock Insufficient — Payment Preserved for Recovery
                </div>
                <p>{activeDraft.reconciliation_reason}</p>
                <button
                  type="button"
                  disabled={!canOperatePOS || isBusy}
                  onClick={() => handleCompleteDraftSale(activeDraft.id)}
                  className="px-3 py-1.5 bg-amber-600 text-white rounded-lg font-medium flex items-center gap-1"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  Retry Complete Sale
                </button>
              </div>
            )}

            <div className="space-y-2 border border-gray-200 rounded-lg p-2.5 bg-gray-50">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-gray-700">
                  Customer Profile {customerId ? `(${selectedCustomerCode})` : '(Walk-In / Optional)'}
                </span>
                <div className="flex items-center gap-2">
                  {customerId && (
                    <button
                      type="button"
                      onClick={handleClearCustomer}
                      className="text-[11px] text-red-600 hover:underline"
                    >
                      Clear Link
                    </button>
                  )}
                  {canOperatePOS && (
                    <button
                      type="button"
                      onClick={() => setShowQuickCustomer((v) => !v)}
                      className="text-[11px] text-brand-700 hover:underline"
                    >
                      {showQuickCustomer ? 'Close Quick Add' : '+ Quick Add Customer'}
                    </button>
                  )}
                </div>
              </div>

              <div className="relative">
                <input
                  type="text"
                  value={customerLookupQuery}
                  onChange={(e) => handleSearchCustomers(e.target.value)}
                  placeholder="Lookup saved customer by name, phone, CUS-#..."
                  className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
                {customerSearching && (
                  <span className="absolute right-2.5 top-1.5 text-[11px] text-gray-400">
                    Searching...
                  </span>
                )}
                {customerResults.length > 0 && (
                  <div className="mt-1 border border-gray-200 rounded-lg bg-white divide-y divide-gray-100 max-h-32 overflow-y-auto shadow-sm">
                    {customerResults.map((c) => (
                      <button
                        key={c.id}
                        type="button"
                        onClick={() => handleSelectCustomer(c)}
                        className="w-full text-left px-2.5 py-1.5 text-xs hover:bg-brand-50 flex justify-between"
                      >
                        <span>
                          <strong>{c.full_name}</strong> ({c.customer_code})
                        </span>
                        <span className="text-gray-500">{c.phone || c.email}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {showQuickCustomer && (
                <div className="grid grid-cols-1 md:grid-cols-4 gap-1.5 pt-1 text-xs">
                  <input
                    type="text"
                    value={quickCustName}
                    onChange={(e) => setQuickCustName(e.target.value)}
                    placeholder="Full name *"
                    className="px-2 py-1 border border-gray-300 rounded bg-white"
                  />
                  <input
                    type="text"
                    value={quickCustPhone}
                    onChange={(e) => setQuickCustPhone(e.target.value)}
                    placeholder="Phone"
                    className="px-2 py-1 border border-gray-300 rounded bg-white"
                  />
                  <input
                    type="email"
                    value={quickCustEmail}
                    onChange={(e) => setQuickCustEmail(e.target.value)}
                    placeholder="Email"
                    className="px-2 py-1 border border-gray-300 rounded bg-white"
                  />
                  <button
                    type="button"
                    disabled={isBusy || !quickCustName.trim()}
                    onClick={handleQuickCreateCustomer}
                    className="px-2 py-1 bg-brand-600 text-white rounded font-medium disabled:opacity-50"
                  >
                    Save &amp; Link
                  </button>
                </div>
              )}

              <div className="grid grid-cols-2 gap-2">
                <input
                  type="text"
                  value={customerName}
                  onChange={(e) => setCustomerName(e.target.value)}
                  placeholder="Customer name (optional)"
                  className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
                <input
                  type="text"
                  value={customerPhone}
                  onChange={(e) => setCustomerPhone(e.target.value)}
                  placeholder="Phone (optional)"
                  className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                />
              </div>
            </div>

            {cart.length === 0 ? (
              <div className="py-8 text-center text-xs text-gray-500 border border-dashed border-gray-300 rounded-lg">
                Add items from the branch catalog to start a sale.
              </div>
            ) : (
              <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg max-h-80 overflow-y-auto">
                {cart.map((line) => (
                  <div key={line.variant_id} className="p-2.5 space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-medium text-gray-900 truncate">{line.product_name}</div>
                        <div className="text-gray-500">
                          {line.sku} · {shop.currency} {line.unit_price}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          disabled={!canOperatePOS || hasConfirmedPaymentOnDraft}
                          onClick={() => handleUpdateQty(line.variant_id, -1)}
                          className="p-1 border border-gray-300 rounded hover:bg-gray-100 disabled:opacity-40"
                        >
                          <Minus className="w-3 h-3" />
                        </button>
                        <span className="w-6 text-center font-medium">{line.quantity}</span>
                        <button
                          type="button"
                          disabled={!canOperatePOS || hasConfirmedPaymentOnDraft}
                          onClick={() => handleUpdateQty(line.variant_id, 1)}
                          className="p-1 border border-gray-300 rounded hover:bg-gray-100 disabled:opacity-40"
                        >
                          <Plus className="w-3 h-3" />
                        </button>
                        <span className="w-16 text-right font-semibold">
                          {(parseFloat(line.unit_price) * line.quantity).toFixed(2)}
                        </span>
                        <button
                          type="button"
                          disabled={!canOperatePOS || hasConfirmedPaymentOnDraft}
                          onClick={() => handleUpdateQty(line.variant_id, -line.quantity)}
                          className="p-1 text-red-500 hover:text-red-700 disabled:opacity-40"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {line.track_serial_numbers && (
                      <div className="bg-indigo-50/50 border border-indigo-100 rounded p-2 space-y-1.5">
                        <div className="flex items-center justify-between text-[11px]">
                          <span
                            className={`font-medium ${
                              line.selected_serials.length === line.quantity
                                ? 'text-emerald-700'
                                : 'text-amber-700'
                            }`}
                          >
                            Serials Required: {line.selected_serials.length} / {line.quantity}
                          </span>
                          {!hasConfirmedPaymentOnDraft && canOperatePOS && (
                            <button
                              type="button"
                              onClick={() => handleLoadVariantSerials(line.variant_id)}
                              className="text-indigo-700 hover:underline"
                            >
                              Load Branch Serials
                            </button>
                          )}
                        </div>
                        {line.selected_serials.length > 0 && (
                          <div className="flex flex-wrap gap-1">
                            {line.selected_serials.map((s) => (
                              <span
                                key={s.id}
                                className="inline-flex items-center gap-1 px-1.5 py-0.5 bg-white border border-indigo-200 rounded font-mono text-[11px] text-indigo-900"
                              >
                                {s.serial_number}
                                {!hasConfirmedPaymentOnDraft && canOperatePOS && (
                                  <button
                                    type="button"
                                    onClick={() => handleRemoveSerialFromLine(line.variant_id, s.id)}
                                    className="text-red-500 hover:text-red-700 ml-0.5"
                                    title="Remove Serial"
                                  >
                                    ×
                                  </button>
                                )}
                              </span>
                            ))}
                          </div>
                        )}
                        {!hasConfirmedPaymentOnDraft && canOperatePOS && (
                          <select
                            value=""
                            onChange={(e) => {
                              const picked = line.available_serials.find((s) => s.id === e.target.value);
                              if (picked) handleAssignSerialToLine(line.variant_id, picked);
                            }}
                            className="w-full px-2 py-1 text-[11px] font-mono border border-indigo-200 rounded bg-white"
                          >
                            <option value="">
                              {line.available_serials.length > 0
                                ? '+ Select available serial from branch...'
                                : 'Click "Load Branch Serials" or use Scan Serial above'}
                            </option>
                            {line.available_serials
                              .filter((s) => !line.selected_serials.some((sel) => sel.id === s.id))
                              .map((s) => (
                                <option key={s.id} value={s.id}>
                                  {s.serial_number}
                                </option>
                              ))}
                          </select>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {/* Totals */}
            <div className="bg-stone-50 border border-stone-200 rounded-xl p-3.5 space-y-1.5 text-xs r1-tabular">
              <div className="flex justify-between text-ink-500">
                <span>Subtotal</span>
                <span>
                  {shop.currency} {cartTotalNumber.toFixed(2)}
                </span>
              </div>
              <div className="flex justify-between text-ink-400">
                <span>Discount / Tax</span>
                <span>{shop.currency} 0.00 / 0.00</span>
              </div>
              <div className="flex justify-between text-base font-bold text-ink-900 pt-1.5 border-t border-stone-200">
                <span>Total</span>
                <span>
                  {shop.currency} {cartTotalNumber.toFixed(2)}
                </span>
              </div>
              {activeDraft && (
                <div className="flex justify-between text-xs text-emerald-700 font-medium">
                  <span>Confirmed Paid / Remaining Due</span>
                  <span>
                    {shop.currency} {activeDraft.confirmed_paid_amount} / {activeDraft.remaining_due_amount}
                  </span>
                </div>
              )}
              <div className="text-[11px] text-gray-400">
                Non-taxable Sales Receipt (automated statutory GST/VAT invoice is not enabled).
              </div>
            </div>

            {/* Draft payments list if any */}
            {activeDraft && activeDraft.payments.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-gray-700">Recorded Payments</div>
                {activeDraft.payments.map((p) => (
                  <div
                    key={p.id}
                    className="p-2 border border-gray-200 rounded-lg text-xs flex items-center justify-between gap-2"
                  >
                    <div>
                      <span className="font-medium">{p.payment_method}</span> · {shop.currency}{' '}
                      {p.amount} ({p.status})
                      {p.external_reference && (
                        <span className="text-gray-500"> · Ref: {p.external_reference}</span>
                      )}
                      {p.confirmation_notes && (
                        <span className="text-gray-500"> · {p.confirmation_notes}</span>
                      )}
                    </div>
                    {p.status === 'PENDING' && canOperatePOS && (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => handleConfirmPendingPayment(activeDraft.id, p.id)}
                          className="px-2 py-0.5 bg-emerald-600 text-white rounded text-[11px]"
                        >
                          Confirm Received
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => handleFailPendingPayment(activeDraft.id, p.id)}
                          className="px-2 py-0.5 bg-red-600 text-white rounded text-[11px]"
                        >
                          Fail
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {/* Payment Controls */}
            {cart.length > 0 && canOperatePOS && (
              <div className="space-y-3 border-t border-gray-200 pt-3">
                {remainingDueNumber > 0 && (
                  <>
                    <div className="grid grid-cols-3 gap-1.5">
                      {(['CASH', 'EXTERNAL_UPI', 'EXTERNAL_CARD'] as POSPaymentMethod[]).map((m) => (
                        <button
                          key={m}
                          type="button"
                          onClick={() => setPaymentMethod(m)}
                          className={`px-2 py-1.5 text-[11px] font-medium rounded-lg border flex items-center justify-center gap-1 ${
                            paymentMethod === m
                              ? 'bg-gray-900 text-white border-gray-900'
                              : 'bg-white text-gray-700 border-gray-300'
                          }`}
                        >
                          {m === 'CASH' ? (
                            <Wallet className="w-3.5 h-3.5" />
                          ) : (
                            <CreditCard className="w-3.5 h-3.5" />
                          )}
                          {m === 'CASH' ? 'Cash' : m === 'EXTERNAL_UPI' ? 'External UPI' : 'External Card'}
                        </button>
                      ))}
                    </div>

                    {paymentMethod === 'CASH' ? (
                      <div className="grid grid-cols-2 gap-2 items-center">
                        <div>
                          <label className="block text-[11px] text-gray-600 mb-1">
                            Cash Tendered ({shop.currency})
                          </label>
                          <input
                            type="number"
                            step="0.01"
                            min={remainingDueNumber.toFixed(2)}
                            value={tenderedAmount}
                            onChange={(e) => setTenderedAmount(e.target.value)}
                            placeholder={remainingDueNumber.toFixed(2)}
                            className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
                          />
                        </div>
                        <div className="bg-emerald-50 border border-emerald-200 rounded-lg p-2 text-xs">
                          <div className="text-emerald-700">Change Due</div>
                          <div className="font-bold text-emerald-900">
                            {shop.currency} {cashChangeNumber.toFixed(2)}
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="space-y-2">
                        <input
                          type="text"
                          value={externalReference}
                          onChange={(e) => setExternalReference(e.target.value)}
                          placeholder="External UPI/Card reference (optional)"
                          className="w-full px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
                        />
                        <label className="flex items-start gap-2 text-xs text-gray-700 bg-gray-50 p-2 rounded-lg border border-gray-200">
                          <input
                            type="checkbox"
                            checked={externalConfirmed}
                            onChange={(e) => setExternalConfirmed(e.target.checked)}
                            className="mt-0.5"
                          />
                          <span>
                            I confirm the full {paymentMethod === 'EXTERNAL_UPI' ? 'UPI' : 'Card'} payment of{' '}
                            <strong>
                              {shop.currency} {remainingDueNumber.toFixed(2)}
                            </strong>{' '}
                            has been received.
                          </span>
                        </label>
                      </div>
                    )}
                  </>
                )}

                <div className="flex flex-wrap gap-2">
                  {!activeDraft && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleFastCheckout}
                      className="flex-1 px-3 py-2 bg-brand-600 text-white text-xs font-semibold rounded-lg hover:bg-brand-700 disabled:opacity-50 flex items-center justify-center gap-1.5"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      Complete Checkout
                    </button>
                  )}

                  {remainingDueNumber > 0 && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleRecordPaymentOnDraft}
                      className="px-3 py-2 bg-gray-900 text-white text-xs font-medium rounded-lg hover:bg-gray-800 disabled:opacity-50"
                    >
                      {activeDraft ? 'Record Payment' : 'Save Draft & Record Payment'}
                    </button>
                  )}

                  {activeDraft && activeDraft.payment_status === 'PAID' && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleCompleteDraftSale(activeDraft.id)}
                      className="flex-1 px-3 py-2 bg-emerald-600 text-white text-xs font-semibold rounded-lg hover:bg-emerald-700 disabled:opacity-50 flex items-center justify-center gap-1.5"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      Complete Sale &amp; Deduct Stock
                    </button>
                  )}

                  {(!activeDraft || (activeDraft.status === 'DRAFT' && !hasConfirmedPaymentOnDraft)) && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleSaveOrUpdateDraft}
                      className="px-3 py-2 border border-gray-300 text-gray-700 text-xs rounded-lg hover:bg-gray-50 disabled:opacity-50"
                    >
                      {activeDraft ? 'Update Draft' : 'Save Draft'}
                    </button>
                  )}

                  {activeDraft && activeDraft.status === 'DRAFT' && parseFloat(activeDraft.confirmed_paid_amount) === 0 && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleCancelDraftSale(activeDraft.id)}
                      className="px-3 py-2 border border-red-300 text-red-700 text-xs rounded-lg hover:bg-red-50 disabled:opacity-50"
                    >
                      Cancel Draft
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'history' && (
        <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={historySearch}
              onChange={(e) => setHistorySearch(e.target.value)}
              placeholder="Search POS-#, RCP-#, customer..."
              className="px-3 py-1.5 text-xs border border-gray-300 rounded-lg min-w-[200px]"
            />
            <select
              value={historyStatusFilter}
              onChange={(e) => setHistoryStatusFilter(e.target.value)}
              className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Statuses</option>
              <option value="DRAFT">DRAFT</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
            <label className="flex items-center gap-1.5 text-xs text-gray-700">
              <input
                type="checkbox"
                checked={onlyRecovery}
                onChange={(e) => setOnlyRecovery(e.target.checked)}
              />
              Needs Stock Recovery
            </label>
            <button
              type="button"
              onClick={loadSales}
              className="px-3 py-1.5 bg-gray-900 text-white text-xs rounded-lg flex items-center gap-1"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Refresh
            </button>
          </div>

          {historyLoading ? (
            <div className="py-10 flex justify-center text-sm text-gray-500">
              <Loader2 className="w-5 h-5 animate-spin mr-2" />
              Loading sales history...
            </div>
          ) : sales.length === 0 ? (
            <div className="py-10 text-center text-sm text-gray-500">No POS sales found.</div>
          ) : (
            <div className="overflow-x-auto border border-gray-200 rounded-lg">
              <table className="min-w-full divide-y divide-gray-200 text-xs">
                <thead className="bg-gray-50">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium text-gray-600">Sale / Receipt</th>
                    <th className="px-3 py-2 text-left font-medium text-gray-600">Branch</th>
                    <th className="px-3 py-2 text-left font-medium text-gray-600">Status</th>
                    <th className="px-3 py-2 text-left font-medium text-gray-600">Payment</th>
                    <th className="px-3 py-2 text-right font-medium text-gray-600">Total</th>
                    <th className="px-3 py-2 text-right font-medium text-gray-600">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200 bg-white">
                  {sales.map((s) => (
                    <tr key={s.id}>
                      <td className="px-3 py-2">
                        <div className="font-semibold text-gray-900">{s.sale_number}</div>
                        <div className="text-gray-500">
                          {s.receipt_number || 'No receipt'} {s.customer_name ? `· ${s.customer_name}` : ''}
                        </div>
                        {s.items.some((it) => (it.serial_numbers || []).length > 0) && (
                          <div className="text-[11px] font-mono text-indigo-700 mt-0.5">
                            Serials: {s.items.flatMap((it) => it.serial_numbers || []).join(', ')}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2">{s.branch_code}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded border text-[11px] ${
                            SALE_STATUS_BADGE[s.status] || ''
                          }`}
                        >
                          {s.status}
                        </span>
                        {s.reconciliation_required && (
                          <div className="text-amber-700 font-medium mt-0.5">Needs Recovery</div>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded border text-[11px] ${
                            PAY_STATUS_BADGE[s.payment_status] || ''
                          }`}
                        >
                          {s.payment_status}
                        </span>
                        <div className="text-gray-500 mt-0.5">
                          Paid: {s.confirmed_paid_amount}
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right font-semibold">
                        {s.currency} {s.total_amount}
                      </td>
                      <td className="px-3 py-2 text-right space-x-1.5">
                        {s.status === 'DRAFT' && canOperatePOS && (
                          <button
                            type="button"
                            onClick={() => {
                              const br = activeBranches.find((b) => b.id === s.branch_id);
                              if (br) onSelectBranch(br);
                              setSelectedBranchId(s.branch_id);
                              syncDraftFromResponse(s);
                              setSubTab('register');
                            }}
                            className="px-2 py-1 border border-gray-300 rounded hover:bg-gray-50"
                          >
                            Resume
                          </button>
                        )}
                        {s.reconciliation_required && canOperatePOS && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleCompleteDraftSale(s.id)}
                            className="px-2 py-1 bg-amber-600 text-white rounded"
                          >
                            Retry Complete
                          </button>
                        )}
                        {s.status === 'COMPLETED' && (
                          <>
                            {canOperatePOS && (
                              <button
                                type="button"
                                onClick={() => {
                                  const br = activeBranches.find((b) => b.id === s.branch_id);
                                  if (br) onSelectBranch(br);
                                  setSelectedBranchId(s.branch_id);
                                  setReturnSaleIdPrefill(s.id);
                                  setSubTab('returns');
                                }}
                                className="px-2 py-1 border border-indigo-300 text-indigo-700 rounded hover:bg-indigo-50 inline-flex items-center gap-1"
                              >
                                <RotateCcw className="w-3 h-3" />
                                Start Return
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handleOpenReceipt(s.id)}
                              className="px-2 py-1 bg-brand-600 text-white rounded inline-flex items-center gap-1"
                            >
                              <Receipt className="w-3 h-3" />
                              Receipt
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <PaginationBar
            page={salesPage}
            count={salesCount}
            onPageChange={setSalesPage}
            disabled={historyLoading}
            label="sales"
          />
        </div>
      )}

      {subTab === 'returns' && (
        <POSReturnsPanel
          key={shop.id}
          shop={shop}
          currentBranch={currentBranch}
          completedSales={sales}
          canOperatePOS={canOperatePOS}
          isCurrentBranchManager={isCurrentBranchManager}
          initialSaleIdForReturn={returnSaleIdPrefill}
          onClearInitialSaleId={() => setReturnSaleIdPrefill(null)}
          onRefreshParentSales={loadSales}
          onError={setError}
          onNotice={setNotice}
          makeIdempotencyKey={makeIdempotencyKey}
          extractErr={extractErr}
        />
      )}

      {/* Printable Sales Receipt Modal */}
      {receiptModal && (
        <div
          className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
          role="dialog"
          aria-modal="true"
          aria-label={receiptModal.document_title}
        >
          <div className="bg-white rounded-xl max-w-md w-full p-5 space-y-4 shadow-xl max-h-[90vh] overflow-y-auto">
            <div className="flex items-start justify-between border-b border-gray-200 pb-3">
              <div>
                <h4 className="text-base font-bold text-gray-900">{receiptModal.document_title}</h4>
                <div className="text-xs text-gray-600">
                  {receiptModal.shop.name} · {receiptModal.branch.name} ({receiptModal.branch.code})
                </div>
              </div>
              <button
                type="button"
                onClick={() => setReceiptModal(null)}
                className="text-gray-400 hover:text-gray-700"
              >
                <XCircle className="w-5 h-5" />
              </button>
            </div>

            <div className="text-xs space-y-1 text-gray-700">
              <div className="flex justify-between">
                <span>Receipt #</span>
                <span className="font-semibold">{receiptModal.receipt_number}</span>
              </div>
              <div className="flex justify-between">
                <span>Sale #</span>
                <span>{receiptModal.sale_number}</span>
              </div>
              <div className="flex justify-between">
                <span>Issued</span>
                <span>
                  {receiptModal.issued_at
                    ? new Date(receiptModal.issued_at).toLocaleString()
                    : '-'}
                </span>
              </div>
              {receiptModal.customer_name && (
                <div className="flex justify-between">
                  <span>Customer</span>
                  <span>
                    {receiptModal.customer_name}
                    {receiptModal.customer_code ? ` (${receiptModal.customer_code})` : ''}
                  </span>
                </div>
              )}
            </div>

            <div className="border-t border-b border-gray-200 py-2 divide-y divide-gray-100 text-xs">
              {receiptModal.items.map((item) => (
                <div key={item.id} className="py-1.5 flex justify-between gap-2">
                  <div>
                    <div className="font-medium text-gray-900">{item.product_name_snapshot}</div>
                    <div className="text-gray-500">
                      {item.sku_snapshot} · {item.quantity} x {item.unit_price}
                    </div>
                    {item.serial_numbers && item.serial_numbers.length > 0 && (
                      <div className="text-[11px] font-mono text-indigo-700 mt-0.5">
                        Serials: {item.serial_numbers.join(', ')}
                      </div>
                    )}
                  </div>
                  <div className="font-semibold">
                    {receiptModal.currency} {item.line_total}
                  </div>
                </div>
              ))}
            </div>

            <div className="space-y-1 text-xs">
              <div className="flex justify-between">
                <span>Subtotal</span>
                <span>
                  {receiptModal.currency} {receiptModal.subtotal_amount}
                </span>
              </div>
              <div className="flex justify-between text-gray-500">
                <span>Discount / Tax</span>
                <span>
                  {receiptModal.discount_amount} / {receiptModal.tax_amount}
                </span>
              </div>
              <div className="flex justify-between font-bold text-sm pt-1 border-t border-gray-200">
                <span>Total Paid</span>
                <span>
                  {receiptModal.currency} {receiptModal.total_amount}
                </span>
              </div>
              {receiptModal.payments.map((p) => (
                <div key={p.id} className="flex justify-between text-gray-600">
                  <span>
                    {p.payment_method}
                    {p.external_reference ? ` (${p.external_reference})` : ''}
                  </span>
                  <span>
                    {receiptModal.currency} {p.tendered_amount}
                    {parseFloat(p.change_given) > 0 ? ` (Chg: ${p.change_given})` : ''}
                  </span>
                </div>
              ))}
            </div>

            <p className="text-[11px] text-gray-500 bg-gray-50 p-2 rounded">
              {receiptModal.tax_disclaimer}
            </p>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => window.print()}
                className="px-3 py-1.5 bg-gray-900 text-white text-xs rounded-lg flex items-center gap-1"
              >
                <Printer className="w-3.5 h-3.5" />
                Print Receipt
              </button>
              <button
                type="button"
                onClick={() => setReceiptModal(null)}
                className="px-3 py-1.5 border border-gray-300 text-xs rounded-lg"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      <CodePreviewModal
        target={codePreviewTarget}
        onClose={() => setCodePreviewTarget(null)}
      />
    </div>
  );
};
