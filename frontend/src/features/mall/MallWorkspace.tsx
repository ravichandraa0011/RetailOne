import React, { useCallback, useEffect, useState } from 'react';
import {
  Building2,
  CheckCircle2,
  FileText,
  Layers,
  Plus,
  RefreshCw,
  ShieldAlert,
  Users,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { useAuthStore } from '../auth/useAuthStore';
import { PaginatedResponse } from '../marketplace/types';
import { OrganizationMember } from '../shops/types';
import { MallAnalyticsDashboard } from '../analytics/MallAnalyticsDashboard';
import { MallNavIntent } from '../notifications/types';
import {
  Mall,
  MallFloor,
  MallLease,
  MallMembership,
  MallMembershipStatus,
  MallRole,
  MallStatus,
  MallSummary,
  MallUnit,
} from './types';

interface MallWorkspaceProps {
  navIntent?: MallNavIntent | null;
  onConsumeNavIntent?: () => void;
}

const makeIdempotencyKey = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `mall-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

export const MallWorkspace: React.FC<MallWorkspaceProps> = ({
  navIntent = null,
  onConsumeNavIntent,
}) => {
  const { user, activeOrganization } = useAuthStore();
  const [malls, setMalls] = useState<Mall[]>([]);
  const [mallsLoadedOrgId, setMallsLoadedOrgId] = useState<string | null>(null);
  const [activeMall, setActiveMall] = useState<Mall | null>(null);
  const [activeTab, setActiveTab] = useState<'overview' | 'analytics' | 'topology' | 'leases' | 'members'>('overview');

  const [summary, setSummary] = useState<MallSummary | null>(null);
  const [floors, setFloors] = useState<MallFloor[]>([]);
  const [units, setUnits] = useState<MallUnit[]>([]);
  const [leases, setLeases] = useState<MallLease[]>([]);
  const [members, setMembers] = useState<MallMembership[]>([]);
  const [orgMembers, setOrgMembers] = useState<OrganizationMember[]>([]);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create Mall form
  const [showCreateMall, setShowCreateMall] = useState(false);
  const [newMallName, setNewMallName] = useState('');
  const [newMallCode, setNewMallCode] = useState('');
  const [newMallCity, setNewMallCity] = useState('');
  const [newMallAddress, setNewMallAddress] = useState('');

  // Edit Mall form
  const [editName, setEditName] = useState('');
  const [editCity, setEditCity] = useState('');
  const [editHours, setEditHours] = useState('');
  const [editPublicDir, setEditPublicDir] = useState(true);
  const [editStatus, setEditStatus] = useState<MallStatus>('PENDING_SETUP');

  // Add Floor form
  const [floorCode, setFloorCode] = useState('');
  const [floorName, setFloorName] = useState('');
  const [floorOrder, setFloorOrder] = useState('0');

  // Add Unit form
  const [unitFloorId, setUnitFloorId] = useState('');
  const [unitNumber, setUnitNumber] = useState('');
  const [unitZone, setUnitZone] = useState('');
  const [unitArea, setUnitArea] = useState('');

  // Invite Lease form
  const [inviteUnitId, setInviteUnitId] = useState('');
  const [inviteShopId, setInviteShopId] = useState('');
  const [inviteBranchId, setInviteBranchId] = useState('');
  const [inviteNotes, setInviteNotes] = useState('');

  // Add Mall Member form
  const [targetOrgMemId, setTargetOrgMemId] = useState('');
  const [targetMallRole, setTargetMallRole] = useState<MallRole>('MALL_STAFF');

  const orgId = activeOrganization?.organization_id;
  const isOrgAdminTier = activeOrganization?.role === 'OWNER' || activeOrganization?.role === 'ADMIN';

  const loadMalls = useCallback(async () => {
    if (!orgId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<PaginatedResponse<Mall>>('/api/v1/malls/', {
        headers: { 'X-Organization-ID': orgId },
      });
      const rows = res.data.results || [];
      setMalls(rows);
      setActiveMall((prev) => (prev && rows.find((m) => m.id === prev.id)) || rows[0] || null);
      setMallsLoadedOrgId(orgId);
    } catch (err) {
      setError(extractErr(err, 'Failed to load malls for this organization.'));
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  const loadMallDetails = useCallback(async () => {
    if (!activeMall) {
      setSummary(null);
      setFloors([]);
      setUnits([]);
      setLeases([]);
      setMembers([]);
      setOrgMembers([]);
      setUnitFloorId('');
      setInviteUnitId('');
      setTargetOrgMemId('');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [sumRes, flRes, unRes, lsRes, memRes] = await Promise.all([
        apiClient.get<MallSummary>(`/api/v1/malls/${activeMall.id}/summary/`),
        apiClient.get<PaginatedResponse<MallFloor>>(`/api/v1/malls/${activeMall.id}/floors/`),
        apiClient.get<PaginatedResponse<MallUnit>>(`/api/v1/malls/${activeMall.id}/units/`),
        apiClient.get<PaginatedResponse<MallLease>>(`/api/v1/malls/${activeMall.id}/leases/`),
        apiClient.get<PaginatedResponse<MallMembership>>(`/api/v1/malls/${activeMall.id}/members/`),
      ]);
      setSummary(sumRes.data);
      const flRows = flRes.data.results || [];
      setFloors(flRows);
      setUnitFloorId((prev) => (prev && flRows.some((f) => f.id === prev) ? prev : flRows[0]?.id || ''));

      const unRows = unRes.data.results || [];
      setUnits(unRows);
      const firstVacant = unRows.find((u) => u.status === 'VACANT');
      setInviteUnitId((prev) =>
        prev && unRows.some((u) => u.id === prev && u.status === 'VACANT') ? prev : firstVacant?.id || ''
      );

      setLeases(lsRes.data.results || []);
      setMembers(memRes.data.results || []);

      setEditName(activeMall.name);
      setEditCity(activeMall.city || '');
      setEditHours(activeMall.operating_hours || '');
      setEditPublicDir(activeMall.is_public_directory_enabled);
      setEditStatus(activeMall.status);

      if (orgId) {
        apiClient
          .get<OrganizationMember[]>(`/api/v1/organizations/${orgId}/members/`)
          .then((r) => setOrgMembers(Array.isArray(r.data) ? r.data : []))
          .catch(() => {});
      }
    } catch (err) {
      setError(extractErr(err, 'Failed to load mall workspace details.'));
    } finally {
      setLoading(false);
    }
  }, [activeMall, orgId]);

  useEffect(() => {
    loadMalls();
  }, [loadMalls]);

  useEffect(() => {
    loadMallDetails();
  }, [loadMallDetails]);

  useEffect(() => {
    if (!navIntent || loading || !orgId || mallsLoadedOrgId !== orgId) return;
    if (navIntent.organizationId && navIntent.organizationId !== orgId) return;
    if (navIntent.mallId) {
      const matched = malls.find((m) => m.id === navIntent.mallId);
      if (matched && activeMall?.id !== matched.id) {
        setActiveMall(matched);
      }
    }
    setActiveTab(navIntent.tab);
    onConsumeNavIntent?.();
  }, [
    navIntent,
    loading,
    orgId,
    mallsLoadedOrgId,
    malls,
    activeMall,
    setActiveMall,
    onConsumeNavIntent,
  ]);

  const myMembership = members.find((m) => m.email === user?.email && m.status === 'ACTIVE');
  const canManageMallConfig =
    activeMall?.status !== 'SUSPENDED' &&
    (isOrgAdminTier || myMembership?.role === 'MALL_ADMIN');
  const canManageLeasing =
    activeMall?.status === 'ACTIVE' &&
    (canManageMallConfig || myMembership?.role === 'LEASING_MANAGER');
  const canMutateTopology = activeMall?.status === 'ACTIVE' && canManageMallConfig;

  const handleCreateMall = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!orgId || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<Mall>('/api/v1/malls/', {
        organization_id: orgId,
        name: newMallName.trim(),
        code: newMallCode.trim().toUpperCase(),
        city: newMallCity.trim(),
        address_line1: newMallAddress.trim(),
        status: 'ACTIVE',
      });
      setNewMallName('');
      setNewMallCode('');
      setNewMallCity('');
      setNewMallAddress('');
      setShowCreateMall(false);
      setNotice(`Mall "${res.data.name}" created.`);
      await loadMalls();
      setActiveMall(res.data);
    } catch (err) {
      setError(extractErr(err, 'Could not create mall.'));
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateMall = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.patch<Mall>(`/api/v1/malls/${activeMall.id}/`, {
        name: editName.trim(),
        city: editCity.trim(),
        operating_hours: editHours.trim(),
        is_public_directory_enabled: editPublicDir,
        status: editStatus,
      });
      setActiveMall(res.data);
      setMalls((prev) => prev.map((m) => (m.id === res.data.id ? res.data : m)));
      setNotice('Mall configuration updated.');
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to update mall settings.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateFloor = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(`/api/v1/malls/${activeMall.id}/floors/`, {
        code: floorCode.trim().toUpperCase(),
        name: floorName.trim(),
        level_order: Number(floorOrder) || 0,
      });
      setFloorCode('');
      setFloorName('');
      setNotice('Floor added.');
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to create floor.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateUnit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(`/api/v1/malls/${activeMall.id}/units/`, {
        floor_id: unitFloorId,
        unit_number: unitNumber.trim().toUpperCase(),
        zone_label: unitZone.trim(),
        area_sqft: unitArea.trim() ? unitArea.trim() : null,
      });
      setUnitNumber('');
      setUnitZone('');
      setUnitArea('');
      setNotice('Mall unit added.');
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to create unit.'));
    } finally {
      setBusy(false);
    }
  };

  const handleInviteLease = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.post<MallLease>(
        `/api/v1/malls/${activeMall.id}/leases/invite/`,
        {
          unit_id: inviteUnitId,
          shop_id: inviteShopId.trim(),
          branch_id: inviteBranchId.trim(),
          notes: inviteNotes.trim(),
        },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setInviteShopId('');
      setInviteBranchId('');
      setInviteNotes('');
      setNotice(`Invitation ${res.data.lease_number} sent cleanly.`);
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to send lease invitation.'));
    } finally {
      setBusy(false);
    }
  };

  const handleLeaseAction = async (leaseId: string, action: 'approve' | 'reject' | 'terminate') => {
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(
        `/api/v1/malls/${activeMall.id}/leases/${leaseId}/${action}/`,
        action === 'approve' ? {} : { reason: `${action} by mall operator` },
        { headers: { 'Idempotency-Key': makeIdempotencyKey() } }
      );
      setNotice(`Lease ${action} completed.`);
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, `Failed to ${action} lease.`));
    } finally {
      setBusy(false);
    }
  };

  const handleAddMember = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeMall || !targetOrgMemId || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(`/api/v1/malls/${activeMall.id}/members/`, {
        organization_membership_id: targetOrgMemId,
        role: targetMallRole,
      });
      setTargetOrgMemId('');
      setNotice('Mall member added.');
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to assign mall member.'));
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateMember = async (memberId: string, payload: { role?: MallRole; status?: MallMembershipStatus }) => {
    if (!activeMall || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.patch(`/api/v1/malls/${activeMall.id}/members/${memberId}/`, payload);
      setNotice('Mall member updated.');
      await loadMallDetails();
    } catch (err) {
      setError(extractErr(err, 'Failed to update mall member.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="bg-white border border-gray-200 rounded-xl p-5 flex flex-wrap items-center justify-between gap-4 shadow-sm">
        <div className="flex items-center gap-3">
          <Building2 className="w-6 h-6 text-brand-600" />
          <div>
            <h2 className="text-lg font-bold text-gray-900">Mall Ecosystem & Occupancy Console</h2>
            <p className="text-xs text-gray-500">
              Strict ADR 04 Isolation · Manage malls, floors, units, leases, and mall operators without accessing shop SaaS internals.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={activeMall?.id || ''}
            onChange={(e) => setActiveMall(malls.find((m) => m.id === e.target.value) || null)}
            className="px-3 py-1.5 border border-gray-300 rounded-lg text-sm bg-white"
          >
            <option value="">Select Mall ({malls.length})</option>
            {malls.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name} ({m.code}) — {m.status}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={loadMalls}
            disabled={loading}
            className="p-2 border border-gray-200 rounded-lg hover:bg-gray-50 text-gray-600"
            title="Refresh malls"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>

          {isOrgAdminTier && (
            <button
              type="button"
              onClick={() => setShowCreateMall((v) => !v)}
              className="inline-flex items-center px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-sm font-medium rounded-lg"
            >
              <Plus className="w-4 h-4 mr-1" /> New Mall
            </button>
          )}
        </div>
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

      {showCreateMall && isOrgAdminTier && (
        <form onSubmit={handleCreateMall} className="bg-white border border-gray-200 rounded-xl p-5 grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">Mall Name</label>
            <input
              type="text"
              required
              value={newMallName}
              onChange={(e) => setNewMallName(e.target.value)}
              placeholder="Phoenix Galleria"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">Code</label>
            <input
              type="text"
              required
              value={newMallCode}
              onChange={(e) => setNewMallCode(e.target.value)}
              placeholder="PHX1"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">City</label>
            <input
              type="text"
              value={newMallCity}
              onChange={(e) => setNewMallCity(e.target.value)}
              placeholder="Bengaluru"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
            />
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={newMallAddress}
              onChange={(e) => setNewMallAddress(e.target.value)}
              placeholder="Address"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
            />
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-2 bg-gray-900 hover:bg-gray-800 text-white text-sm font-medium rounded-lg disabled:opacity-50"
            >
              Create
            </button>
          </div>
        </form>
      )}

      {!activeMall ? (
        <div className="p-10 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
          {loading ? 'Loading malls...' : 'No malls found for this organization.'}
        </div>
      ) : (
        <div className="r1-surface p-5 sm:p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-stone-200/80 pb-4">
            <div>
              <h3 className="text-base font-bold text-ink-900">
                {activeMall.name} <span className="font-mono text-xs text-ink-500">({activeMall.code})</span>
              </h3>
              <p className="text-xs text-ink-500 mt-0.5">
                Slug: <span className="font-mono">{activeMall.slug}</span> · Status: <strong className="text-ink-700">{activeMall.status}</strong>
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5 bg-stone-100/90 p-1 rounded-xl border border-stone-200/80">
              {(['overview', 'analytics', 'topology', 'leases', 'members'] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setActiveTab(tab)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-lg capitalize transition-all ${
                    activeTab === tab ? 'bg-white text-ink-900 shadow-card' : 'text-ink-500 hover:text-ink-900'
                  }`}
                >
                  {tab === 'topology' ? 'Floors & Units' : tab}
                </button>
              ))}
            </div>
          </div>

          {/* OVERVIEW & SUMMARY */}
          {activeTab === 'overview' && (
            <div className="space-y-5 r1-enter">
              {summary && (
                <div className="grid grid-cols-2 md:grid-cols-5 gap-3 r1-tabular">
                  <div className="p-3.5 bg-stone-50 border border-stone-200 rounded-xl">
                    <div className="text-xs font-medium text-ink-500">Total Units</div>
                    <div className="text-xl font-bold text-ink-900 mt-1">{summary.total_units}</div>
                  </div>
                  <div className="p-3.5 bg-emerald-50/70 border border-emerald-200 rounded-xl">
                    <div className="text-xs font-medium text-emerald-700">Occupied</div>
                    <div className="text-xl font-bold text-emerald-900 mt-1">{summary.occupied_units}</div>
                  </div>
                  <div className="p-3.5 bg-sky-50/70 border border-sky-200 rounded-xl">
                    <div className="text-xs font-medium text-sky-700">Vacant</div>
                    <div className="text-xl font-bold text-sky-900 mt-1">{summary.vacant_units}</div>
                  </div>
                  <div className="p-3.5 bg-brand-50/70 border border-brand-200 rounded-xl">
                    <div className="text-xs font-medium text-brand-700">Occupancy Rate</div>
                    <div className="text-xl font-bold text-brand-900 mt-1">{summary.occupancy_rate_pct}%</div>
                  </div>
                  <div className="p-3.5 bg-amber-50/70 border border-amber-200 rounded-xl">
                    <div className="text-xs font-medium text-amber-800">Pending (Req/Inv)</div>
                    <div className="text-xl font-bold text-amber-950 mt-1">
                      {summary.pending_requests_count} / {summary.pending_invites_count}
                    </div>
                  </div>
                </div>
              )}

              <form onSubmit={handleUpdateMall} className="grid grid-cols-1 md:grid-cols-4 gap-3 border-t border-gray-100 pt-4 text-xs">
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Mall Name</label>
                  <input
                    type="text"
                    disabled={!canManageMallConfig || busy}
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">City</label>
                  <input
                    type="text"
                    disabled={!canManageMallConfig || busy}
                    value={editCity}
                    onChange={(e) => setEditCity(e.target.value)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Operating Hours</label>
                  <input
                    type="text"
                    disabled={!canManageMallConfig || busy}
                    value={editHours}
                    onChange={(e) => setEditHours(e.target.value)}
                    placeholder="10:00 AM - 10:00 PM"
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Status</label>
                  <select
                    disabled={!canManageMallConfig || busy}
                    value={editStatus}
                    onChange={(e) => setEditStatus(e.target.value as MallStatus)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                  >
                    <option value="PENDING_SETUP">PENDING_SETUP</option>
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="INACTIVE">INACTIVE</option>
                  </select>
                </div>
                <div className="md:col-span-4 flex flex-wrap items-center justify-between gap-2 pt-2">
                  <label className="inline-flex items-center space-x-2 text-gray-700">
                    <input
                      type="checkbox"
                      disabled={!canManageMallConfig || busy}
                      checked={editPublicDir}
                      onChange={(e) => setEditPublicDir(e.target.checked)}
                    />
                    <span>Visible in Public Consumer Mall Directory</span>
                  </label>
                  {canManageMallConfig && (
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-4 py-2 bg-gray-900 hover:bg-gray-800 text-white rounded-lg font-medium disabled:opacity-50"
                    >
                      Save Mall Settings
                    </button>
                  )}
                </div>
              </form>
            </div>
          )}

          {/* ANALYTICS */}
          {activeTab === 'analytics' && <MallAnalyticsDashboard key={activeMall.id} mall={activeMall} />}

          {/* FLOORS & UNITS */}
          {activeTab === 'topology' && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="space-y-3">
                <h4 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                  <Layers className="w-4 h-4 text-brand-600" /> Floors ({floors.length})
                </h4>
                {canMutateTopology && (
                  <form onSubmit={handleCreateFloor} className="grid grid-cols-4 gap-2 text-xs">
                    <input
                      type="text"
                      required
                      value={floorCode}
                      onChange={(e) => setFloorCode(e.target.value)}
                      placeholder="Code (e.g. G)"
                      className="px-2 py-1.5 border border-gray-300 rounded"
                    />
                    <input
                      type="text"
                      required
                      value={floorName}
                      onChange={(e) => setFloorName(e.target.value)}
                      placeholder="Floor Name"
                      className="px-2 py-1.5 border border-gray-300 rounded col-span-2"
                    />
                    <div className="flex gap-1">
                      <input
                        type="number"
                        value={floorOrder}
                        onChange={(e) => setFloorOrder(e.target.value)}
                        className="w-14 px-2 py-1.5 border border-gray-300 rounded"
                        title="Level Order"
                      />
                      <button
                        type="submit"
                        disabled={busy}
                        className="px-2.5 py-1.5 bg-brand-600 text-white rounded font-medium disabled:opacity-50"
                      >
                        Add
                      </button>
                    </div>
                  </form>
                )}
                <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg text-xs">
                  {floors.length === 0 ? (
                    <div className="p-4 text-gray-500">No floors configured yet.</div>
                  ) : (
                    floors.map((fl) => (
                      <div key={fl.id} className="px-3 py-2 flex justify-between items-center">
                        <div>
                          <span className="font-mono font-bold mr-2">{fl.code}</span>
                          <span>{fl.name}</span>
                        </div>
                        <span className="text-gray-500">Order: {fl.level_order}</span>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="space-y-3">
                <h4 className="text-sm font-bold text-gray-900">Retail Units ({units.length})</h4>
                {canMutateTopology && (
                  <form onSubmit={handleCreateUnit} className="grid grid-cols-5 gap-2 text-xs">
                    <select
                      required
                      value={unitFloorId}
                      onChange={(e) => setUnitFloorId(e.target.value)}
                      className="px-2 py-1.5 border border-gray-300 rounded bg-white"
                    >
                      <option value="">Floor</option>
                      {floors.map((fl) => (
                        <option key={fl.id} value={fl.id}>
                          {fl.code}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      required
                      value={unitNumber}
                      onChange={(e) => setUnitNumber(e.target.value)}
                      placeholder="Unit # (G-101)"
                      className="px-2 py-1.5 border border-gray-300 rounded"
                    />
                    <input
                      type="text"
                      value={unitZone}
                      onChange={(e) => setUnitZone(e.target.value)}
                      placeholder="Zone (Atrium)"
                      className="px-2 py-1.5 border border-gray-300 rounded"
                    />
                    <input
                      type="text"
                      value={unitArea}
                      onChange={(e) => setUnitArea(e.target.value)}
                      placeholder="Sqft"
                      className="px-2 py-1.5 border border-gray-300 rounded"
                    />
                    <button
                      type="submit"
                      disabled={busy || !unitFloorId}
                      className="px-2.5 py-1.5 bg-brand-600 text-white rounded font-medium disabled:opacity-50"
                    >
                      Add Unit
                    </button>
                  </form>
                )}
                <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg text-xs max-h-72 overflow-y-auto">
                  {units.length === 0 ? (
                    <div className="p-4 text-gray-500">No units added yet.</div>
                  ) : (
                    units.map((u) => (
                      <div key={u.id} className="px-3 py-2 flex justify-between items-center">
                        <div>
                          <span className="font-mono font-bold mr-1.5">{u.unit_number}</span>
                          <span className="text-gray-500">
                            (Floor {u.floor_code}
                            {u.area_sqft ? ` · ${u.area_sqft} sqft` : ''})
                          </span>
                          <div className="text-[10px] font-mono text-gray-400">Unit ID: {u.id}</div>
                        </div>
                        <span
                          className={`px-2 py-0.5 rounded-full font-semibold ${
                            u.status === 'OCCUPIED'
                              ? 'bg-green-50 text-green-700'
                              : u.status === 'VACANT'
                              ? 'bg-blue-50 text-blue-700'
                              : 'bg-gray-100 text-gray-600'
                          }`}
                        >
                          {u.status}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {/* LEASES */}
          {activeTab === 'leases' && (
            <div className="space-y-4">
              {canManageLeasing && (
                <form onSubmit={handleInviteLease} className="p-3 bg-gray-50 border border-gray-200 rounded-lg grid grid-cols-1 md:grid-cols-5 gap-2 items-end text-xs">
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Vacant Unit</label>
                    <select
                      required
                      value={inviteUnitId}
                      onChange={(e) => setInviteUnitId(e.target.value)}
                      className="w-full px-2 py-1.5 border border-gray-300 rounded bg-white"
                    >
                      <option value="">Select Vacant Unit</option>
                      {units
                        .filter((u) => u.status === 'VACANT')
                        .map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.floor_code} / {u.unit_number}
                          </option>
                        ))}
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Shop UUID</label>
                    <input
                      type="text"
                      required
                      value={inviteShopId}
                      onChange={(e) => setInviteShopId(e.target.value)}
                      placeholder="Target Shop UUID"
                      className="w-full px-2 py-1.5 border border-gray-300 rounded font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Branch UUID</label>
                    <input
                      type="text"
                      required
                      value={inviteBranchId}
                      onChange={(e) => setInviteBranchId(e.target.value)}
                      placeholder="Target Branch UUID"
                      className="w-full px-2 py-1.5 border border-gray-300 rounded font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Notes</label>
                    <input
                      type="text"
                      value={inviteNotes}
                      onChange={(e) => setInviteNotes(e.target.value)}
                      placeholder="Optional lease note"
                      className="w-full px-2 py-1.5 border border-gray-300 rounded"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={busy || !inviteUnitId}
                    className="px-3 py-2 bg-brand-600 hover:bg-brand-700 text-white font-semibold rounded disabled:opacity-50"
                  >
                    Invite Shop Branch
                  </button>
                </form>
              )}

              <h4 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                <FileText className="w-4 h-4 text-brand-600" /> Mall Leases ({leases.length})
              </h4>

              {leases.length === 0 ? (
                <div className="text-xs text-gray-500 py-4">No leases or occupancy requests recorded yet.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full text-xs divide-y divide-gray-200">
                    <thead className="bg-gray-50 text-gray-600">
                      <tr>
                        <th className="px-3 py-2 text-left">Lease #</th>
                        <th className="px-3 py-2 text-left">Unit</th>
                        <th className="px-3 py-2 text-left">Tenant Shop / Branch</th>
                        <th className="px-3 py-2 text-left">Status</th>
                        <th className="px-3 py-2 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {leases.map((ls) => (
                        <tr key={ls.id}>
                          <td className="px-3 py-2 font-mono font-semibold">{ls.lease_number}</td>
                          <td className="px-3 py-2">
                            {ls.floor_code} / <span className="font-mono font-bold">{ls.unit_number}</span>
                          </td>
                          <td className="px-3 py-2">
                            {ls.shop_name} ({ls.branch_name})
                          </td>
                          <td className="px-3 py-2 font-semibold">{ls.status}</td>
                          <td className="px-3 py-2 text-right space-x-2">
                            {canManageLeasing && ls.status === 'REQUESTED' && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => handleLeaseAction(ls.id, 'approve')}
                                className="px-2 py-1 bg-green-600 text-white rounded font-medium disabled:opacity-50"
                              >
                                Approve
                              </button>
                            )}
                            {canManageLeasing && (ls.status === 'REQUESTED' || ls.status === 'INVITED') && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => handleLeaseAction(ls.id, 'reject')}
                                className="px-2 py-1 border border-red-200 text-red-600 rounded font-medium disabled:opacity-50"
                              >
                                {ls.status === 'REQUESTED' ? 'Reject' : 'Cancel Invite'}
                              </button>
                            )}
                            {canManageLeasing && ls.status === 'ACTIVE' && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => handleLeaseAction(ls.id, 'terminate')}
                                className="px-2 py-1 border border-red-300 text-red-700 rounded font-medium disabled:opacity-50"
                              >
                                Terminate
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* MEMBERSHIPS */}
          {activeTab === 'members' && (
            <div className="space-y-4">
              {canManageMallConfig && (
                <form onSubmit={handleAddMember} className="p-3 bg-gray-50 border border-gray-200 rounded-lg grid grid-cols-1 md:grid-cols-3 gap-2 items-end text-xs">
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Organization Member</label>
                    <select
                      required
                      value={targetOrgMemId}
                      onChange={(e) => setTargetOrgMemId(e.target.value)}
                      className="w-full px-2 py-1.5 border border-gray-300 rounded bg-white"
                    >
                      <option value="">Select Member</option>
                      {orgMembers
                        .filter((om) => om.status === 'ACTIVE')
                        .map((om) => (
                          <option key={om.id} value={om.id}>
                            {om.user.email} ({om.role})
                          </option>
                        ))}
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-gray-700 mb-1">Mall Role</label>
                    <select
                      value={targetMallRole}
                      onChange={(e) => setTargetMallRole(e.target.value as MallRole)}
                      className="w-full px-2 py-1.5 border border-gray-300 rounded bg-white"
                    >
                      <option value="MALL_ADMIN">MALL_ADMIN</option>
                      <option value="LEASING_MANAGER">LEASING_MANAGER</option>
                      <option value="MALL_STAFF">MALL_STAFF</option>
                      <option value="MALL_VIEWER">MALL_VIEWER</option>
                    </select>
                  </div>
                  <button
                    type="submit"
                    disabled={busy || !targetOrgMemId}
                    className="px-3 py-2 bg-brand-600 hover:bg-brand-700 text-white font-semibold rounded disabled:opacity-50"
                  >
                    Assign Member
                  </button>
                </form>
              )}

              <h4 className="text-sm font-bold text-gray-900 flex items-center gap-1.5">
                <Users className="w-4 h-4 text-brand-600" /> Mall Team ({members.length})
              </h4>
              <div className="overflow-x-auto">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-3 py-2 text-left">Email</th>
                      <th className="px-3 py-2 text-left">Org Role</th>
                      <th className="px-3 py-2 text-left">Mall Role</th>
                      <th className="px-3 py-2 text-left">Status</th>
                      {canManageMallConfig && <th className="px-3 py-2 text-right">Actions</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {members.map((m) => (
                      <tr key={m.id}>
                        <td className="px-3 py-2 font-medium">{m.email}</td>
                        <td className="px-3 py-2">{m.organization_role}</td>
                        <td className="px-3 py-2 font-semibold">{m.role}</td>
                        <td className="px-3 py-2">{m.status}</td>
                        {canManageMallConfig && (
                          <td className="px-3 py-2 text-right space-x-2">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                handleUpdateMember(m.id, {
                                  status: m.status === 'ACTIVE' ? 'SUSPENDED' : 'ACTIVE',
                                })
                              }
                              className="px-2 py-0.5 border border-gray-300 rounded hover:bg-gray-50"
                            >
                              {m.status === 'ACTIVE' ? 'Suspend' : 'Reactivate'}
                            </button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
