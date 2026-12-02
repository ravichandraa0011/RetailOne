import React, { useCallback, useEffect, useState } from 'react';
import { CreditCard, Loader2, RefreshCw, ShieldAlert } from 'lucide-react';
import { apiClient } from '../../services/api';
import { TenantSubscriptionSummary } from '../platform-admin/types';
import { StatusBadge } from '../../components/ui/Primitives';

interface TenantSubscriptionPanelProps {
  organizationId: string;
}

const POLICY_LABEL: Record<string, string> = {
  SUBSCRIPTION_PLAN: 'Plan Quota Enforced',
  UNSUBSCRIBED_GRACE: 'Unsubscribed Legacy Grace',
  UNSUBSCRIBED_BLOCKED: 'Subscription Required',
};

export const TenantSubscriptionPanel: React.FC<TenantSubscriptionPanelProps> = ({
  organizationId,
}) => {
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
      <div className="p-3.5 bg-canvas border border-stone-200 rounded-xl space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-ink-700">{label}</span>
          <span
            className={`px-2 py-0.5 text-[10px] font-semibold rounded-full border ${
              canCreate
                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                : 'bg-rose-50 text-rose-700 border-rose-200'
            }`}
          >
            {canCreate ? 'Available' : 'Limit Reached'}
          </span>
        </div>
        <div className="flex items-baseline justify-between r1-tabular">
          <span className="text-lg font-bold text-ink-900">
            {used}{' '}
            <span className="text-xs font-normal text-ink-500">
              / {isUnlimited ? 'Unlimited' : limit}
            </span>
          </span>
          <span className={`text-xs font-medium ${isZeroRemaining ? 'text-rose-600' : 'text-ink-500'}`}>
            {isUnlimited ? 'Unlimited' : `${remaining} remaining`}
          </span>
        </div>
        {!isUnlimited && (
          <div className="w-full h-1.5 bg-stone-200 rounded-full overflow-hidden">
            <div
              className={`h-full transition-all duration-300 ${
                isZeroRemaining ? 'bg-rose-500' : 'bg-brand-600'
              }`}
              style={{ width: `${pct}%` }}
            />
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="mt-4 pt-4 border-t border-stone-100 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <CreditCard className="w-4 h-4 text-brand-600" />
          <h3 className="text-xs font-bold uppercase tracking-wider text-ink-700">
            Subscription Plan &amp; Quotas
          </h3>
          {data && (
            <span className="px-2 py-0.5 text-[11px] font-medium bg-stone-100 text-ink-700 rounded-full">
              {POLICY_LABEL[data.enforcement_policy] || data.enforcement_policy}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={loadSubscription}
          disabled={loading}
          className="r1-btn-secondary text-xs py-1 px-2.5"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {loading && !data ? (
        <div className="flex items-center text-xs text-ink-500 py-2">
          <Loader2 className="w-4 h-4 mr-2 animate-spin text-brand-600" /> Loading subscription &amp;
          usage...
        </div>
      ) : error ? (
        <div className="p-3 bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-xl flex items-center">
          <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
          {error}
        </div>
      ) : !data ? (
        <div className="p-3 bg-stone-50 border border-dashed border-stone-300 rounded-xl text-xs text-ink-500">
          No subscription metadata available for this organization.
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 p-3 bg-stone-50/80 border border-stone-200 rounded-xl text-xs">
            <div>
              <span className="text-ink-500 mr-1.5">Current Plan:</span>
              <span className="font-bold text-ink-900">
                {data.subscription
                  ? `${data.subscription.plan.name} (${data.subscription.plan.code})`
                  : 'No Plan Assigned'}
              </span>
              {data.subscription && (
                <span className="text-ink-500 ml-2 r1-tabular">
                  Start: {data.subscription.start_date}
                  {data.subscription.end_date ? ` · Ends: ${data.subscription.end_date}` : ''}
                </span>
              )}
            </div>
            {data.subscription ? (
              <StatusBadge status={data.subscription.status} />
            ) : (
              <StatusBadge status="UNSUBSCRIBED" />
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
