import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Building2, CheckCircle2, Loader2, RefreshCw, ShieldAlert } from 'lucide-react';
import { apiClient } from '../../services/api';
import { MallLease } from '../mall/types';
import { PaginatedResponse } from './types';
import { Branch, Shop } from '../shops/types';

interface ShopMallLeasesPanelProps {
  shop: Shop;
  branches: Branch[];
  canManageLeases: boolean;
}

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `shop-lease-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

export const ShopMallLeasesPanel: React.FC<ShopMallLeasesPanelProps> = ({
  shop,
  branches,
  canManageLeases,
}) => {
  const [leases, setLeases] = useState<MallLease[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Lease Request form
  const [mallIdInput, setMallIdInput] = useState('');
  const [unitIdInput, setUnitIdInput] = useState('');
  const [branchIdInput, setBranchIdInput] = useState('');
  const [notesInput, setNotesInput] = useState('');

  const activeBranches = useMemo(
    () => branches.filter((b) => b.status === 'ACTIVE'),
    [branches]
  );

  useEffect(() => {
    setBranchIdInput((prev) =>
      prev && activeBranches.some((b) => b.id === prev)
        ? prev
        : activeBranches.find((b) => b.is_primary)?.id || activeBranches[0]?.id || ''
    );
  }, [activeBranches]);

  const loadLeases = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<PaginatedResponse<MallLease>>(
        `/api/v1/shops/${shop.id}/mall-leases/`
      );
      setLeases(res.data.results || []);
    } catch (err) {
      setError(extractErr(err, 'Failed to load shop mall leases.'));
    } finally {
      setLoading(false);
    }
  }, [shop.id]);

  useEffect(() => {
    loadLeases();
  }, [loadLeases]);

  const handleRequestLease = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canManageLeases || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<MallLease>(
        `/api/v1/shops/${shop.id}/mall-leases/request/`,
        {
          mall_id: mallIdInput.trim(),
          unit_id: unitIdInput.trim(),
          branch_id: branchIdInput,
          notes: notesInput.trim(),
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setMallIdInput('');
      setUnitIdInput('');
      setNotesInput('');
      setNotice(`Lease request ${res.data.lease_number} submitted for mall review.`);
      await loadLeases();
    } catch (err) {
      setError(extractErr(err, 'Failed to submit mall lease request.'));
    } finally {
      setBusy(false);
    }
  };

  const handleLeaseAction = async (leaseId: string, action: 'accept' | 'reject' | 'vacate') => {
    if (!canManageLeases || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/mall-leases/${leaseId}/${action}/`,
        action === 'accept' ? {} : { reason: `${action} by shop management` },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice(`Lease ${action} completed.`);
      await loadLeases();
    } catch (err) {
      setError(extractErr(err, `Failed to ${action} lease.`));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h5 className="text-sm font-bold text-gray-900 flex items-center gap-2">
            <Building2 className="w-4 h-4 text-brand-600" />
            Mall Physical Unit Leases — {shop.name}
          </h5>
          <p className="text-xs text-gray-500">
            One active branch can occupy units in at most one Mall at a time. Deactivating a leased branch is blocked until active leases vacate.
          </p>
        </div>
        <button
          type="button"
          onClick={loadLeases}
          disabled={loading}
          className="inline-flex items-center px-3 py-1.5 text-xs font-medium bg-gray-100 hover:bg-gray-200 rounded-lg text-gray-700"
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg flex items-center">
          <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
          {error}
        </div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg flex items-center">
          <CheckCircle2 className="w-4 h-4 mr-2 shrink-0" />
          {notice}
        </div>
      )}

      {canManageLeases && (
        <form onSubmit={handleRequestLease} className="p-4 bg-gray-50 border border-gray-200 rounded-xl grid grid-cols-1 md:grid-cols-5 gap-3 items-end text-xs">
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Active Branch</label>
            <select
              required
              value={branchIdInput}
              onChange={(e) => setBranchIdInput(e.target.value)}
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg bg-white"
            >
              <option value="">Select Branch</option>
              {activeBranches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} ({b.code})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Mall UUID</label>
            <input
              type="text"
              required
              value={mallIdInput}
              onChange={(e) => setMallIdInput(e.target.value)}
              placeholder="Target Mall UUID"
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg font-mono"
            />
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Vacant Unit UUID</label>
            <input
              type="text"
              required
              value={unitIdInput}
              onChange={(e) => setUnitIdInput(e.target.value)}
              placeholder="Vacant MallUnit UUID"
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg font-mono"
            />
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Notes</label>
            <input
              type="text"
              value={notesInput}
              onChange={(e) => setNotesInput(e.target.value)}
              placeholder="Inquiry notes"
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg"
            />
          </div>
          <button
            type="submit"
            disabled={busy || !branchIdInput}
            className="px-3 py-2 bg-brand-600 hover:bg-brand-700 text-white font-semibold rounded-lg disabled:opacity-50"
          >
            Request Unit Lease
          </button>
        </form>
      )}

      {loading ? (
        <div className="flex items-center text-xs text-gray-500 py-4">
          <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Loading mall leases...
        </div>
      ) : leases.length === 0 ? (
        <div className="p-6 text-center bg-white border border-dashed border-gray-300 rounded-xl text-xs text-gray-500">
          This shop has no mall lease requests, invitations, or active occupancies yet.
        </div>
      ) : (
        <div className="overflow-x-auto bg-white border border-gray-200 rounded-xl">
          <table className="min-w-full text-xs divide-y divide-gray-200">
            <thead className="bg-gray-50 text-gray-600">
              <tr>
                <th className="px-3 py-2 text-left">Lease #</th>
                <th className="px-3 py-2 text-left">Mall</th>
                <th className="px-3 py-2 text-left">Floor / Unit</th>
                <th className="px-3 py-2 text-left">Branch</th>
                <th className="px-3 py-2 text-left">Status</th>
                {canManageLeases && <th className="px-3 py-2 text-right">Actions</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {leases.map((ls) => (
                <tr key={ls.id}>
                  <td className="px-3 py-2 font-mono font-semibold">{ls.lease_number}</td>
                  <td className="px-3 py-2 font-medium">{ls.mall_name}</td>
                  <td className="px-3 py-2">
                    {ls.floor_code} / <span className="font-mono font-bold">{ls.unit_number}</span>
                  </td>
                  <td className="px-3 py-2">
                    {ls.branch_name} ({ls.branch_code})
                  </td>
                  <td className="px-3 py-2 font-semibold">{ls.status}</td>
                  {canManageLeases && (
                    <td className="px-3 py-2 text-right space-x-2">
                      {ls.status === 'INVITED' && (
                        <>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleLeaseAction(ls.id, 'accept')}
                            className="px-2 py-1 bg-green-600 text-white rounded font-medium disabled:opacity-50"
                          >
                            Accept
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleLeaseAction(ls.id, 'reject')}
                            className="px-2 py-1 border border-red-200 text-red-600 rounded font-medium disabled:opacity-50"
                          >
                            Reject
                          </button>
                        </>
                      )}
                      {ls.status === 'REQUESTED' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleLeaseAction(ls.id, 'reject')}
                          className="px-2 py-1 border border-red-200 text-red-600 rounded font-medium disabled:opacity-50"
                        >
                          Cancel Request
                        </button>
                      )}
                      {ls.status === 'ACTIVE' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleLeaseAction(ls.id, 'vacate')}
                          className="px-2 py-1 border border-red-300 text-red-700 rounded font-medium disabled:opacity-50"
                        >
                          Vacate
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
