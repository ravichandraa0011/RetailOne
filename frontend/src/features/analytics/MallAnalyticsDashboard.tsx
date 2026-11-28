import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  Building2,
  CalendarClock,
  Layers,
  Loader2,
  MapPin,
  RefreshCw,
  ShieldAlert,
  Store,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Mall } from '../mall/types';
import { CsvExportBar, DateRangeControls, KpiCard } from './components/AnalyticsPrimitives';
import { MallAnalyticsResponse, MallCsvReportType } from './types';
import {
  downloadAnalyticsCsv,
  extractAnalyticsError,
  formatCount,
  getDefaultForwardRange,
  validateDateRange,
} from './utils';

interface MallAnalyticsDashboardProps {
  mall: Mall;
}

export const MallAnalyticsDashboard: React.FC<MallAnalyticsDashboardProps> = ({ mall }) => {
  const initialRange = getDefaultForwardRange(90);
  const [draftDateFrom, setDraftDateFrom] = useState(initialRange.dateFrom);
  const [draftDateTo, setDraftDateTo] = useState(initialRange.dateTo);
  const [appliedDateFrom, setAppliedDateFrom] = useState(initialRange.dateFrom);
  const [appliedDateTo, setAppliedDateTo] = useState(initialRange.dateTo);
  const [validationError, setValidationError] = useState<string | null>(null);

  const [data, setData] = useState<MallAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [downloadingType, setDownloadingType] = useState<MallCsvReportType | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    setData(null);
    setError(null);
    setExportError(null);
  }, [mall.id]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiClient.get<MallAnalyticsResponse>(
          `/api/v1/malls/${mall.id}/analytics/`,
          {
            params: {
              date_from: appliedDateFrom,
              date_to: appliedDateTo,
            },
            signal: controller.signal,
          }
        );
        if (active) {
          setData(res.data);
        }
      } catch (err) {
        if (!active || axios.isCancel(err)) return;
        setError(await extractAnalyticsError(err, 'Failed to load mall analytics.'));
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
  }, [mall.id, appliedDateFrom, appliedDateTo, reloadNonce]);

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

  const handleExport = async (reportType: MallCsvReportType) => {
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
        `/api/v1/malls/${mall.id}/analytics/export/`,
        {
          report_type: reportType,
          date_from: appliedDateFrom,
          date_to: appliedDateTo,
        },
        `mall_${mall.code}_${reportType}.csv`
      );
    } catch (err) {
      setExportError(await extractAnalyticsError(err, 'Failed to download mall CSV export.'));
    } finally {
      setDownloadingType(null);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h4 className="text-base font-bold text-gray-900 flex items-center gap-2">
            <Building2 className="w-5 h-5 text-brand-600" />
            Mall Occupancy &amp; Leasing Analytics
          </h4>
          <p className="text-xs text-gray-500">
            ADR-04 Compliant View · Topology, unit &amp; sq.ft. occupancy, floor/zone distribution, and lease expiration window only.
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

      {/* Expiring Leases Date Range Selector */}
      <DateRangeControls
        idPrefix="mall-analytics"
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
        forwardPresets
        validationError={validationError}
      />

      {data && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-gray-200 rounded-xl px-4 py-2.5">
          <CsvExportBar
            options={[
              { type: 'floors', label: 'Floors Occupancy' },
              { type: 'zones', label: 'Zones Occupancy' },
              { type: 'expiring_leases', label: 'Expiring Leases' },
            ]}
            downloadingType={downloadingType}
            onExport={handleExport}
          />
          <span className="text-[11px] text-gray-500">
            Lease Expiration Window: {data.expiring_window.date_from} to {data.expiring_window.date_to}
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
          <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading mall occupancy analytics...
        </div>
      ) : error ? null : !data ? (
        <div className="p-10 text-center bg-gray-50 border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
          No mall analytics available.
        </div>
      ) : (
        <div className="space-y-5">
          {/* Occupancy Overview KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <KpiCard
              label="Unit Occupancy Rate"
              value={`${data.occupancy_overview.unit_occupancy_rate_pct}%`}
              subtext={`${formatCount(data.occupancy_overview.occupied_units)} occupied / ${formatCount(data.occupancy_overview.total_units)} units`}
              tone="brand"
              icon={<Building2 className="w-4 h-4 text-brand-600" />}
            />
            <KpiCard
              label="Vacant & Maintenance"
              value={`${formatCount(data.occupancy_overview.vacant_units)} / ${formatCount(data.occupancy_overview.maintenance_units)}`}
              subtext={`${formatCount(data.occupancy_overview.active_floors)} of ${formatCount(data.occupancy_overview.total_floors)} floors active`}
              icon={<Layers className="w-4 h-4 text-gray-500" />}
            />
            <KpiCard
              label="Area Occupancy (sq.ft.)"
              value={`${data.occupancy_overview.area_occupancy_rate_pct}%`}
              subtext={`Occupied: ${data.occupancy_overview.occupied_area_sqft} · Vacant: ${data.occupancy_overview.vacant_area_sqft}`}
              tone="green"
              icon={<MapPin className="w-4 h-4 text-green-600" />}
            />
            <KpiCard
              label="Participating Tenants"
              value={`${formatCount(data.lease_pipeline.participating_shops_count)} shops`}
              subtext={`${formatCount(data.lease_pipeline.participating_branches_count)} active branches · ${formatCount(data.lease_pipeline.active_leases_count)} active leases`}
              icon={<Store className="w-4 h-4 text-gray-500" />}
            />
            <KpiCard
              label="Leases Expiring in Window"
              value={formatCount(data.expiring_leases.count)}
              subtext={
                data.lease_pipeline.overdue_active_leases_count > 0
                  ? `${data.lease_pipeline.overdue_active_leases_count} active lease(s) past end date`
                  : `${data.lease_pipeline.requested_leases_count} req · ${data.lease_pipeline.invited_leases_count} invited`
              }
              tone={
                data.expiring_leases.count > 0 || data.lease_pipeline.overdue_active_leases_count > 0
                  ? 'amber'
                  : 'default'
              }
              icon={<CalendarClock className="w-4 h-4 text-amber-600" />}
            />
          </div>

          {/* Lease Pipeline Summary */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-2.5">
            <h5 className="text-sm font-bold text-gray-900">Lease Pipeline Summary</h5>
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs">
              {[
                { label: 'Active', val: data.lease_pipeline.active_leases_count, cls: 'bg-green-50 border-green-200 text-green-800' },
                { label: 'Requested', val: data.lease_pipeline.requested_leases_count, cls: 'bg-blue-50 border-blue-200 text-blue-800' },
                { label: 'Invited', val: data.lease_pipeline.invited_leases_count, cls: 'bg-amber-50 border-amber-200 text-amber-800' },
                { label: 'Expired', val: data.lease_pipeline.expired_leases_count, cls: 'bg-gray-50 border-gray-200 text-gray-700' },
                { label: 'Terminated', val: data.lease_pipeline.terminated_leases_count, cls: 'bg-gray-50 border-gray-200 text-gray-700' },
                { label: 'Cancelled', val: data.lease_pipeline.cancelled_leases_count, cls: 'bg-gray-50 border-gray-200 text-gray-700' },
                { label: 'Rejected', val: data.lease_pipeline.rejected_leases_count, cls: 'bg-red-50 border-red-200 text-red-800' },
              ].map((st) => (
                <div key={st.label} className={`border rounded-lg p-2.5 ${st.cls}`}>
                  <div className="text-[11px] opacity-80">{st.label}</div>
                  <div className="text-base font-bold">{formatCount(st.val)}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Floor & Zone Breakdown */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* By Floor */}
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
              <h5 className="text-sm font-bold text-gray-900">Occupancy by Floor</h5>
              {data.floor_breakdown.length === 0 ? (
                <p className="text-xs text-gray-500 py-5 text-center">No floors configured yet.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full text-xs divide-y divide-gray-200">
                    <thead className="bg-gray-50 text-gray-600">
                      <tr>
                        <th className="px-2.5 py-2 text-left">Floor</th>
                        <th className="px-2.5 py-2 text-right">Occupied / Total</th>
                        <th className="px-2.5 py-2 text-right">Vacant</th>
                        <th className="px-2.5 py-2 text-right">Area (Occ / Total sq.ft.)</th>
                        <th className="px-2.5 py-2 text-right">Rate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {data.floor_breakdown.map((fl) => (
                        <tr key={fl.floor_id}>
                          <td className="px-2.5 py-2 font-medium text-gray-900">
                            {fl.floor_code} — {fl.floor_name}
                          </td>
                          <td className="px-2.5 py-2 text-right">
                            {fl.occupied_units} / {fl.total_units}
                          </td>
                          <td className="px-2.5 py-2 text-right">{fl.vacant_units}</td>
                          <td className="px-2.5 py-2 text-right font-mono">
                            {fl.occupied_area_sqft} / {fl.total_area_sqft}
                          </td>
                          <td className="px-2.5 py-2 text-right font-bold text-brand-700">
                            {fl.occupancy_rate_pct}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* By Zone */}
            <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
              <h5 className="text-sm font-bold text-gray-900">Occupancy by Zone</h5>
              {data.zone_breakdown.length === 0 ? (
                <p className="text-xs text-gray-500 py-5 text-center">No units configured yet.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full text-xs divide-y divide-gray-200">
                    <thead className="bg-gray-50 text-gray-600">
                      <tr>
                        <th className="px-2.5 py-2 text-left">Zone</th>
                        <th className="px-2.5 py-2 text-right">Occupied / Total</th>
                        <th className="px-2.5 py-2 text-right">Vacant</th>
                        <th className="px-2.5 py-2 text-right">Area (Occ / Total sq.ft.)</th>
                        <th className="px-2.5 py-2 text-right">Rate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {data.zone_breakdown.map((z) => (
                        <tr key={z.zone_label}>
                          <td className="px-2.5 py-2 font-semibold text-gray-900">{z.zone_label}</td>
                          <td className="px-2.5 py-2 text-right">
                            {z.occupied_units} / {z.total_units}
                          </td>
                          <td className="px-2.5 py-2 text-right">{z.vacant_units}</td>
                          <td className="px-2.5 py-2 text-right font-mono">
                            {z.occupied_area_sqft} / {z.total_area_sqft}
                          </td>
                          <td className="px-2.5 py-2 text-right font-bold text-brand-700">
                            {z.occupancy_rate_pct}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          {/* Expiring Leases Table */}
          <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-3">
            <h5 className="text-sm font-bold text-gray-900">
              Active Leases Expiring Within Window ({data.expiring_leases.count})
            </h5>
            {data.expiring_leases.items.length === 0 ? (
              <div className="py-5 text-center text-xs text-gray-500">
                No active leases expiring between {data.expiring_window.date_from} and {data.expiring_window.date_to}.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-3 py-2 text-left">Lease #</th>
                      <th className="px-3 py-2 text-left">Unit / Floor / Zone</th>
                      <th className="px-3 py-2 text-left">Tenant Shop &amp; Branch</th>
                      <th className="px-3 py-2 text-left">Start Date</th>
                      <th className="px-3 py-2 text-left">End Date</th>
                      <th className="px-3 py-2 text-right">Days Remaining</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {data.expiring_leases.items.map((lease) => (
                      <tr key={lease.lease_id}>
                        <td className="px-3 py-2 font-mono font-semibold text-gray-900">
                          {lease.lease_number}
                        </td>
                        <td className="px-3 py-2">
                          {lease.unit_number} · {lease.floor_code} ({lease.zone_label})
                        </td>
                        <td className="px-3 py-2">
                          <span className="font-medium text-gray-900">{lease.shop_name}</span>{' '}
                          <span className="text-gray-500">({lease.branch_code})</span>
                        </td>
                        <td className="px-3 py-2">{lease.start_date || '—'}</td>
                        <td className="px-3 py-2 font-semibold">{lease.end_date}</td>
                        <td className="px-3 py-2 text-right">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                              lease.days_remaining <= 14
                                ? 'bg-red-50 text-red-700 border-red-200'
                                : 'bg-amber-50 text-amber-800 border-amber-200'
                            }`}
                          >
                            {lease.days_remaining}d
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
