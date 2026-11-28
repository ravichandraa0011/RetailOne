import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  CreditCard,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { PaginationBar } from '../../components/PaginationBar';
import { Shop } from '../shops/types';
import {
  LedgerEntry,
  MarketplaceRefund,
  PaginatedResponse,
  PaymentProviderType,
  SellerKYCStatus,
  SellerMerchantProfile,
  SellerSettlement,
  ShopPaymentAllocation,
} from './types';

interface SellerPaymentsWorkspaceProps {
  shop: Shop;
  canManageShop: boolean;
}

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `pay-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

export const SellerPaymentsWorkspace: React.FC<SellerPaymentsWorkspaceProps> = ({
  shop,
  canManageShop,
}) => {
  const [profile, setProfile] = useState<SellerMerchantProfile | null>(null);
  const [allocations, setAllocations] = useState<ShopPaymentAllocation[]>([]);
  const [allocsPage, setAllocsPage] = useState(1);
  const [allocsCount, setAllocsCount] = useState(0);
  const [refunds, setRefunds] = useState<MarketplaceRefund[]>([]);
  const [refundsPage, setRefundsPage] = useState(1);
  const [refundsCount, setRefundsCount] = useState(0);
  const [settlements, setSettlements] = useState<SellerSettlement[]>([]);
  const [settlementsPage, setSettlementsPage] = useState(1);
  const [settlementsCount, setSettlementsCount] = useState(0);
  const [ledgerEntries, setLedgerEntries] = useState<LedgerEntry[]>([]);
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerCount, setLedgerCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Merchant KYC profile draft state (non-sensitive metadata only — D6)
  const [provider, setProvider] = useState<PaymentProviderType>('SANDBOX_MOCK');
  const [providerAccountId, setProviderAccountId] = useState('');
  const [kycStatus, setKycStatus] = useState<SellerKYCStatus>('NOT_STARTED');
  const [bankLast4, setBankLast4] = useState('');
  const [settlementsEnabled, setSettlementsEnabled] = useState(false);
  const [utrInput, setUtrInput] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [profRes, allocRes, refRes, stlRes, ledRes] = await Promise.all([
        apiClient.get<SellerMerchantProfile>(`/api/v1/shops/${shop.id}/payments/onboarding/`),
        apiClient.get<PaginatedResponse<ShopPaymentAllocation>>(
          `/api/v1/shops/${shop.id}/payments/allocations/`,
          { params: { page: allocsPage } }
        ),
        apiClient.get<PaginatedResponse<MarketplaceRefund>>(`/api/v1/shops/${shop.id}/refunds/`, {
          params: { page: refundsPage },
        }),
        apiClient.get<PaginatedResponse<SellerSettlement>>(`/api/v1/shops/${shop.id}/settlements/`, {
          params: { page: settlementsPage },
        }),
        apiClient.get<PaginatedResponse<LedgerEntry>>(`/api/v1/shops/${shop.id}/ledger/`, {
          params: { page: ledgerPage },
        }),
      ]);
      const p = profRes.data;
      setProfile(p);
      setProvider(p.provider);
      setProviderAccountId(p.provider_account_id || '');
      setKycStatus(p.kyc_status);
      setBankLast4(p.bank_account_last4 || '');
      setSettlementsEnabled(p.settlements_enabled);

      setAllocations(allocRes.data.results || []);
      setAllocsCount(allocRes.data.count || 0);
      setRefunds(refRes.data.results || []);
      setRefundsCount(refRes.data.count || 0);
      setSettlements(stlRes.data.results || []);
      setSettlementsCount(stlRes.data.count || 0);
      setLedgerEntries(ledRes.data.results || []);
      setLedgerCount(ledRes.data.count || 0);
    } catch (err) {
      setError(extractErr(err, 'Failed to load shop payments & settlement data.'));
    } finally {
      setLoading(false);
    }
  }, [shop.id, allocsPage, refundsPage, settlementsPage, ledgerPage]);

  useEffect(() => {
    setAllocsPage(1);
    setRefundsPage(1);
    setSettlementsPage(1);
    setLedgerPage(1);
  }, [shop.id]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.patch(
        `/api/v1/shops/${shop.id}/payments/onboarding/`,
        {
          provider,
          provider_account_id: providerAccountId.trim(),
          kyc_status: kycStatus,
          bank_account_last4: bankLast4.trim(),
          settlements_enabled: settlementsEnabled,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice('Seller merchant onboarding metadata updated.');
      await loadData();
    } catch (err) {
      setError(extractErr(err, 'Failed to update merchant profile.'));
    } finally {
      setBusy(false);
    }
  };

  const handleApproveRefund = async (refundId: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/refunds/${refundId}/approve/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice('Refund approved by manager. Ready to execute with payment provider.');
      await loadData();
    } catch (err) {
      setError(extractErr(err, 'Could not approve refund.'));
    } finally {
      setBusy(false);
    }
  };

  const handleExecuteRefund = async (refundId: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/refunds/${refundId}/execute/`,
        {},
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice('Approved refund executed and ledger reversed.');
      await loadData();
    } catch (err) {
      setError(extractErr(err, 'Refund execution failed.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSettlementBatch = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/settlements/`,
        {
          utr_reference: utrInput.trim(),
          mark_settled: true,
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setUtrInput('');
      setNotice('Sandbox settlement batch reconciled and settled to seller bank.');
      await loadData();
    } catch (err) {
      setError(extractErr(err, 'Could not create settlement batch.'));
    } finally {
      setBusy(false);
    }
  };

  const unsettledAllocatedCount = allocations.filter(
    (a) => a.status === 'ALLOCATED' || a.status === 'PARTIALLY_REVERSED'
  ).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h5 className="text-sm font-bold text-gray-900 flex items-center gap-2">
            <CreditCard className="w-4 h-4 text-brand-600" />
            Payments, Refunds & Settlements — {shop.name}
          </h5>
          <p className="text-xs text-gray-500">
            Sandbox mode enabled (tax_configured=False, automated GST/TCS=₹0.00). Strict per-shop ledger isolation.
          </p>
        </div>
        <button
          type="button"
          onClick={loadData}
          disabled={loading}
          className="inline-flex items-center px-3 py-1.5 text-xs font-medium bg-gray-100 hover:bg-gray-200 rounded-lg text-gray-700"
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">{error}</div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg">{notice}</div>
      )}

      {/* Merchant Onboarding Profile (Non-Sensitive KYC Metadata Only) */}
      <div className="p-4 bg-gray-50 border border-gray-200 rounded-xl space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-brand-600" />
            <span className="text-sm font-bold text-gray-900">Linked Merchant Account Metadata</span>
          </div>
          {profile && (
            <div className="flex items-center gap-2 text-xs">
              <span className="px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 border border-blue-200">
                Sandbox Eligible: {profile.sandbox_payments_eligible ? 'Yes' : 'No'}
              </span>
              <span
                className={`px-2 py-0.5 rounded-full border ${
                  profile.live_payments_eligible
                    ? 'bg-green-50 text-green-700 border-green-200'
                    : 'bg-gray-100 text-gray-600 border-gray-300'
                }`}
              >
                Live PA Ready: {profile.live_payments_eligible ? 'Active' : 'Pending KYC'}
              </span>
            </div>
          )}
        </div>

        <form onSubmit={handleSaveProfile} className="grid grid-cols-1 md:grid-cols-5 gap-3 items-end text-xs">
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Provider</label>
            <select
              disabled={!canManageShop || busy}
              value={provider}
              onChange={(e) => setProvider(e.target.value as PaymentProviderType)}
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
            >
              <option value="SANDBOX_MOCK">SANDBOX_MOCK</option>
              <option value="RAZORPAY_ROUTE">RAZORPAY_ROUTE (Deferred Live)</option>
            </select>
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Linked Account ID</label>
            <input
              type="text"
              disabled={!canManageShop || busy}
              value={providerAccountId}
              onChange={(e) => setProviderAccountId(e.target.value)}
              placeholder="e.g. acc_Nxxxxx"
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
            />
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">KYC Status</label>
            <select
              disabled={!canManageShop || busy}
              value={kycStatus}
              onChange={(e) => setKycStatus(e.target.value as SellerKYCStatus)}
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
            >
              <option value="NOT_STARTED">NOT_STARTED</option>
              <option value="PENDING_KYC">PENDING_KYC</option>
              <option value="ACTIVE">ACTIVE</option>
              <option value="NEEDS_CLARIFICATION">NEEDS_CLARIFICATION</option>
              <option value="SUSPENDED">SUSPENDED</option>
            </select>
          </div>
          <div>
            <label className="block font-semibold text-gray-700 mb-1">Bank Last 4 Digits</label>
            <input
              type="text"
              maxLength={4}
              disabled={!canManageShop || busy}
              value={bankLast4}
              onChange={(e) => setBankLast4(e.target.value.replace(/\D/g, '').slice(0, 4))}
              placeholder="1234"
              className="w-full px-2.5 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <label className="inline-flex items-center space-x-1.5 text-gray-700">
              <input
                type="checkbox"
                disabled={!canManageShop || busy}
                checked={settlementsEnabled}
                onChange={(e) => setSettlementsEnabled(e.target.checked)}
              />
              <span>Settle Enabled</span>
            </label>
            {canManageShop && (
              <button
                type="submit"
                disabled={busy}
                className="px-3 py-2 bg-gray-900 hover:bg-gray-800 text-white rounded-lg font-medium disabled:opacity-50"
              >
                Save
              </button>
            )}
          </div>
        </form>
      </div>

      {/* Refund Approval & Execution Queue (D5) */}
      <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h6 className="text-sm font-bold text-gray-900 flex items-center gap-2">
            <RotateCcw className="w-4 h-4 text-brand-600" />
            Online Refunds Queue ({refunds.length})
          </h6>
          <span className="text-xs text-gray-500">
            Manager approval required before provider execution (D5)
          </span>
        </div>

        {refunds.length === 0 ? (
          <div className="text-xs text-gray-500 py-3">No online refund requests for this shop yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-xs divide-y divide-gray-200">
              <thead className="bg-gray-50 text-gray-600">
                <tr>
                  <th className="px-3 py-2 text-left">Refund #</th>
                  <th className="px-3 py-2 text-left">Order</th>
                  <th className="px-3 py-2 text-left">Amount</th>
                  <th className="px-3 py-2 text-left">Status</th>
                  <th className="px-3 py-2 text-left">Reason</th>
                  <th className="px-3 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {refunds.map((rf) => (
                  <tr key={rf.id}>
                    <td className="px-3 py-2 font-mono font-semibold">{rf.refund_number}</td>
                    <td className="px-3 py-2 font-mono">{rf.shop_order_number}</td>
                    <td className="px-3 py-2 font-semibold">₹{rf.amount}</td>
                    <td className="px-3 py-2">
                      <span className="px-2 py-0.5 rounded-full bg-gray-100 text-gray-800 font-semibold">
                        {rf.status}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-gray-600 max-w-xs truncate">{rf.reason}</td>
                    <td className="px-3 py-2 text-right space-x-2">
                      {canManageShop && rf.status === 'REQUESTED' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleApproveRefund(rf.id)}
                          className="px-2.5 py-1 bg-amber-600 hover:bg-amber-700 text-white rounded font-medium disabled:opacity-50"
                        >
                          Approve
                        </button>
                      )}
                      {canManageShop && rf.status === 'APPROVED' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleExecuteRefund(rf.id)}
                          className="px-2.5 py-1 bg-brand-600 hover:bg-brand-700 text-white rounded font-medium disabled:opacity-50"
                        >
                          Execute Refund
                        </button>
                      )}
                      {rf.status === 'PROCESSED' && (
                        <span className="inline-flex items-center text-green-700 font-medium">
                          <CheckCircle2 className="w-3.5 h-3.5 mr-1" /> Completed
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <PaginationBar
          page={refundsPage}
          count={refundsCount}
          onPageChange={setRefundsPage}
          disabled={loading}
          label="refunds"
        />
      </div>

      {/* Payment Allocations & Sandbox Settlements */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h6 className="text-sm font-bold text-gray-900">Shop Payment Allocations ({allocations.length})</h6>
          </div>
          {allocations.length === 0 ? (
            <div className="text-xs text-gray-500 py-3">No online payment allocations captured yet.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-2 py-1.5 text-left">Order</th>
                    <th className="px-2 py-1.5 text-right">Gross</th>
                    <th className="px-2 py-1.5 text-right">Fee</th>
                    <th className="px-2 py-1.5 text-right">Refunded</th>
                    <th className="px-2 py-1.5 text-left">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {allocations.map((al) => (
                    <tr key={al.id}>
                      <td className="px-2 py-1.5 font-mono">{al.shop_order_number}</td>
                      <td className="px-2 py-1.5 text-right">₹{al.gross_amount}</td>
                      <td className="px-2 py-1.5 text-right">₹{al.platform_fee_amount}</td>
                      <td className="px-2 py-1.5 text-right">₹{al.refunded_amount}</td>
                      <td className="px-2 py-1.5 font-semibold">{al.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <PaginationBar
            page={allocsPage}
            count={allocsCount}
            onPageChange={setAllocsPage}
            disabled={loading}
            label="allocations"
          />
        </div>

        <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h6 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
              <Wallet className="w-4 h-4 text-brand-600" />
              Settlements ({settlements.length})
            </h6>
            {canManageShop && (
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={utrInput}
                  onChange={(e) => setUtrInput(e.target.value)}
                  placeholder="Optional UTR ref"
                  className="px-2 py-1 text-xs border border-gray-300 rounded w-32"
                />
                <button
                  type="button"
                  disabled={busy || unsettledAllocatedCount === 0}
                  onClick={handleCreateSettlementBatch}
                  className="px-2.5 py-1 text-xs font-medium bg-brand-600 hover:bg-brand-700 text-white rounded disabled:opacity-50"
                >
                  Settle ({unsettledAllocatedCount})
                </button>
              </div>
            )}
          </div>

          {settlements.length === 0 ? (
            <div className="text-xs text-gray-500 py-3">No settlements created for this shop yet.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-2 py-1.5 text-left">Batch #</th>
                    <th className="px-2 py-1.5 text-left">UTR</th>
                    <th className="px-2 py-1.5 text-right">Net Payout</th>
                    <th className="px-2 py-1.5 text-left">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {settlements.map((stl) => (
                    <tr key={stl.id}>
                      <td className="px-2 py-1.5 font-mono font-semibold">{stl.settlement_number}</td>
                      <td className="px-2 py-1.5 font-mono text-gray-600">{stl.utr_reference}</td>
                      <td className="px-2 py-1.5 text-right font-bold">₹{stl.net_payout_amount}</td>
                      <td className="px-2 py-1.5 text-green-700 font-semibold">{stl.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <PaginationBar
            page={settlementsPage}
            count={settlementsCount}
            onPageChange={setSettlementsPage}
            disabled={loading}
            label="settlements"
          />
        </div>
      </div>

      {/* Shop-Isolated Double-Entry Ledger */}
      <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-2">
        <h6 className="text-sm font-bold text-gray-900">Shop Ledger Entries ({ledgerEntries.length})</h6>
        {ledgerEntries.length === 0 ? (
          <div className="text-xs text-gray-500 py-2">No ledger entries recorded for this shop yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-xs divide-y divide-gray-200">
              <thead className="bg-gray-50 text-gray-600">
                <tr>
                  <th className="px-2 py-1.5 text-left">Account</th>
                  <th className="px-2 py-1.5 text-left">Direction</th>
                  <th className="px-2 py-1.5 text-right">Amount</th>
                  <th className="px-2 py-1.5 text-left">Reference</th>
                  <th className="px-2 py-1.5 text-left">Description</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {ledgerEntries.map((ent) => (
                  <tr key={ent.id}>
                    <td className="px-2 py-1.5 font-mono">{ent.account_code}</td>
                    <td className="px-2 py-1.5 font-semibold">{ent.direction}</td>
                    <td className="px-2 py-1.5 text-right font-mono">₹{ent.amount}</td>
                    <td className="px-2 py-1.5 text-gray-600">{ent.reference_type}</td>
                    <td className="px-2 py-1.5 text-gray-500 truncate max-w-xs">{ent.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <PaginationBar
          page={ledgerPage}
          count={ledgerCount}
          onPageChange={setLedgerPage}
          disabled={loading}
          label="entries"
        />
      </div>

      {loading && (
        <div className="flex items-center text-xs text-gray-500">
          <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" /> Syncing payments ledger...
        </div>
      )}
    </div>
  );
};
