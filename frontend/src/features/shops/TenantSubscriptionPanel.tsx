import React, { useCallback, useEffect, useState } from 'react';
import { CreditCard, Loader2, RefreshCw, ShieldAlert } from 'lucide-react';
import { apiClient } from '../../services/api';
import { TenantSubscriptionSummary } from '../platform-admin/types';

interface TenantSubscriptionPanelProps {
  organizationId: string;
}

const SUB_STATUS_BADGE: Record<string, string> = {
  ACTIVE: 'bg-green-50 text-green-700 border-green-200',
  TRIALING: 'bg-blue-50 text-blue-700 border-blue-200',
  PAST_DUE: 'bg-amber-50 text-amber-800 border-amber-200',
  SUSPENDED: 'bg-red-50 text-red-700 border-red-200',
  EXPIRED: 'bg-gray-100 text-gray-600 border-gray-300',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
};

const POLICY_LABEL: Record<string, string> = {
  SUBSCRIPTION_PLAN: 'Plan Quota Enforced',
  UNSUBSCRIBED_GRACE: 'Unsubscribed Legacy Grace',
  UNSUBSCRIBED_BLOCKED: 'Subscription Required',
};

export const TenantSubscriptionPanel: React.FC<TenantSubscriptionPanelProps> = ({ organizationId }) => {
  const [data, setData] = useState<TenantSubscriptionSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSubscription = useCallback(async () => {
    if (!organizationId) return;
    setLoading(true);
    setError(null);
    setData(null);
    try {
      const res = await apiClient.get<TenantSubscriptionSummary>(
        `/api/v1/organizations/${organizationId}/subscription/`,
        { headers: { 'X-Organization-ID': organizationId } }
      );
      if (res.data.organization_id !== organizationId) {
        setError('Tenant subscription response did not match the active organization.');
        return;
      }
      setData(res.data);
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'Unable to load subscription and quota details.';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, [organizationId]);

  useEffect(() => {
    loadSubscription();
  }, [loadSubscription]);

  const renderQuotaCard = (
    label: string,
    used: number,
    limit: number | null,
    remaining: number | null,
    canCreate: boolean
  ) => {
    const isUnlimited = limit === null;
    const isZeroRemaining = !isUnlimited && remaining === 0;
    const pct = !isUnlimited && limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;

    return (
      <div className="p-3 bg-gray-50 border border-gray-200 rounded-lg space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-gray-700">{label}</span>
          <span
            className={`px-2 py-0.5 text-[10px] font-semibold rounded-full ${
              canCreate ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'
            }`}
          >
            {canCreate ? 'Can Create' : 'Blocked'}
          </span>
        </div>
        <div className="flex items-baseline justify-between">
          <span className="text-base font-bold text-gray-900">
            {used} <span className="text-xs font-normal text-gray-500">/ {isUnlimited ? 'Unlimited' : limit}</span>
          </span>
          <span className={`text-xs font-medium ${isZeroRemaining ? 'text-red-600' : 'text-gray-600'}`}>
            {isUnlimited ? 'Unlimited' : `${remaining} remaining`}
          </span>
        </div>
        {!isUnlimited && (
          <div className="w-full h-1.5 bg-gray-200 rounded-full overflow-hidden">
            <div
              className={`h-full ${isZeroRemaining ? 'bg-red-500' : 'bg-brand-600'}`}
              style={{ width: `${pct}%` }}
            />
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="mt-5 pt-4 border-t border-gray-100 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <CreditCard className="w-4 h-4 text-brand-600" />
          <h3 className="text-sm font-bold text-gray-900">Subscription Plan & Quotas</h3>
          {data && (
            <span className="px-2 py-0.5 text-[11px] font-medium bg-gray-100 text-gray-700 rounded-full">
              {POLICY_LABEL[data.enforcement_policy] || data.enforcement_policy}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={loadSubscription}
          disabled={loading}
          className="inline-flex items-center px-2.5 py-1 text-xs font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {loading && !data ? (
        <div className="flex items-center text-xs text-gray-500 py-2">
          <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Loading subscription & usage...
        </div>
      ) : error ? (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-xs rounded-lg flex items-center">
          <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
          {error}
        </div>
      ) : !data ? (
        <div className="p-3 bg-gray-50 border border-dashed border-gray-200 rounded-lg text-xs text-gray-500">
          No subscription metadata available for this organization.
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 p-3 bg-gray-50 border border-gray-200 rounded-lg text-xs">
            <div>
              <span className="text-gray-500 mr-1.5">Current Plan:</span>
              <span className="font-bold text-gray-900">
                {data.subscription ? `${data.subscription.plan.name} (${data.subscription.plan.code})` : 'No Plan Assigned'}
              </span>
              {data.subscription && (
                <span className="text-gray-500 ml-2">
                  Start: {data.subscription.start_date}
                  {data.subscription.end_date ? ` · Ends: ${data.subscription.end_date}` : ''}
                </span>
              )}
            </div>
            {data.subscription ? (
              <span
                className={`px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${
                  SUB_STATUS_BADGE[data.subscription.status] || 'bg-gray-100 text-gray-700 border-gray-300'
                }`}
              >
                {data.subscription.status}
              </span>
            ) : (
              <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-800 border border-amber-200">
                UNSUBSCRIBED
              </span>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {renderQuotaCard(
              'Shops Quota',
              data.usage.shops,
              data.limits.max_shops,
              data.remaining.shops,
              data.can_create.shop
            )}
            {renderQuotaCard(
              'Branches Quota',
              data.usage.branches,
              data.limits.max_branches,
              data.remaining.branches,
              data.can_create.branch
            )}
            {renderQuotaCard(
              'Malls Quota',
              data.usage.malls,
              data.limits.max_malls,
              data.remaining.malls,
              data.can_create.mall
            )}
          </div>
        </div>
      )}
    </div>
  );
};
