import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  BarChart3,
  Building2,
  CreditCard,
  Layers,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Store,
  TrendingUp,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import {
  CsvExportBar,
  DateRangeControls,
  KpiCard,
  TrendBarItem,
  TrendSvgBarChart,
} from './components/AnalyticsPrimitives';
import { PlatformAnalyticsResponse, PlatformCsvReportType } from './types';
import {
  downloadAnalyticsCsv,
  extractAnalyticsError,
  formatCount,
  formatMoney,
  getDefaultPastRange,
  validateDateRange,
} from './utils';

interface PlatformAnalyticsDashboardProps {
  onAuthError?: (err: unknown) => Promise<void> | void;
}

export const PlatformAnalyticsDashboard: React.FC<PlatformAnalyticsDashboardProps> = ({
  onAuthError,
}) => {
  const initialRange = getDefaultPastRange(30);
  const [draftDateFrom, setDraftDateFrom] = useState(initialRange.dateFrom);
  const [draftDateTo, setDraftDateTo] = useState(initialRange.dateTo);
  const [appliedDateFrom, setAppliedDateFrom] = useState(initialRange.dateFrom);
  const [appliedDateTo, setAppliedDateTo] = useState(initialRange.dateTo);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [chartMetric, setChartMetric] = useState<'gmv' | 'tenants'>('gmv');

  const [data, setData] = useState<PlatformAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [downloadingType, setDownloadingType] = useState<PlatformCsvReportType | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiClient.get<PlatformAnalyticsResponse>('/api/v1/platform/analytics/', {
          params: {
            date_from: appliedDateFrom,
            date_to: appliedDateTo,
          },
          signal: controller.signal,
        });
        if (active) {
          setData(res.data);
        }
      } catch (err) {
        if (!active || axios.isCancel(err)) return;
        await onAuthError?.(err);
        if (active) {
          setError(await extractAnalyticsError(err, 'Failed to load platform analytics.'));
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    };

    void load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [appliedDateFrom, appliedDateTo, onAuthError, reloadNonce]);

  const handleApplyRange = () => {
    const errMsg = validateDateRange(draftDateFrom, draftDateTo);
    if (errMsg) {
      setValidationError(errMsg);
      return;
    }
    setValidationError(null);
    if (draftDateFrom === appliedDateFrom && draftDateTo === appliedDateTo) {
      setReloadNonce((n) => n + 1);
    } else {
      setAppliedDateFrom(draftDateFrom);
      setAppliedDateTo(draftDateTo);
    }
  };

  const handlePreset = (from: string, to: string) => {
    setValidationError(null);
    setDraftDateFrom(from);
    setDraftDateTo(to);
    if (from === appliedDateFrom && to === appliedDateTo) {
      setReloadNonce((n) => n + 1);
      return;
    }
    setAppliedDateFrom(from);
    setAppliedDateTo(to);
  };

  const handleExport = async (reportType: PlatformCsvReportType) => {
    if (downloadingType !== null) return;
    const rangeErr = validateDateRange(appliedDateFrom, appliedDateTo);
    if (rangeErr) {
      setExportError(rangeErr);
      return;
    }
    setExportError(null);
    setDownloadingType(reportType);
    try {
      await downloadAnalyticsCsv(
        '/api/v1/platform/analytics/export/',
        {
          report_type: reportType,
          date_from: appliedDateFrom,
          date_to: appliedDateTo,
        },
        `platform_${reportType}.csv`
      );
    } catch (err) {
      await onAuthError?.(err);
      setExportError(await extractAnalyticsError(err, 'Failed to download platform CSV export.'));
    } finally {
      setDownloadingType(null);
    }
  };

  const trendItems: TrendBarItem[] = (data?.daily_trend || []).map((pt) => {
    if (chartMetric === 'tenants') {
      const orgAndShop = pt.new_organizations + pt.new_shops;
      return {
        label: pt.date,
        primaryValue: orgAndShop,
        secondaryValue: pt.new_malls,
        tooltip: `${pt.date} · New Orgs: ${pt.new_organizations} · New Shops: ${pt.new_shops} · New Malls: ${pt.new_malls}`,
      };
    }
    return {
      label: pt.date,
      primaryValue: Number(pt.non_cancelled_gmv) || 0,
      secondaryValue: Number(pt.processed_refund_amount) || 0,
      tooltip: `${pt.date} · Orders: ${pt.non_cancelled_orders_count} · GMV: ${formatMoney(pt.non_cancelled_gmv)} · Refunds: ${formatMoney(pt.processed_refund_amount)}`,
    };
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-base font-bold text-gray-900 flex items-center gap-2">
            <BarChart3 className="w-5 h-5 text-brand-600" />
            Platform Growth, Subscriptions &amp; Marketplace Analytics
          </h3>
          <p className="text-xs text-gray-500">
            Privacy-safe aggregate ecosystem metrics only · Zero tenant/customer PII or secret credentials ({data?.period.timezone || 'Asia/Kolkata'}).
          </p>
        </div>

        <button
          type="button"
          onClick={() => setReloadNonce((n) => n + 1)}
          disabled={loading}
          className="inline-flex items-center px-3 py-1.5 text-xs font-medium bg-gray-100 hover:bg-gray-200 text-gray-700 rounded-lg disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      <DateRangeControls
        idPrefix="platform-analytics"
        dateFrom={draftDateFrom}
        dateTo={draftDateTo}
        onDateFromChange={(v) => {
          setDraftDateFrom(v);
          setValidationError(null);
        }}
        onDateToChange={(v) => {
          setDraftDateTo(v);
          setValidationError(null);
        }}
        onApply={handleApplyRange}
        onSelectPreset={handlePreset}
        loading={loading}
        validationError={validationError}
      />

      {data && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-gray-200 rounded-xl px-4 py-2.5">
          <CsvExportBar
            options={[
              { type: 'daily_growth', label: 'Daily Growth & GMV' },
              { type: 'subscriptions_by_plan', label: 'Subscriptions by Plan' },
            ]}
            downloadingType={downloadingType}
            onExport={handleExport}
          />
          <span className="text-[11px] text-gray-500">
            Window: {data.period.date_from} to {data.period.date_to} ({data.period.span_days} days)
          </span>
        </div>
      )}

      {exportError && (
        <div role="alert" className="p-3 bg-red-50 border border-red-200 text-red-700 text-xs rounded-lg flex items-center">
          <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
          {exportError}
        </div>
      )}

      {error && (
        <div role="alert" className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg flex items-center">
          <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
          {error}
        </div>
      )}

      {loading && !data ? (
        <div className="p-10 bg-white border border-gray-200 rounded-xl flex items-center justify-center text-sm text-gray-500">
          <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading platform analytics...
        </div>
      ) : error ? null : !data ? (
        <div className="p-10 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
          No platform analytics available.
        </div>
      ) : (
        <div className="space-y-5">
          {/* Tenant Growth KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
            <KpiCard
              label="Organizations"
              value={formatCount(data.tenant_growth.organizations.total)}
              subtext={`+${formatCount(data.tenant_growth.organizations.new_in_period)} in period (${data.tenant_growth.organizations.active} active)`}
              icon={<Layers className="w-4 h-4 text-gray-500" />}
            />
            <KpiCard
              label="Shops"
              value={formatCount(data.tenant_growth.shops.total)}
              subtext={`+${formatCount(data.tenant_growth.shops.new_in_period)} in period (${data.tenant_growth.shops.marketplace_enabled} listed)`}
              icon={<Store className="w-4 h-4 text-gray-500" />}
            />
            <KpiCard
              label="Malls"
              value={formatCount(data.tenant_growth.malls.total)}
              subtext={`+${formatCount(data.tenant_growth.malls.new_in_period)} in period (${data.tenant_growth.malls.active_leases} leases)`}
              icon={<Building2 className="w-4 h-4 text-gray-500" />}
            />
            <KpiCard
              label="Marketplace GMV"
              value={formatMoney(data.marketplace_transactions.orders.non_cancelled_gmv)}
              subtext={`${formatCount(data.marketplace_transactions.orders.non_cancelled_orders_count)} orders · Delivered: ${formatMoney(data.marketplace_transactions.orders.delivered_completed_gmv)}`}
              tone="brand"
              icon={<TrendingUp className="w-4 h-4 text-brand-600" />}
            />
            <KpiCard
              label="Aggregate Refunds"
              value={formatMoney(data.marketplace_transactions.refunds.processed_refund_amount)}
              subtext={`${formatCount(data.marketplace_transactions.refunds.processed_refunds_count)} processed (${formatCount(data.marketplace_transactions.refunds.pending_refunds_count)} pending)`}
              tone={
                Number(data.marketplace_transactions.refunds.processed_refund_amount) > 0
                  ? 'amber'
                  : 'default'
              }
              icon={<RotateCcw className="w-4 h-4 text-amber-600" />}
            />
            <KpiCard
              label="Platform Commission"
              value={formatMoney(
                data.marketplace_transactions.commission_and_allocations
                  .platform_commission_amount
              )}
              subtext={`Ledger net: ${formatMoney(data.marketplace_transactions.commission_and_allocations.ledger_net_commission_amount)}`}
              tone="green"
              icon={<CreditCard className="w-4 h-4 text-green-600" />}
            />
          </div>

          {/* Daily Trend Chart */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs text-gray-600">
                Captured Gateway Volume:{' '}
                <strong className="text-gray-900">
                  {formatMoney(data.marketplace_transactions.payments.captured_amount)}
                </strong>{' '}
                ({data.marketplace_transactions.payments.captured_payments_count} captured payments ·{' '}
                {data.marketplace_transactions.orders.cancelled_orders_count} cancelled orders)
              </div>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() => setChartMetric('gmv')}
                  className={`px-2.5 py-1 text-xs font-medium rounded-lg ${
                    chartMetric === 'gmv'
                      ? 'bg-brand-600 text-white'
                      : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                  }`}
                >
                  Daily GMV &amp; Refunds
                </button>
                <button
                  type="button"
                  onClick={() => setChartMetric('tenants')}
                  className={`px-2.5 py-1 text-xs font-medium rounded-lg ${
                    chartMetric === 'tenants'
                      ? 'bg-brand-600 text-white'
                      : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                  }`}
                >
                  Daily Tenant Growth
                </button>
              </div>
            </div>

            <TrendSvgBarChart
              title={
                chartMetric === 'gmv'
                  ? 'Daily Marketplace GMV & Processed Refunds'
                  : 'Daily Tenant Creation (Orgs + Shops & Malls)'
              }
              items={trendItems}
              primaryLabel={chartMetric === 'gmv' ? 'Non-Cancelled GMV' : 'Orgs + Shops Created'}
              secondaryLabel={chartMetric === 'gmv' ? 'Processed Refunds' : 'Malls Created'}
              valueFormatter={(v) => (chartMetric === 'gmv' ? formatMoney(v) : formatCount(v))}
            />
          </div>

          {/* Subscriptions Status & Plan Distribution */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3 shadow-sm">
              <div className="flex items-center justify-between">
                <h4 className="text-sm font-bold text-gray-900">Subscription Status Distribution</h4>
                <span className="text-xs text-gray-500">
                  Open: {data.subscriptions.open_subscriptions_count} · Unsubscribed Orgs:{' '}
                  {data.subscriptions.unsubscribed_organizations_count}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
                {(
                  [
                    ['ACTIVE', 'bg-green-50 border-green-200 text-green-800'],
                    ['TRIALING', 'bg-blue-50 border-blue-200 text-blue-800'],
                    ['PAST_DUE', 'bg-amber-50 border-amber-200 text-amber-800'],
                    ['SUSPENDED', 'bg-red-50 border-red-200 text-red-800'],
                    ['EXPIRED', 'bg-gray-50 border-gray-200 text-gray-700'],
                    ['CANCELLED', 'bg-gray-50 border-gray-200 text-gray-700'],
                  ] as const
                ).map(([statusKey, cls]) => (
                  <div key={statusKey} className={`border rounded-lg p-2.5 ${cls}`}>
                    <div className="text-[11px] opacity-80">{statusKey}</div>
                    <div className="text-lg font-bold">
                      {formatCount(data.subscriptions.status_distribution[statusKey])}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3 shadow-sm">
              <div className="flex items-center justify-between">
                <h4 className="text-sm font-bold text-gray-900">Subscription Plan Distribution</h4>
                <span className="text-xs text-gray-500">
                  {data.subscriptions.active_plans} active / {data.subscriptions.total_plans} total plans
                </span>
              </div>
              {data.subscriptions.plan_distribution.length === 0 ? (
                <p className="text-xs text-gray-500 py-6 text-center">No subscription plans defined.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full text-xs divide-y divide-gray-200">
                    <thead className="bg-gray-50 text-gray-600">
                      <tr>
                        <th className="px-2.5 py-2 text-left">Plan</th>
                        <th className="px-2.5 py-2 text-right">Open</th>
                        <th className="px-2.5 py-2 text-right">Active</th>
                        <th className="px-2.5 py-2 text-right">Trialing</th>
                        <th className="px-2.5 py-2 text-right">Past Due</th>
                        <th className="px-2.5 py-2 text-right">Suspended</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {data.subscriptions.plan_distribution.map((p) => (
                        <tr key={p.plan_id}>
                          <td className="px-2.5 py-2 font-medium text-gray-900">
                            {p.plan_name}{' '}
                            <span className="font-mono text-[10px] text-gray-400">({p.plan_code})</span>
                          </td>
                          <td className="px-2.5 py-2 text-right font-bold">{p.open_subscriptions_count}</td>
                          <td className="px-2.5 py-2 text-right text-green-700">{p.active_count}</td>
                          <td className="px-2.5 py-2 text-right text-blue-700">{p.trialing_count}</td>
                          <td className="px-2.5 py-2 text-right text-amber-700">{p.past_due_count}</td>
                          <td className="px-2.5 py-2 text-right text-red-700">{p.suspended_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          {/* Marketplace Allocations & Payment Methods */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-2.5 shadow-sm text-xs">
              <h4 className="text-sm font-bold text-gray-900">
                Marketplace Order Payment Breakdown
              </h4>
              {data.marketplace_transactions.orders.by_payment_method.length === 0 ? (
                <p className="text-gray-500 py-4 text-center">No non-cancelled orders in period.</p>
              ) : (
                <div className="space-y-1.5">
                  {data.marketplace_transactions.orders.by_payment_method.map((pm) => (
                    <div key={pm.payment_method} className="flex justify-between border-b border-gray-100 pb-1">
                      <span className="font-medium text-gray-700">
                        {pm.payment_method} ({pm.order_count ?? 0} orders)
                      </span>
                      <span className="font-semibold text-gray-900">
                        {formatMoney(pm.total_amount)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-2.5 shadow-sm text-xs">
              <h4 className="text-sm font-bold text-gray-900">
                PA Escrow &amp; Platform Commission Summary
              </h4>
              <div className="grid grid-cols-2 gap-2.5 bg-gray-50 p-3 rounded-lg">
                <div>
                  <div className="text-gray-500">Gross Allocated</div>
                  <div className="font-bold">
                    {formatMoney(
                      data.marketplace_transactions.commission_and_allocations.gross_allocated_amount
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Net Seller Payable</div>
                  <div className="font-bold">
                    {formatMoney(
                      data.marketplace_transactions.commission_and_allocations.net_seller_amount
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Platform Commission Fee</div>
                  <div className="font-bold text-green-700">
                    {formatMoney(
                      data.marketplace_transactions.commission_and_allocations
                        .platform_commission_amount
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Refund Clawback Allocated</div>
                  <div className="font-bold text-amber-700">
                    {formatMoney(
                      data.marketplace_transactions.commission_and_allocations
                        .refunded_allocated_amount
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Daily Trend Table */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3 shadow-sm">
            <h4 className="text-sm font-bold text-gray-900">Daily Platform Activity Log</h4>
            <div className="overflow-x-auto max-h-72 overflow-y-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600 sticky top-0">
                  <tr>
                    <th className="px-3 py-2 text-left">Date (IST)</th>
                    <th className="px-3 py-2 text-right">New Orgs</th>
                    <th className="px-3 py-2 text-right">New Shops</th>
                    <th className="px-3 py-2 text-right">New Malls</th>
                    <th className="px-3 py-2 text-right">Orders</th>
                    <th className="px-3 py-2 text-right">GMV</th>
                    <th className="px-3 py-2 text-right">Refunds</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {[...data.daily_trend].reverse().map((row) => (
                    <tr key={row.date}>
                      <td className="px-3 py-1.5 font-mono">{row.date}</td>
                      <td className="px-3 py-1.5 text-right">{row.new_organizations}</td>
                      <td className="px-3 py-1.5 text-right">{row.new_shops}</td>
                      <td className="px-3 py-1.5 text-right">{row.new_malls}</td>
                      <td className="px-3 py-1.5 text-right">{row.non_cancelled_orders_count}</td>
                      <td className="px-3 py-1.5 text-right font-semibold">
                        {formatMoney(row.non_cancelled_gmv)}
                      </td>
                      <td className="px-3 py-1.5 text-right text-amber-700">
                        {formatMoney(row.processed_refund_amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
