import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Edit3,
  History,
  Loader2,
  Plus,
  PowerOff,
  RefreshCw,
  Search,
  UserCheck,
  Users,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Branch, Shop } from '../shops/types';
import {
  CustomerDetail,
  CustomerPOSHistory,
  CustomerSummary,
  PaginatedResponse,
} from './types';

interface CustomersWorkspaceProps {
  shop: Shop;
  branches: Branch[];
  activeBranch: Branch | null;
  canOperateCustomers: boolean;
  isCustomerManager: boolean;
}

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `cust-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

export const CustomersWorkspace: React.FC<CustomersWorkspaceProps> = ({
  shop,
  branches,
  activeBranch,
  canOperateCustomers,
  isCustomerManager,
}) => {
  const [customers, setCustomers] = useState<CustomerSummary[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrev, setHasPrev] = useState(false);
  const [loading, setLoading] = useState(false);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [branchFilter, setBranchFilter] = useState('');

  const [selectedCustomer, setSelectedCustomer] = useState<CustomerDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [history, setHistory] = useState<CustomerPOSHistory | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [fullName, setFullName] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [homeBranchId, setHomeBranchId] = useState('');
  const [marketingOptIn, setMarketingOptIn] = useState(false);
  const [notes, setNotes] = useState('');

  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadCustomers = useCallback(
    async (pageNum = page) => {
      setLoading(true);
      try {
        const params: Record<string, string | number> = { page: pageNum };
        if (search.trim()) params.search = search.trim();
        if (statusFilter) params.status = statusFilter;
        if (branchFilter) params.home_branch_id = branchFilter;
        const res = await apiClient.get<PaginatedResponse<CustomerSummary>>(
          `/api/v1/shops/${shop.id}/customers/`,
          { params }
        );
        setCustomers(res.data.results || []);
        setTotalCount(res.data.count || 0);
        setHasNext(Boolean(res.data.next));
        setHasPrev(Boolean(res.data.previous));
      } catch (err) {
        setError(extractErr(err, 'Failed to load shop customers.'));
      } finally {
        setLoading(false);
      }
    },
    [shop.id, page, search, statusFilter, branchFilter]
  );

  useEffect(() => {
    setSelectedCustomer(null);
    setHistory(null);
    setShowForm(false);
    setEditingId(null);
    setError(null);
    setNotice(null);
    setPage(1);
  }, [shop.id]);

  useEffect(() => {
    loadCustomers(page);
  }, [loadCustomers, page]);

  const loadCustomerDetailAndHistory = useCallback(
    async (customerId: string) => {
      setDetailLoading(true);
      setHistoryLoading(true);
      setError(null);
      try {
        const [detailRes, histRes] = await Promise.all([
          apiClient.get<CustomerDetail>(`/api/v1/shops/${shop.id}/customers/${customerId}/`),
          apiClient.get<CustomerPOSHistory>(`/api/v1/shops/${shop.id}/customers/${customerId}/history/`),
        ]);
        setSelectedCustomer(detailRes.data);
        setHistory(histRes.data);
      } catch (err) {
        setError(extractErr(err, 'Unable to load customer profile and POS history.'));
      } finally {
        setDetailLoading(false);
        setHistoryLoading(false);
      }
    },
    [shop.id]
  );

  const openCreateForm = () => {
    setEditingId(null);
    setFullName('');
    setPhone('');
    setEmail('');
    setHomeBranchId(activeBranch?.id || '');
    setMarketingOptIn(false);
    setNotes('');
    setShowForm(true);
    setError(null);
  };

  const openEditForm = (cust: CustomerDetail) => {
    setEditingId(cust.id);
    setFullName(cust.full_name);
    setPhone(cust.phone);
    setEmail(cust.email);
    setHomeBranchId(cust.home_branch_id || '');
    setMarketingOptIn(cust.marketing_opt_in);
    setNotes(cust.notes);
    setShowForm(true);
    setError(null);
  };

  const handleSaveCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isBusy) return;
    setIsBusy(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        full_name: fullName,
        phone,
        email,
        home_branch_id: homeBranchId || null,
        marketing_opt_in: marketingOptIn,
        notes,
      };
      let saved: CustomerDetail;
      if (editingId) {
        const res = await apiClient.patch<CustomerDetail>(
          `/api/v1/shops/${shop.id}/customers/${editingId}/`,
          payload,
          { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
        );
        saved = res.data;
        setNotice(`Updated customer ${saved.customer_code} (${saved.full_name}).`);
      } else {
        const res = await apiClient.post<CustomerDetail>(
          `/api/v1/shops/${shop.id}/customers/`,
          payload,
          { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
        );
        saved = res.data;
        setNotice(`Created customer ${saved.customer_code} (${saved.full_name}).`);
      }
      setShowForm(false);
      setSelectedCustomer(saved);
      await Promise.all([loadCustomers(1), loadCustomerDetailAndHistory(saved.id)]);
      setPage(1);
    } catch (err) {
      setError(extractErr(err, 'Failed to save customer profile.'));
    } finally {
      setIsBusy(false);
    }
  };

  const handleLifecycle = async (action: 'deactivate' | 'reactivate') => {
    if (!selectedCustomer || isBusy) return;
    setIsBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<CustomerDetail>(
        `/api/v1/shops/${shop.id}/customers/${selectedCustomer.id}/${action}/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setSelectedCustomer(res.data);
      setNotice(`Customer ${res.data.customer_code} is now ${res.data.status}.`);
      await Promise.all([loadCustomers(page), loadCustomerDetailAndHistory(res.data.id)]);
    } catch (err) {
      setError(extractErr(err, `Failed to ${action} customer.`));
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-base font-bold text-gray-900 flex items-center gap-2">
            <Users className="w-4 h-4 text-brand-600" />
            Customers &amp; CRM Directory — {shop.name}
          </h3>
          <p className="text-xs text-gray-500">
            Shop-scoped customer directory and branch-authorized POS purchase/return history. Walk-in POS sales never require a profile.
          </p>
        </div>
        {canOperateCustomers && shop.status === 'ACTIVE' && (
          <button
            type="button"
            onClick={openCreateForm}
            className="px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-medium rounded-lg inline-flex items-center gap-1.5"
          >
            <Plus className="w-3.5 h-3.5" />
            New Customer
          </button>
        )}
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-3 py-2.5 rounded-lg text-xs flex justify-between items-center">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="underline">
            Dismiss
          </button>
        </div>
      )}

      {notice && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-700 px-3 py-2.5 rounded-lg text-xs flex justify-between items-center">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="underline">
            Dismiss
          </button>
        </div>
      )}

      {showForm && (
        <form
          onSubmit={handleSaveCustomer}
          className="bg-gray-50 border border-gray-200 rounded-xl p-4 space-y-3"
        >
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold uppercase tracking-wide text-gray-700">
              {editingId ? 'Edit Customer Profile' : 'Create Customer Profile'}
            </h4>
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="text-xs text-gray-500 hover:text-gray-800"
            >
              Cancel
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            <div>
              <label className="block font-medium text-gray-700 mb-1">Full Name *</label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Anita Sharma"
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block font-medium text-gray-700 mb-1">Phone (optional)</label>
              <input
                type="text"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+91 98100 11223"
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block font-medium text-gray-700 mb-1">Email (optional)</label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="anita@example.com"
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs items-end">
            <div>
              <label className="block font-medium text-gray-700 mb-1">Home Branch (optional)</label>
              <select
                value={homeBranchId}
                onChange={(e) => setHomeBranchId(e.target.value)}
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              >
                <option value="">All / None</option>
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.code})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block font-medium text-gray-700 mb-1">Notes</label>
              <input
                type="text"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Sizing preferences, fit notes..."
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <label className="flex items-center gap-2 text-gray-700 py-1.5">
              <input
                type="checkbox"
                checked={marketingOptIn}
                onChange={(e) => setMarketingOptIn(e.target.checked)}
              />
              Marketing consent recorded
            </label>
          </div>

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="px-3 py-1.5 border border-gray-300 text-xs rounded-lg bg-white"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isBusy}
              className="px-3 py-1.5 bg-brand-600 text-white text-xs font-medium rounded-lg disabled:opacity-50"
            >
              {isBusy ? 'Saving...' : editingId ? 'Save Changes' : 'Create Customer'}
            </button>
          </div>
        </form>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left: Paginated Directory */}
        <div className="lg:col-span-5 bg-white border border-gray-200 rounded-xl p-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            <div className="relative flex-1 min-w-[160px]">
              <Search className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-2" />
              <input
                type="text"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Search name, CUS-#, phone, email..."
                className="w-full pl-8 pr-2.5 py-1.5 text-xs border border-gray-300 rounded-lg"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="px-2 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Status</option>
              <option value="ACTIVE">ACTIVE</option>
              <option value="INACTIVE">INACTIVE</option>
            </select>
            <select
              value={branchFilter}
              onChange={(e) => {
                setBranchFilter(e.target.value);
                setPage(1);
              }}
              className="px-2 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Branches</option>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.code}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => loadCustomers(page)}
              className="p-1.5 bg-gray-900 text-white rounded-lg"
              title="Refresh"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>

          {loading ? (
            <div className="py-10 flex justify-center text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin mr-2" />
              Loading customers...
            </div>
          ) : customers.length === 0 ? (
            <div className="py-10 text-center text-xs text-gray-500 border border-dashed border-gray-200 rounded-lg">
              No customers match the current filter.
            </div>
          ) : (
            <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg max-h-[460px] overflow-y-auto">
              {customers.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => loadCustomerDetailAndHistory(c.id)}
                  className={`w-full text-left p-3 hover:bg-gray-50 space-y-1 ${
                    selectedCustomer?.id === c.id ? 'bg-brand-50/50' : 'bg-white'
                  }`}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-gray-900">
                      {c.full_name} <span className="font-mono text-gray-500">({c.customer_code})</span>
                    </span>
                    <span
                      className={`px-1.5 py-0.5 text-[10px] rounded border ${
                        c.status === 'ACTIVE'
                          ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                          : 'bg-gray-100 text-gray-600 border-gray-300'
                      }`}
                    >
                      {c.status}
                    </span>
                  </div>
                  <div className="text-[11px] text-gray-500 flex flex-wrap gap-2">
                    <span>{c.phone || 'No phone'}</span>
                    {c.email && <span>· {c.email}</span>}
                    {c.home_branch_code && <span>· {c.home_branch_code}</span>}
                  </div>
                </button>
              ))}
            </div>
          )}

          <div className="flex items-center justify-between text-xs text-gray-500 pt-1">
            <span>Total: {totalCount}</span>
            <div className="flex gap-1.5">
              <button
                type="button"
                disabled={!hasPrev || loading}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={!hasNext || loading}
                onClick={() => setPage((p) => p + 1)}
                className="px-2.5 py-1 border border-gray-300 rounded disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </div>

        {/* Right: Customer Detail & Branch-Scoped History */}
        <div className="lg:col-span-7 bg-white border border-gray-200 rounded-xl p-4 space-y-4">
          {detailLoading ? (
            <div className="py-12 flex justify-center text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin mr-2" />
              Loading customer details...
            </div>
          ) : !selectedCustomer ? (
            <div className="py-14 text-center text-xs text-gray-500">
              Select a customer to view CRM details and branch-authorized POS purchase/return history.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-gray-200 pb-3">
                <div>
                  <h4 className="text-sm font-bold text-gray-900">
                    {selectedCustomer.full_name}{' '}
                    <span className="font-mono text-gray-500">({selectedCustomer.customer_code})</span>
                  </h4>
                  <div className="text-xs text-gray-500 mt-0.5 space-x-2">
                    <span>{selectedCustomer.phone || 'No phone'}</span>
                    {selectedCustomer.email && <span>· {selectedCustomer.email}</span>}
                    {selectedCustomer.home_branch_name && (
                      <span>· Home: {selectedCustomer.home_branch_name}</span>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  {canOperateCustomers && shop.status === 'ACTIVE' && (
                    <button
                      type="button"
                      onClick={() => openEditForm(selectedCustomer)}
                      className="px-2.5 py-1 border border-gray-300 rounded-lg inline-flex items-center gap-1 hover:bg-gray-50"
                    >
                      <Edit3 className="w-3 h-3" />
                      Edit
                    </button>
                  )}
                  {isCustomerManager && shop.status === 'ACTIVE' && selectedCustomer.status === 'ACTIVE' && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleLifecycle('deactivate')}
                      className="px-2.5 py-1 border border-red-300 text-red-600 rounded-lg inline-flex items-center gap-1 hover:bg-red-50"
                    >
                      <PowerOff className="w-3 h-3" />
                      Deactivate
                    </button>
                  )}
                  {isCustomerManager && shop.status === 'ACTIVE' && selectedCustomer.status === 'INACTIVE' && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleLifecycle('reactivate')}
                      className="px-2.5 py-1 bg-emerald-600 text-white rounded-lg inline-flex items-center gap-1"
                    >
                      <CheckCircle2 className="w-3 h-3" />
                      Reactivate
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs bg-gray-50 p-3 rounded-lg border border-gray-200">
                <div>
                  <span className="text-gray-500">Marketing Opt-In:</span>{' '}
                  <strong>{selectedCustomer.marketing_opt_in ? 'Yes' : 'No'}</strong>
                </div>
                <div>
                  <span className="text-gray-500">Created By:</span>{' '}
                  <span>{selectedCustomer.created_by_email}</span>
                </div>
                {selectedCustomer.notes && (
                  <div className="md:col-span-2 text-gray-700">
                    <span className="text-gray-500">Notes:</span> {selectedCustomer.notes}
                  </div>
                )}
              </div>

              {/* Purchase & Return History */}
              <div className="space-y-2">
                <h5 className="text-xs font-semibold text-gray-800 uppercase tracking-wide flex items-center gap-1.5">
                  <History className="w-3.5 h-3.5" />
                  Permitted Branch POS History
                </h5>

                {historyLoading ? (
                  <div className="py-6 flex justify-center text-xs text-gray-500">
                    <Loader2 className="w-4 h-4 animate-spin mr-2" />
                    Loading purchase and return history...
                  </div>
                ) : history ? (
                  <div className="space-y-3">
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
                      <div className="p-2.5 border border-gray-200 rounded-lg bg-gray-50">
                        <div className="text-gray-500">Completed Sales</div>
                        <div className="font-bold text-sm text-gray-900">
                          {history.summary.completed_sales_count}
                        </div>
                      </div>
                      <div className="p-2.5 border border-gray-200 rounded-lg bg-gray-50">
                        <div className="text-gray-500">Total Spent</div>
                        <div className="font-bold text-sm text-gray-900">
                          {history.currency} {history.summary.total_spent}
                        </div>
                      </div>
                      <div className="p-2.5 border border-gray-200 rounded-lg bg-gray-50">
                        <div className="text-gray-500">Returns</div>
                        <div className="font-bold text-sm text-gray-900">
                          {history.summary.returns_count}
                        </div>
                      </div>
                      <div className="p-2.5 border border-gray-200 rounded-lg bg-gray-50">
                        <div className="text-gray-500">Settled Refunds</div>
                        <div className="font-bold text-sm text-gray-900">
                          {history.currency} {history.summary.settled_refund_total}
                        </div>
                      </div>
                    </div>

                    <div className="space-y-2 text-xs">
                      <div className="font-semibold text-gray-700 flex items-center gap-1">
                        <UserCheck className="w-3.5 h-3.5" />
                        POS Sales ({history.sales.length})
                      </div>
                      {history.sales.length === 0 ? (
                        <div className="text-gray-500">No linked POS sales in permitted branches.</div>
                      ) : (
                        <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg max-h-40 overflow-y-auto">
                          {history.sales.map((s) => (
                            <div key={s.id} className="px-3 py-2 flex justify-between items-center">
                              <div>
                                <span className="font-semibold">{s.sale_number}</span> ({s.branch_code}) ·{' '}
                                <span className="text-gray-500">{s.status}</span>
                              </div>
                              <span className="font-semibold">
                                {s.currency} {s.total_amount}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="space-y-2 text-xs">
                      <div className="font-semibold text-gray-700">
                        POS Returns ({history.returns.length})
                      </div>
                      {history.returns.length === 0 ? (
                        <div className="text-gray-500">No linked POS returns in permitted branches.</div>
                      ) : (
                        <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg max-h-40 overflow-y-auto">
                          {history.returns.map((r) => (
                            <div key={r.id} className="px-3 py-2 flex justify-between items-center">
                              <div>
                                <span className="font-semibold">{r.return_number}</span> ←{' '}
                                {r.original_sale_number} ({r.return_branch_code}) ·{' '}
                                <span className="text-gray-500">
                                  {r.status} / {r.refund_status}
                                </span>
                              </div>
                              <span className="font-semibold">
                                {r.currency} {r.settled_refund_amount}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ) : null}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
