import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpDown,
  BarChart3,
  Boxes,
  CreditCard,
  Loader2,
  Package,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShoppingBag,
  TrendingUp,
  Truck,
} from 'lucide-react';
import axios from 'axios';
import { apiClient } from '../../services/api';
import { Branch, Shop } from '../shops/types';
import {
  CsvExportBar,
  DateRangeControls,
  KpiCard,
  TrendBarItem,
  TrendSvgBarChart,
} from './components/AnalyticsPrimitives';
import { ShopAnalyticsResponse, ShopCsvReportType } from './types';
import {
  downloadAnalyticsCsv,
  extractAnalyticsError,
  formatCount,
  formatMoney,
  getDefaultPastRange,
  validateDateRange,
} from './utils';

interface ShopAnalyticsDashboardProps {
  shop: Shop;
  branches: Branch[];
}

export const ShopAnalyticsDashboard: React.FC<ShopAnalyticsDashboardProps> = ({ shop, branches }) => {
  const initialRange = getDefaultPastRange(30);
  const [draftDateFrom, setDraftDateFrom] = useState(initialRange.dateFrom);
  const [draftDateTo, setDraftDateTo] = useState(initialRange.dateTo);
  const [appliedDateFrom, setAppliedDateFrom] = useState(initialRange.dateFrom);
  const [appliedDateTo, setAppliedDateTo] = useState(initialRange.dateTo);
  const [selectedBranchId, setSelectedBranchId] = useState('');
  const [lowStockThreshold, setLowStockThreshold] = useState(5);
  const [validationError, setValidationError] = useState<string | null>(null);

  const [data, setData] = useState<ShopAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [downloadingType, setDownloadingType] = useState<ShopCsvReportType | null>(null);
  const [showDailyTable, setShowDailyTable] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);

  // Reset branch filter safely whenever active shop switches
  useEffect(() => {
    setSelectedBranchId('');
    setData(null);
    setError(null);
    setExportError(null);
  }, [shop.id]);

  // Keep selectedBranchId strictly within caller's permitted branches list
  useEffect(() => {
    if (selectedBranchId && !branches.some((b) => b.id === selectedBranchId)) {
      setSelectedBranchId('');
    }
  }, [branches, selectedBranchId]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const params: Record<string, string | number> = {
          date_from: appliedDateFrom,
          date_to: appliedDateTo,
          low_stock_threshold: lowStockThreshold,
          top_limit: 10,
        };
        if (selectedBranchId) {
          params.branch = selectedBranchId;
        }
        const res = await apiClient.get<ShopAnalyticsResponse>(
          `/api/v1/shops/${shop.id}/analytics/`,
          { params, signal: controller.signal }
        );
        if (active) {
          setData(res.data);
        }
      } catch (err) {
        if (!active || axios.isCancel(err)) return;
        setError(await extractAnalyticsError(err, 'Failed to load shop analytics.'));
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
  }, [shop.id, appliedDateFrom, appliedDateTo, selectedBranchId, lowStockThreshold, reloadNonce]);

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

  const handleExport = async (reportType: ShopCsvReportType) => {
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
        `/api/v1/shops/${shop.id}/analytics/export/`,
        {
          report_type: reportType,
          date_from: appliedDateFrom,
          date_to: appliedDateTo,
          branch: selectedBranchId || undefined,
          low_stock_threshold: reportType === 'inventory' ? lowStockThreshold : undefined,
        },
        `shop_${shop.code}_${reportType}.csv`
      );
    } catch (err) {
      setExportError(await extractAnalyticsError(err, 'Failed to download CSV export.'));
    } finally {
      setDownloadingType(null);
    }
  };

  const canViewCostData = Boolean(data?.scope.can_view_cost_data);
  const currency = data?.shop.currency || shop.currency || 'INR';

  const csvOptions: { type: ShopCsvReportType; label: string }[] = [
    { type: 'sales_daily', label: 'Daily Sales' },
    { type: 'top_products', label: 'Top Products' },
    { type: 'inventory', label: 'Inventory' },
    { type: 'stock_movements', label: 'Stock Movements' },
    ...(canViewCostData ? [{ type: 'purchasing' as const, label: 'Purchasing' }] : []),
  ];

  const trendItems: TrendBarItem[] = (data?.daily_sales_trend || []).map((pt) => {
    const posAmt = Number(pt.pos_sales_amount) || 0;
    const mktAmt = Number(pt.marketplace_orders_amount) || 0;
    return {
      label: pt.date,
      primaryValue: posAmt,
      secondaryValue: mktAmt,
      tooltip: `${pt.date} · POS: ${formatMoney(posAmt, currency)} · Online: ${formatMoney(mktAmt, currency)} · Refunds: ${formatMoney(pt.refunds_amount, currency)}`,
    };
  });

  return (
    <div className="space-y-5">
      {/* Header & Refresh */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h4 className="text-base font-bold text-gray-900 flex items-center gap-2">
            <BarChart3 className="w-5 h-5 text-brand-600" />
            Omnichannel Shop Analytics
          </h4>
          <p className="text-xs text-gray-500">
            POS, Online Marketplace, Inventory &amp; Stock Movements scoped to your authorized branches ({data?.period.timezone || 'Asia/Kolkata'}).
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

      {/* Filters Bar */}
      <DateRangeControls
        idPrefix="shop-analytics"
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
        extraControls={
          <>
            <div>
              <label
                htmlFor="shop-analytics-branch"
                className="block text-xs font-semibold text-gray-700 mb-1"
              >
                Permitted Branch
              </label>
              <select
                id="shop-analytics-branch"
                value={selectedBranchId}
                onChange={(e) => setSelectedBranchId(e.target.value)}
                disabled={loading}
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white min-w-[170px]"
              >
                <option value="">
                  All Permitted Branches ({branches.length})
                </option>
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.code}){b.is_primary ? ' ★' : ''}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="shop-analytics-low-stock"
                className="block text-xs font-semibold text-gray-700 mb-1"
              >
                Low-Stock Threshold
              </label>
              <select
                id="shop-analytics-low-stock"
                value={lowStockThreshold}
                onChange={(e) => setLowStockThreshold(Number(e.target.value))}
                disabled={loading}
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
              >
                {[3, 5, 10, 20, 50].map((val) => (
                  <option key={val} value={val}>
                    ≤ {val} units
                  </option>
                ))}
              </select>
            </div>
          </>
        }
      />

      {/* Export Bar */}
      {data && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-gray-200 rounded-xl px-4 py-2.5">
          <CsvExportBar
            options={csvOptions}
            downloadingType={downloadingType}
            onExport={handleExport}
          />
          <span className="text-[11px] text-gray-500">
            Showing {data.period.date_from} to {data.period.date_to} ({data.period.span_days} days)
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
        <div className="p-10 bg-gray-50 border border-gray-200 rounded-xl flex items-center justify-center text-sm text-gray-500">
          <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading shop analytics...
        </div>
      ) : error ? null : !data ? (
        <div className="p-10 text-center bg-gray-50 border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
          No analytics data available.
        </div>
      ) : (
        <div className="space-y-5">
          {/* Overview KPI Row */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <KpiCard
              label="Gross Omnichannel Sales"
              value={formatMoney(data.overview.gross_sales_amount, currency)}
              subtext={`Realized: ${formatMoney(data.overview.realized_sales_amount, currency)}`}
              tone="brand"
              icon={<TrendingUp className="w-4 h-4 text-brand-600" />}
            />
            <KpiCard
              label="Net Sales (After Refunds)"
              value={formatMoney(data.overview.net_sales_amount, currency)}
              subtext={`${formatCount(data.overview.total_transactions_count)} transactions · ${formatCount(data.overview.total_units_sold)} units`}
              tone="green"
              icon={<CreditCard className="w-4 h-4 text-green-600" />}
            />
            <KpiCard
              label="Returns & Refunds"
              value={formatMoney(data.overview.total_refunds_amount, currency)}
              subtext={`POS settled: ${formatMoney(data.pos.returns.settled_refund_amount, currency)} · Online: ${formatMoney(data.marketplace.refunds.processed_refund_amount, currency)}`}
              tone={Number(data.overview.total_refunds_amount) > 0 ? 'amber' : 'default'}
              icon={<RotateCcw className="w-4 h-4 text-amber-600" />}
            />
            <KpiCard
              label="Inventory Retail Value"
              value={formatMoney(data.inventory.retail_valuation_amount, currency)}
              subtext={`${formatCount(data.inventory.total_on_hand_units)} on-hand (${formatCount(data.inventory.total_available_units)} avail)`}
              icon={<Boxes className="w-4 h-4 text-gray-500" />}
            />
            {canViewCostData && data.inventory.cost_valuation_amount !== null ? (
              <KpiCard
                label="Inventory Cost Valuation"
                value={formatMoney(data.inventory.cost_valuation_amount, currency)}
                subtext={`${formatCount(data.inventory.costed_variants_count)} costed SKUs`}
                icon={<Truck className="w-4 h-4 text-gray-500" />}
              />
            ) : (
              <KpiCard
                label="Low / Out-of-Stock SKUs"
                value={`${formatCount(data.inventory.low_stock_variants_count)} / ${formatCount(data.inventory.out_of_stock_variants_count)}`}
                subtext={`Threshold ≤ ${data.inventory.low_stock_threshold} units`}
                tone={data.inventory.out_of_stock_variants_count > 0 ? 'red' : 'default'}
                icon={<AlertTriangle className="w-4 h-4 text-amber-600" />}
              />
            )}
          </div>

          {/* Daily Trend Chart */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-gray-600">
              <span>
                Channel Split: <strong className="text-brand-700">POS {data.overview.pos_share_pct}%</strong> vs{' '}
                <strong className="text-emerald-700">Marketplace {data.overview.marketplace_share_pct}%</strong>
              </span>
              <div className="flex items-center gap-3">
                <span>
                  Scoped to {data.scope.branch_name || `${data.scope.permitted_branch_count} permitted branch(es)`}
                </span>
                <button
                  type="button"
                  onClick={() => setShowDailyTable((v) => !v)}
                  className="px-2 py-0.5 text-[11px] font-medium border border-gray-300 rounded hover:bg-gray-50 text-gray-700"
                >
                  {showDailyTable ? 'Hide Daily Table' : 'Show Daily Table'}
                </button>
              </div>
            </div>
            <TrendSvgBarChart
              title="Daily Sales Trend (POS vs Online Marketplace)"
              items={trendItems}
              primaryLabel="POS Sales"
              secondaryLabel="Marketplace Orders"
              valueFormatter={(v) => formatMoney(v, currency)}
            />
            {showDailyTable && data.daily_sales_trend.length > 0 && (
              <div className="overflow-x-auto max-h-60 overflow-y-auto border-t border-gray-100 pt-2">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600 sticky top-0">
                    <tr>
                      <th className="px-2.5 py-1.5 text-left">Date (IST)</th>
                      <th className="px-2.5 py-1.5 text-right">POS Sales</th>
                      <th className="px-2.5 py-1.5 text-right">Online Orders</th>
                      <th className="px-2.5 py-1.5 text-right">Gross</th>
                      <th className="px-2.5 py-1.5 text-right">Refunds</th>
                      <th className="px-2.5 py-1.5 text-right">Net</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {[...data.daily_sales_trend].reverse().map((row) => (
                      <tr key={row.date}>
                        <td className="px-2.5 py-1.5 font-mono">{row.date}</td>
                        <td className="px-2.5 py-1.5 text-right">
                          {formatMoney(row.pos_sales_amount, currency)} ({row.pos_sales_count})
                        </td>
                        <td className="px-2.5 py-1.5 text-right">
                          {formatMoney(row.marketplace_orders_amount, currency)} ({row.marketplace_orders_count})
                        </td>
                        <td className="px-2.5 py-1.5 text-right font-medium">
                          {formatMoney(row.gross_sales_amount, currency)}
                        </td>
                        <td className="px-2.5 py-1.5 text-right text-amber-700">
                          {formatMoney(row.refunds_amount, currency)}
                        </td>
                        <td className="px-2.5 py-1.5 text-right font-bold">
                          {formatMoney(row.net_sales_amount, currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Channel Breakdown: POS vs Marketplace */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* POS Breakdown */}
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h5 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                  <ShoppingBag className="w-4 h-4 text-brand-600" />
                  POS Counter Performance
                </h5>
                <span className="text-xs font-semibold text-brand-700">
                  {formatMoney(data.pos.completed_sales_amount, currency)}
                </span>
              </div>

              <div className="grid grid-cols-3 gap-2 text-xs bg-gray-50 p-2.5 rounded-lg">
                <div>
                  <div className="text-gray-500">Completed</div>
                  <div className="font-bold">{formatCount(data.pos.completed_sales_count)}</div>
                </div>
                <div>
                  <div className="text-gray-500">Avg Ticket</div>
                  <div className="font-bold">{formatMoney(data.pos.average_order_value, currency)}</div>
                </div>
                <div>
                  <div className="text-gray-500">Cancelled / Drafts</div>
                  <div className="font-bold">
                    {data.pos.cancelled_sales_count} / {data.pos.open_drafts_count}
                  </div>
                </div>
              </div>

              <div>
                <div className="text-xs font-semibold text-gray-700 mb-1.5">POS Payment Methods</div>
                {data.pos.payment_methods.length === 0 ? (
                  <p className="text-xs text-gray-400">No confirmed POS payments in range.</p>
                ) : (
                  <div className="space-y-1.5 text-xs">
                    {data.pos.payment_methods.map((pm) => (
                      <div key={pm.payment_method} className="flex items-center justify-between border-b border-gray-100 pb-1">
                        <span className="font-medium text-gray-700">
                          {pm.payment_method} ({pm.sale_count ?? pm.payment_count ?? 0} sales)
                        </span>
                        <span className="font-semibold text-gray-900">
                          {formatMoney(pm.total_amount, currency)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="border-t border-gray-100 pt-2.5 text-xs space-y-1">
                <div className="font-semibold text-gray-700">POS Returns &amp; Refunds</div>
                <div className="flex justify-between text-gray-600">
                  <span>
                    Completed Returns: <strong>{data.pos.returns.completed_returns_count}</strong> ({data.pos.returns.returned_units} returned · {data.pos.returns.restocked_units} restocked)
                  </span>
                  <span className="font-semibold text-amber-800">
                    Settled: {formatMoney(data.pos.returns.settled_refund_amount, currency)}
                  </span>
                </div>
                {data.pos.returns.refund_methods.map((rm) => (
                  <div key={rm.refund_method} className="flex justify-between text-[11px] text-gray-500 pl-2">
                    <span>{rm.refund_method} ({rm.refund_count})</span>
                    <span>{formatMoney(rm.total_amount, currency)}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Marketplace Breakdown */}
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h5 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                  <Package className="w-4 h-4 text-emerald-600" />
                  Online Marketplace Performance
                </h5>
                <span className="text-xs font-semibold text-emerald-700">
                  {formatMoney(data.marketplace.non_cancelled_orders_amount, currency)}
                </span>
              </div>

              <div className="grid grid-cols-3 gap-2 text-xs bg-gray-50 p-2.5 rounded-lg">
                <div>
                  <div className="text-gray-500">Active / Valid Orders</div>
                  <div className="font-bold">
                    {data.marketplace.non_cancelled_orders_count} (open: {data.marketplace.open_orders_count})
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Delivered / Completed</div>
                  <div className="font-bold">
                    {data.marketplace.delivered_completed_orders_count} ({formatMoney(data.marketplace.delivered_completed_orders_amount, currency)})
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Cancelled Orders</div>
                  <div className="font-bold text-red-700">
                    {data.marketplace.cancelled_orders_count} ({formatMoney(data.marketplace.cancelled_orders_amount, currency)})
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <div className="font-semibold text-gray-700 mb-1">By Payment Method</div>
                  {data.marketplace.payment_methods.length === 0 ? (
                    <p className="text-gray-400">No marketplace orders in range.</p>
                  ) : (
                    data.marketplace.payment_methods.map((pm) => (
                      <div key={pm.payment_method} className="flex justify-between py-0.5">
                        <span className="text-gray-600">{pm.payment_method} ({pm.order_count})</span>
                        <span className="font-semibold">{formatMoney(pm.total_amount, currency)}</span>
                      </div>
                    ))
                  )}
                </div>
                <div>
                  <div className="font-semibold text-gray-700 mb-1">By Fulfillment</div>
                  {data.marketplace.fulfillment_types.length === 0 ? (
                    <p className="text-gray-400">None in range.</p>
                  ) : (
                    data.marketplace.fulfillment_types.map((ft) => (
                      <div key={ft.fulfillment_type} className="flex justify-between py-0.5">
                        <span className="text-gray-600">{ft.fulfillment_type} ({ft.order_count})</span>
                        <span className="font-semibold">{formatMoney(ft.total_amount, currency)}</span>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="border-t border-gray-100 pt-2.5 text-xs space-y-1">
                <div className="flex justify-between text-gray-600">
                  <span>
                    Processed Refunds: <strong>{data.marketplace.refunds.processed_refunds_count}</strong> (Pending: {data.marketplace.refunds.pending_refunds_count})
                  </span>
                  <span className="font-semibold text-amber-800">
                    {formatMoney(data.marketplace.refunds.processed_refund_amount, currency)}
                  </span>
                </div>
                {canViewCostData && data.marketplace.allocations && (
                  <div className="p-2 bg-emerald-50/60 border border-emerald-200 rounded-lg text-[11px] flex flex-wrap justify-between gap-2 text-emerald-900">
                    <span>
                      PA Escrow Net Seller: <strong>{formatMoney(data.marketplace.allocations.net_seller_amount, currency)}</strong>
                    </span>
                    <span>
                      Platform Fee: <strong>{formatMoney(data.marketplace.allocations.platform_fee_amount, currency)}</strong>
                    </span>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Top-Selling Products */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
            <h5 className="text-sm font-bold text-gray-900">Top-Selling Products &amp; SKUs</h5>
            {data.top_products.length === 0 ? (
              <div className="py-6 text-center text-xs text-gray-500">
                No product sales recorded across POS or Marketplace in this date range.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-3 py-2 text-left">SKU / Variant</th>
                      <th className="px-3 py-2 text-left">Product</th>
                      <th className="px-3 py-2 text-right">POS Units</th>
                      <th className="px-3 py-2 text-right">Online Units</th>
                      <th className="px-3 py-2 text-right">Total Units</th>
                      <th className="px-3 py-2 text-right">Total Revenue</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {data.top_products.map((item) => (
                      <tr key={item.variant_id}>
                        <td className="px-3 py-2 font-mono font-semibold text-gray-800">
                          {item.sku}
                          <div className="text-[11px] font-sans font-normal text-gray-500">
                            {item.size} / {item.color}
                          </div>
                        </td>
                        <td className="px-3 py-2">
                          <div className="font-medium text-gray-900">{item.product_name}</div>
                          <div className="text-[11px] text-gray-400">
                            {item.product_code}
                            {item.category_name ? ` · ${item.category_name}` : ''}
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right">{formatCount(item.pos_units_sold)}</td>
                        <td className="px-3 py-2 text-right">{formatCount(item.marketplace_units_sold)}</td>
                        <td className="px-3 py-2 text-right font-semibold">{formatCount(item.total_units_sold)}</td>
                        <td className="px-3 py-2 text-right font-bold text-gray-900">
                          {formatMoney(item.total_revenue_amount, currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Inventory & Low-Stock Alerts */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h5 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4 text-amber-600" />
                Inventory &amp; Low-Stock Alerts (Threshold ≤ {data.inventory.low_stock_threshold})
              </h5>
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="px-2 py-0.5 bg-green-50 text-green-800 border border-green-200 rounded-full">
                  In Stock: {data.inventory.in_stock_variants_count}
                </span>
                <span className="px-2 py-0.5 bg-amber-50 text-amber-800 border border-amber-200 rounded-full">
                  Low Stock: {data.inventory.low_stock_variants_count}
                </span>
                <span className="px-2 py-0.5 bg-red-50 text-red-800 border border-red-200 rounded-full">
                  Out of Stock: {data.inventory.out_of_stock_variants_count}
                </span>
              </div>
            </div>

            {data.inventory.low_stock_items.length === 0 ? (
              <div className="py-5 text-center text-xs text-gray-500">
                All tracked SKUs are above the low-stock threshold.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-3 py-2 text-left">SKU</th>
                      <th className="px-3 py-2 text-left">Product</th>
                      <th className="px-3 py-2 text-left">State</th>
                      <th className="px-3 py-2 text-right">On Hand</th>
                      <th className="px-3 py-2 text-right">Reserved</th>
                      <th className="px-3 py-2 text-right">Available</th>
                      <th className="px-3 py-2 text-right">Retail Price</th>
                      {canViewCostData && <th className="px-3 py-2 text-right">Est. Cost</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {data.inventory.low_stock_items.map((row) => (
                      <tr key={row.variant_id}>
                        <td className="px-3 py-2 font-mono font-semibold">{row.sku}</td>
                        <td className="px-3 py-2">
                          {row.product_name} ({row.size}/{row.color})
                        </td>
                        <td className="px-3 py-2">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${
                              row.stock_state === 'OUT_OF_STOCK'
                                ? 'bg-red-50 text-red-700 border-red-200'
                                : 'bg-amber-50 text-amber-800 border-amber-200'
                            }`}
                          >
                            {row.stock_state}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right">{row.on_hand}</td>
                        <td className="px-3 py-2 text-right">{row.reserved}</td>
                        <td className="px-3 py-2 text-right font-bold">{row.available}</td>
                        <td className="px-3 py-2 text-right">{formatMoney(row.retail_unit_price, currency)}</td>
                        {canViewCostData && (
                          <td className="px-3 py-2 text-right">
                            {row.estimated_unit_cost != null
                              ? formatMoney(row.estimated_unit_cost, currency)
                              : '—'}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Stock Movements & Purchasing Spend */}
          <div className={`grid grid-cols-1 ${canViewCostData && data.purchasing ? 'lg:grid-cols-2' : ''} gap-4`}>
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h5 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                  <ArrowUpDown className="w-4 h-4 text-brand-600" />
                  Stock Movement Summary
                </h5>
                <span className="text-xs text-gray-500">
                  {formatCount(data.stock_movements.total_movements_count)} ledger movements
                </span>
              </div>
              <div className="grid grid-cols-3 gap-2 text-xs bg-gray-50 p-2.5 rounded-lg">
                <div>
                  <div className="text-gray-500">Total Inflow</div>
                  <div className="font-bold text-green-700">+{formatCount(data.stock_movements.total_inflow_units)}</div>
                </div>
                <div>
                  <div className="text-gray-500">Total Outflow</div>
                  <div className="font-bold text-red-700">-{formatCount(data.stock_movements.total_outflow_units)}</div>
                </div>
                <div>
                  <div className="text-gray-500">Net Change</div>
                  <div className="font-bold">{data.stock_movements.net_quantity_delta}</div>
                </div>
              </div>
              {data.stock_movements.by_type.length === 0 ? (
                <p className="text-xs text-gray-500 text-center py-4">No stock movements in date range.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full text-xs divide-y divide-gray-200">
                    <thead className="bg-gray-50 text-gray-600">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left">Type</th>
                        <th className="px-2.5 py-1.5 text-right">Count</th>
                        <th className="px-2.5 py-1.5 text-right">In</th>
                        <th className="px-2.5 py-1.5 text-right">Out</th>
                        <th className="px-2.5 py-1.5 text-right">Net</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {data.stock_movements.by_type.map((mv) => (
                        <tr key={mv.movement_type}>
                          <td className="px-2.5 py-1.5 font-medium">{mv.movement_type}</td>
                          <td className="px-2.5 py-1.5 text-right">{mv.movement_count}</td>
                          <td className="px-2.5 py-1.5 text-right text-green-700">{mv.inflow_units}</td>
                          <td className="px-2.5 py-1.5 text-right text-red-700">{mv.outflow_units}</td>
                          <td className="px-2.5 py-1.5 text-right font-semibold">{mv.net_quantity_delta}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {canViewCostData && data.purchasing && (
              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h5 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                    <Truck className="w-4 h-4 text-brand-600" />
                    Purchasing Spend Summary
                  </h5>
                  <span className="text-xs text-gray-500">
                    {data.purchasing.total_purchase_orders_count} POs in period
                  </span>
                </div>
                <div className="grid grid-cols-3 gap-2 text-xs bg-gray-50 p-2.5 rounded-lg">
                  <div>
                    <div className="text-gray-500">Committed Spend</div>
                    <div className="font-bold">
                      {formatMoney(data.purchasing.committed_spend_amount, currency)}
                    </div>
                  </div>
                  <div>
                    <div className="text-gray-500">Fully Received POs</div>
                    <div className="font-bold">
                      {formatMoney(data.purchasing.received_po_spend_amount, currency)}
                    </div>
                  </div>
                  <div>
                    <div className="text-gray-500">GRN Accepted Value</div>
                    <div className="font-bold text-green-700">
                      {formatMoney(data.purchasing.receipts_accepted_value_amount, currency)}
                    </div>
                    <div className="text-[10px] text-gray-500">
                      {formatCount(data.purchasing.receipts_accepted_units)} units accepted
                    </div>
                  </div>
                </div>
                {data.purchasing.by_status.length === 0 ? (
                  <p className="text-xs text-gray-500 text-center py-4">No purchase orders created in date range.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="min-w-full text-xs divide-y divide-gray-200">
                      <thead className="bg-gray-50 text-gray-600">
                        <tr>
                          <th className="px-2.5 py-1.5 text-left">PO Status</th>
                          <th className="px-2.5 py-1.5 text-right">PO Count</th>
                          <th className="px-2.5 py-1.5 text-right">Total Value</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100">
                        {data.purchasing.by_status.map((st) => (
                          <tr key={st.status}>
                            <td className="px-2.5 py-1.5 font-medium">{st.status}</td>
                            <td className="px-2.5 py-1.5 text-right">{st.po_count}</td>
                            <td className="px-2.5 py-1.5 text-right font-semibold">
                              {formatMoney(st.total_amount, currency)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
