import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BarChart3,
  Building2,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CreditCard,
  FileCheck2,
  History,
  Layers,
  Loader2,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Store,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { User } from '../auth/types';
import { useAuthStore } from '../auth/useAuthStore';
import { PaginatedResponse } from '../marketplace/types';
import { GovernanceConfirmDialog } from './GovernanceConfirmDialog';
import { PlatformAnalyticsDashboard } from '../analytics/PlatformAnalyticsDashboard';
import {
  PlatformAuditLog,
  PlatformHealthSummary,
  PlatformMall,
  PlatformMerchantKYC,
  PlatformOrganization,
  PlatformShop,
  SellerKYCStatus,
  SubscriptionPlan,
  SubscriptionStatus,
  OrganizationSubscription,
} from './types';

type PlatformTab =
  | 'overview'
  | 'analytics'
  | 'organizations'
  | 'shops'
  | 'malls'
  | 'kyc'
  | 'plans'
  | 'subscriptions'
  | 'audit';

const STATUS_BADGE: Record<string, string> = {
  ACTIVE: 'bg-green-50 text-green-700 border-green-200',
  TRIALING: 'bg-blue-50 text-blue-700 border-blue-200',
  PENDING_SETUP: 'bg-amber-50 text-amber-800 border-amber-200',
  PENDING_KYC: 'bg-amber-50 text-amber-800 border-amber-200',
  NEEDS_CLARIFICATION: 'bg-amber-50 text-amber-800 border-amber-200',
  PAST_DUE: 'bg-amber-50 text-amber-800 border-amber-200',
  INACTIVE: 'bg-gray-100 text-gray-600 border-gray-300',
  EXPIRED: 'bg-gray-100 text-gray-600 border-gray-300',
  CANCELLED: 'bg-gray-100 text-gray-600 border-gray-300',
  NOT_STARTED: 'bg-gray-100 text-gray-600 border-gray-300',
  SUSPENDED: 'bg-red-50 text-red-700 border-red-200',
};

const ALLOWED_SUB_TRANSITIONS: Record<SubscriptionStatus, SubscriptionStatus[]> = {
  TRIALING: ['ACTIVE', 'PAST_DUE', 'SUSPENDED', 'EXPIRED', 'CANCELLED'],
  ACTIVE: ['PAST_DUE', 'SUSPENDED', 'EXPIRED', 'CANCELLED'],
  PAST_DUE: ['ACTIVE', 'SUSPENDED', 'EXPIRED', 'CANCELLED'],
  SUSPENDED: ['ACTIVE', 'EXPIRED', 'CANCELLED'],
  EXPIRED: [],
  CANCELLED: [],
};

const REDACTED_KEYS = new Set(['password', 'token', 'access', 'refresh', 'secret', 'pin', 'cvv']);

const formatSafeState = (state: Record<string, unknown> | undefined): string => {
  if (!state || Object.keys(state).length === 0) return '—';
  const cleaned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(state)) {
    if (!REDACTED_KEYS.has(k.toLowerCase())) {
      cleaned[k] = v;
    }
  }
  return JSON.stringify(cleaned);
};

const extractErr = (err: unknown, fallback: string): string => {
  const resp = (err as { response?: { status?: number; data?: Record<string, unknown> } })?.response;
  const data = resp?.data;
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

const formatQuota = (val: number | null): string => (val === null ? 'Unlimited' : String(val));

interface DialogState {
  title: string;
  description: string;
  confirmLabel: string;
  confirmTone?: 'danger' | 'primary';
  mode:
    | { kind: 'org'; id: string; op: 'suspend' | 'reinstate' }
    | { kind: 'shop'; id: string; op: 'suspend' | 'reinstate' }
    | { kind: 'mall'; id: string; op: 'suspend' | 'reinstate' }
    | { kind: 'kyc'; profile: PlatformMerchantKYC }
    | { kind: 'plan-edit'; plan: SubscriptionPlan }
    | { kind: 'sub-assign'; orgId: string; planId: string; status: 'ACTIVE' | 'TRIALING'; startDate: string; endDate: string; notes: string }
    | { kind: 'sub-transition'; sub: OrganizationSubscription; nextStatus: SubscriptionStatus };
}

export const PlatformAdminWorkspace: React.FC = () => {
  const { user, setUser } = useAuthStore();
  const isPlatformAdmin = user?.platform_role === 'PLATFORM_ADMIN';

  const [tab, setTab] = useState<PlatformTab>('overview');
  const [analyticsRefreshKey, setAnalyticsRefreshKey] = useState(0);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [summary, setSummary] = useState<PlatformHealthSummary | null>(null);
  const [orgs, setOrgs] = useState<PlatformOrganization[]>([]);
  const [orgsCount, setOrgsCount] = useState(0);
  const [orgsPage, setOrgsPage] = useState(1);
  const [orgsQuery, setOrgsQuery] = useState('');

  const [shops, setShops] = useState<PlatformShop[]>([]);
  const [shopsCount, setShopsCount] = useState(0);
  const [shopsPage, setShopsPage] = useState(1);
  const [shopsStatus, setShopsStatus] = useState('');
  const [shopsQuery, setShopsQuery] = useState('');

  const [malls, setMalls] = useState<PlatformMall[]>([]);
  const [mallsCount, setMallsCount] = useState(0);
  const [mallsPage, setMallsPage] = useState(1);
  const [mallsStatus, setMallsStatus] = useState('');
  const [mallsQuery, setMallsQuery] = useState('');

  const [kycRows, setKycRows] = useState<PlatformMerchantKYC[]>([]);
  const [kycCount, setKycCount] = useState(0);
  const [kycPage, setKycPage] = useState(1);
  const [kycFilter, setKycFilter] = useState('');
  const [kycTargetStatus, setKycTargetStatus] = useState<SellerKYCStatus>('ACTIVE');
  const [kycSettlements, setKycSettlements] = useState(false);
  const [kycClientErr, setKycClientErr] = useState<string | null>(null);

  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [plansCount, setPlansCount] = useState(0);
  const [plansPage, setPlansPage] = useState(1);

  const [subs, setSubs] = useState<OrganizationSubscription[]>([]);
  const [subsCount, setSubsCount] = useState(0);
  const [subsPage, setSubsPage] = useState(1);
  const [subsStatusFilter, setSubsStatusFilter] = useState('');

  const [auditLogs, setAuditLogs] = useState<PlatformAuditLog[]>([]);
  const [auditCount, setAuditCount] = useState(0);
  const [auditPage, setAuditPage] = useState(1);
  const [auditTargetFilter, setAuditTargetFilter] = useState('');

  // Create Plan form
  const [showCreatePlan, setShowCreatePlan] = useState(false);
  const [newPlanCode, setNewPlanCode] = useState('');
  const [newPlanName, setNewPlanName] = useState('');
  const [newPlanDesc, setNewPlanDesc] = useState('');
  const [newShopsUnlimited, setNewShopsUnlimited] = useState(false);
  const [newShopsVal, setNewShopsVal] = useState('1');
  const [newBranchesUnlimited, setNewBranchesUnlimited] = useState(false);
  const [newBranchesVal, setNewBranchesVal] = useState('2');
  const [newMallsUnlimited, setNewMallsUnlimited] = useState(false);
  const [newMallsVal, setNewMallsVal] = useState('0');
  const [newPlanActive, setNewPlanActive] = useState(true);
  const [newPlanReason, setNewPlanReason] = useState('');

  // Edit Plan dialog fields
  const [editPlanName, setEditPlanName] = useState('');
  const [editPlanDesc, setEditPlanDesc] = useState('');
  const [editShopsUnlim, setEditShopsUnlim] = useState(false);
  const [editShopsVal, setEditShopsVal] = useState('0');
  const [editBranchesUnlim, setEditBranchesUnlim] = useState(false);
  const [editBranchesVal, setEditBranchesVal] = useState('0');
  const [editMallsUnlim, setEditMallsUnlim] = useState(false);
  const [editMallsVal, setEditMallsVal] = useState('0');
  const [editPlanActive, setEditPlanActive] = useState(true);

  // Assign Subscription form
  const [assignOrgId, setAssignOrgId] = useState('');
  const [assignPlanId, setAssignPlanId] = useState('');
  const [assignStatus, setAssignStatus] = useState<'ACTIVE' | 'TRIALING'>('ACTIVE');
  const [assignStartDate, setAssignStartDate] = useState('');
  const [assignEndDate, setAssignEndDate] = useState('');
  const [assignNotes, setAssignNotes] = useState('');

  // Transition optional end date
  const [transitionEndDate, setTransitionEndDate] = useState('');

  const [dialog, setDialog] = useState<DialogState | null>(null);

  const syncAuthOnForbidden = useCallback(
    async (err: unknown) => {
      const code = (err as { response?: { status?: number } })?.response?.status;
      if (code === 403 || code === 401) {
        try {
          const meRes = await apiClient.get<User>('/api/v1/auth/me/');
          setUser(meRes.data);
        } catch {
          // Ignore follow-up failure
        }
      }
    },
    [setUser]
  );

  const loadSummary = useCallback(async () => {
    const res = await apiClient.get<PlatformHealthSummary>('/api/v1/platform/health-summary/');
    setSummary(res.data);
  }, []);

  const loadOrganizations = useCallback(async (pageNum = orgsPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (orgsQuery.trim()) params.q = orgsQuery.trim();
    const res = await apiClient.get<PaginatedResponse<PlatformOrganization>>('/api/v1/platform/organizations/', {
      params,
    });
    setOrgs(res.data.results || []);
    setOrgsCount(res.data.count || 0);
  }, [orgsPage, orgsQuery]);

  const loadShops = useCallback(async (pageNum = shopsPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (shopsStatus) params.status = shopsStatus;
    if (shopsQuery.trim()) params.q = shopsQuery.trim();
    const res = await apiClient.get<PaginatedResponse<PlatformShop>>('/api/v1/platform/shops/', { params });
    setShops(res.data.results || []);
    setShopsCount(res.data.count || 0);
  }, [shopsPage, shopsStatus, shopsQuery]);

  const loadMalls = useCallback(async (pageNum = mallsPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (mallsStatus) params.status = mallsStatus;
    if (mallsQuery.trim()) params.q = mallsQuery.trim();
    const res = await apiClient.get<PaginatedResponse<PlatformMall>>('/api/v1/platform/malls/', { params });
    setMalls(res.data.results || []);
    setMallsCount(res.data.count || 0);
  }, [mallsPage, mallsStatus, mallsQuery]);

  const loadKyc = useCallback(async (pageNum = kycPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (kycFilter) params.kyc_status = kycFilter;
    const res = await apiClient.get<PaginatedResponse<PlatformMerchantKYC>>('/api/v1/platform/merchant-kyc/', {
      params,
    });
    setKycRows(res.data.results || []);
    setKycCount(res.data.count || 0);
  }, [kycPage, kycFilter]);

  const loadPlans = useCallback(async (pageNum = plansPage) => {
    const res = await apiClient.get<PaginatedResponse<SubscriptionPlan>>('/api/v1/platform/plans/', {
      params: { page: pageNum },
    });
    const rows = res.data.results || [];
    setPlans(rows);
    setPlansCount(res.data.count || 0);
    setAssignPlanId((prev) =>
      prev && rows.some((p) => p.id === prev && p.is_active)
        ? prev
        : rows.find((p) => p.is_active)?.id || ''
    );
  }, [plansPage]);

  const loadSubscriptions = useCallback(async (pageNum = subsPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (subsStatusFilter) params.status = subsStatusFilter;
    const [subRes, orgRes, planRes] = await Promise.all([
      apiClient.get<PaginatedResponse<OrganizationSubscription>>('/api/v1/platform/subscriptions/', { params }),
      apiClient.get<PaginatedResponse<PlatformOrganization>>('/api/v1/platform/organizations/', {
        params: { page_size: 200 },
      }),
      apiClient.get<PaginatedResponse<SubscriptionPlan>>('/api/v1/platform/plans/', {
        params: { is_active: 'true', page_size: 200 },
      }),
    ]);
    setSubs(subRes.data.results || []);
    setSubsCount(subRes.data.count || 0);
    const orgList = orgRes.data.results || [];
    const activePlans = planRes.data.results || [];
    setOrgs(orgList);
    setPlans((prev) => (activePlans.length > 0 ? activePlans : prev));
    setAssignOrgId((prev) => (prev && orgList.some((o) => o.id === prev) ? prev : orgList[0]?.id || ''));
    setAssignPlanId((prev) =>
      prev && activePlans.some((p) => p.id === prev) ? prev : activePlans[0]?.id || ''
    );
  }, [subsPage, subsStatusFilter]);

  const loadAuditLogs = useCallback(async (pageNum = auditPage) => {
    const params: Record<string, string | number> = { page: pageNum };
    if (auditTargetFilter) params.target_type = auditTargetFilter;
    const res = await apiClient.get<PaginatedResponse<PlatformAuditLog>>('/api/v1/platform/audit-logs/', {
      params,
    });
    setAuditLogs(res.data.results || []);
    setAuditCount(res.data.count || 0);
  }, [auditPage, auditTargetFilter]);

  const refreshActiveTab = useCallback(async () => {
    if (tab === 'analytics') {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      if (tab === 'overview') await loadSummary();
      else if (tab === 'organizations') await loadOrganizations();
      else if (tab === 'shops') await loadShops();
      else if (tab === 'malls') await loadMalls();
      else if (tab === 'kyc') await loadKyc();
      else if (tab === 'plans') await loadPlans();
      else if (tab === 'subscriptions') await loadSubscriptions();
      else if (tab === 'audit') await loadAuditLogs();
    } catch (err) {
      await syncAuthOnForbidden(err);
      setError(extractErr(err, 'Failed to load platform governance data.'));
    } finally {
      setLoading(false);
    }
  }, [
    tab,
    loadSummary,
    loadOrganizations,
    loadShops,
    loadMalls,
    loadKyc,
    loadPlans,
    loadSubscriptions,
    loadAuditLogs,
    syncAuthOnForbidden,
  ]);

  useEffect(() => {
    refreshActiveTab();
  }, [refreshActiveTab]);

  const parseQuotaInput = (unlimited: boolean, rawVal: string, label: string): number | null => {
    if (unlimited) return null;
    const parsed = Number(rawVal);
    if (!Number.isInteger(parsed) || parsed < 0) {
      throw new Error(`${label} must be a non-negative integer (0 or higher).`);
    }
    return parsed;
  };

  const handleCreatePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isPlatformAdmin || busy) return;
    setError(null);
    setNotice(null);
    if (!newPlanReason.trim()) {
      setError('A non-blank audit reason is required to create a subscription plan.');
      return;
    }
    let maxShops: number | null;
    let maxBranches: number | null;
    let maxMalls: number | null;
    try {
      maxShops = parseQuotaInput(newShopsUnlimited, newShopsVal, 'Max Shops');
      maxBranches = parseQuotaInput(newBranchesUnlimited, newBranchesVal, 'Max Branches');
      maxMalls = parseQuotaInput(newMallsUnlimited, newMallsVal, 'Max Malls');
    } catch (valErr) {
      setError((valErr as Error).message);
      return;
    }
    setBusy(true);
    try {
      const res = await apiClient.post<SubscriptionPlan>('/api/v1/platform/plans/', {
        code: newPlanCode.trim().toUpperCase(),
        name: newPlanName.trim(),
        description: newPlanDesc.trim(),
        max_shops: maxShops,
        max_branches: maxBranches,
        max_malls: maxMalls,
        is_active: newPlanActive,
        reason: newPlanReason.trim(),
      });
      setNewPlanCode('');
      setNewPlanName('');
      setNewPlanDesc('');
      setNewPlanReason('');
      setShowCreatePlan(false);
      setNotice(`Subscription plan "${res.data.name}" (${res.data.code}) created.`);
      await loadPlans();
    } catch (err) {
      await syncAuthOnForbidden(err);
      setError(extractErr(err, 'Failed to create subscription plan.'));
    } finally {
      setBusy(false);
    }
  };

  const openEditPlanDialog = (plan: SubscriptionPlan) => {
    setEditPlanName(plan.name);
    setEditPlanDesc(plan.description || '');
    setEditShopsUnlim(plan.max_shops === null);
    setEditShopsVal(plan.max_shops === null ? '0' : String(plan.max_shops));
    setEditBranchesUnlim(plan.max_branches === null);
    setEditBranchesVal(plan.max_branches === null ? '0' : String(plan.max_branches));
    setEditMallsUnlim(plan.max_malls === null);
    setEditMallsVal(plan.max_malls === null ? '0' : String(plan.max_malls));
    setEditPlanActive(plan.is_active);
    setDialog({
      title: `Edit Plan: ${plan.code}`,
      description: 'Update quota limits, plan name, or active availability. Recorded immutably.',
      confirmLabel: 'Save Plan Changes',
      mode: { kind: 'plan-edit', plan },
    });
  };

  const openKycReviewDialog = (profile: PlatformMerchantKYC) => {
    const initialNext: SellerKYCStatus = profile.kyc_status === 'ACTIVE' ? 'NEEDS_CLARIFICATION' : 'ACTIVE';
    setKycTargetStatus(initialNext);
    setKycSettlements(false);
    setKycClientErr(null);
    setDialog({
      title: `Review Merchant KYC — ${profile.shop_name}`,
      description: `Organization: ${profile.organization_name} · Provider: ${profile.provider} · Account ID: ${
        profile.provider_account_id || 'Not set'
      }`,
      confirmLabel: 'Submit KYC Decision',
      mode: { kind: 'kyc', profile },
    });
  };

  const handleConfirmDialog = async (reason: string) => {
    if (!dialog || busy) return;
    setError(null);
    setNotice(null);

    if (dialog.mode.kind === 'kyc') {
      if (kycTargetStatus === 'ACTIVE' && !dialog.mode.profile.provider_account_id.trim()) {
        setKycClientErr('Cannot approve KYC to ACTIVE while provider_account_id is blank.');
        return;
      }
      if (kycTargetStatus !== 'ACTIVE' && kycSettlements) {
        setKycClientErr('Settlements can only remain enabled when KYC status is ACTIVE.');
        return;
      }
    }

    setBusy(true);
    try {
      const m = dialog.mode;
      if (m.kind === 'org') {
        await apiClient.post(`/api/v1/platform/organizations/${m.id}/${m.op}/`, { reason });
        setNotice(`Organization ${m.op === 'suspend' ? 'suspended' : 'reinstated'}.`);
        await Promise.all([loadOrganizations(), loadSummary()]);
      } else if (m.kind === 'shop') {
        await apiClient.post(`/api/v1/platform/shops/${m.id}/${m.op}/`, { reason });
        setNotice(`Shop ${m.op === 'suspend' ? 'suspended' : 'reinstated'}.`);
        await Promise.all([loadShops(), loadSummary()]);
      } else if (m.kind === 'mall') {
        await apiClient.post(`/api/v1/platform/malls/${m.id}/${m.op}/`, { reason });
        setNotice(`Mall ${m.op === 'suspend' ? 'suspended' : 'reinstated'}.`);
        await Promise.all([loadMalls(), loadSummary()]);
      } else if (m.kind === 'kyc') {
        await apiClient.post(`/api/v1/platform/merchant-kyc/${m.profile.id}/review/`, {
          kyc_status: kycTargetStatus,
          ...(kycTargetStatus === 'ACTIVE' ? { settlements_enabled: kycSettlements } : {}),
          reason,
        });
        setNotice(`Merchant KYC updated to ${kycTargetStatus}.`);
        await Promise.all([loadKyc(), loadSummary()]);
      } else if (m.kind === 'plan-edit') {
        const maxShops = parseQuotaInput(editShopsUnlim, editShopsVal, 'Max Shops');
        const maxBranches = parseQuotaInput(editBranchesUnlim, editBranchesVal, 'Max Branches');
        const maxMalls = parseQuotaInput(editMallsUnlim, editMallsVal, 'Max Malls');
        await apiClient.patch(`/api/v1/platform/plans/${m.plan.id}/`, {
          name: editPlanName.trim(),
          description: editPlanDesc.trim(),
          max_shops: maxShops,
          max_branches: maxBranches,
          max_malls: maxMalls,
          is_active: editPlanActive,
          reason,
        });
        setNotice(`Subscription plan ${m.plan.code} updated.`);
        await loadPlans();
      } else if (m.kind === 'sub-assign') {
        await apiClient.post(`/api/v1/platform/organizations/${m.orgId}/subscription/assign/`, {
          plan_id: m.planId,
          status: m.status,
          ...(m.startDate ? { start_date: m.startDate } : {}),
          ...(m.endDate ? { end_date: m.endDate } : {}),
          notes: m.notes,
          reason,
        });
        setAssignStartDate('');
        setAssignEndDate('');
        setAssignNotes('');
        setNotice('Organization subscription assigned.');
        await loadSubscriptions();
      } else if (m.kind === 'sub-transition') {
        await apiClient.post(`/api/v1/platform/subscriptions/${m.sub.id}/transition/`, {
          status: m.nextStatus,
          ...(transitionEndDate ? { end_date: transitionEndDate } : {}),
          reason,
        });
        setTransitionEndDate('');
        setNotice(`Subscription transitioned to ${m.nextStatus}.`);
        await loadSubscriptions();
      }
      setDialog(null);
    } catch (err) {
      await syncAuthOnForbidden(err);
      setError(
        err instanceof Error && !('response' in err)
          ? err.message
          : extractErr(err, 'Governance action failed.')
      );
    } finally {
      setBusy(false);
    }
  };

  const renderPagination = (pageNum: number, total: number, onPage: (next: number) => void) => {
    const pageSize = 50;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    if (total <= pageSize && pageNum === 1) return null;
    return (
      <div className="flex items-center justify-between pt-3 text-xs text-gray-600">
        <span>
          Page {pageNum} of {totalPages} ({total} total)
        </span>
        <div className="flex gap-1.5">
          <button
            type="button"
            disabled={pageNum <= 1 || loading}
            onClick={() => onPage(pageNum - 1)}
            className="inline-flex items-center px-2.5 py-1 border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-40"
          >
            <ChevronLeft className="w-3.5 h-3.5 mr-0.5" /> Prev
          </button>
          <button
            type="button"
            disabled={pageNum >= totalPages || loading}
            onClick={() => onPage(pageNum + 1)}
            className="inline-flex items-center px-2.5 py-1 border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-40"
          >
            Next <ChevronRight className="w-3.5 h-3.5 ml-0.5" />
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="bg-white border border-gray-200 rounded-xl p-5 flex flex-wrap items-center justify-between gap-4 shadow-sm">
        <div className="flex items-center gap-3">
          <ShieldCheck className="w-6 h-6 text-brand-600" />
          <div>
            <h2 className="text-lg font-bold text-gray-900">RetailOne Platform Governance</h2>
            <p className="text-xs text-gray-500">
              Central compliance, tenant moderation, KYC review, SaaS subscriptions, and immutable audit trail · Role:{' '}
              <span className="font-semibold text-gray-800">{user?.platform_role}</span>
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => {
            if (tab === 'analytics') {
              setAnalyticsRefreshKey((k) => k + 1);
            } else {
              void refreshActiveTab();
            }
          }}
          disabled={loading || busy}
          className="inline-flex items-center px-3 py-1.5 text-xs font-medium bg-gray-100 hover:bg-gray-200 rounded-lg text-gray-700 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* Navigation Tabs */}
      <div className="bg-white border border-gray-200 rounded-xl p-2 flex flex-wrap gap-1.5 shadow-sm">
        {(
          [
            { id: 'overview', label: 'Overview', icon: Activity },
            { id: 'analytics', label: 'Analytics', icon: BarChart3 },
            { id: 'organizations', label: 'Organizations', icon: Layers },
            { id: 'shops', label: 'Shops', icon: Store },
            { id: 'malls', label: 'Malls', icon: Building2 },
            { id: 'kyc', label: 'Merchant KYC', icon: FileCheck2 },
            { id: 'plans', label: 'Subscription Plans', icon: CreditCard },
            { id: 'subscriptions', label: 'Org Subscriptions', icon: CreditCard },
            { id: 'audit', label: 'Audit Logs', icon: History },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setError(null);
                setNotice(null);
                setTab(item.id);
              }}
              className={`inline-flex items-center px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                tab === item.id ? 'bg-brand-600 text-white' : 'text-gray-600 hover:bg-gray-100'
              }`}
            >
              <Icon className="w-3.5 h-3.5 mr-1.5" />
              {item.label}
            </button>
          );
        })}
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

      {/* OVERVIEW */}
      {tab === 'overview' && (
        <div className="space-y-4">
          {loading && !summary ? (
            <div className="p-10 bg-white border border-gray-200 rounded-xl flex items-center justify-center text-sm text-gray-500">
              <Loader2 className="w-5 h-5 mr-2 animate-spin" /> Loading platform health summary...
            </div>
          ) : !summary ? (
            <div className="p-10 text-center bg-white border border-dashed border-gray-300 rounded-xl text-sm text-gray-500">
              No health summary metrics available.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4">
              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-1 shadow-sm">
                <div className="text-xs font-medium text-gray-500">Organizations</div>
                <div className="text-2xl font-bold text-gray-900">{summary.organizations.total}</div>
                <div className="text-xs text-gray-600">
                  Active: <span className="font-semibold text-green-700">{summary.organizations.active}</span> · Inactive:{' '}
                  <span className="font-semibold text-red-700">{summary.organizations.inactive}</span>
                </div>
              </div>

              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-1 shadow-sm">
                <div className="text-xs font-medium text-gray-500">Shops</div>
                <div className="text-2xl font-bold text-gray-900">{summary.shops.total}</div>
                <div className="text-xs text-gray-600">
                  Active: {summary.shops.active} · Pending: {summary.shops.pending_setup} · Suspended:{' '}
                  <span className="font-semibold text-red-700">{summary.shops.suspended}</span>
                </div>
                <div className="text-[11px] text-gray-500">Marketplace Opted-In: {summary.shops.marketplace_enabled}</div>
              </div>

              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-1 shadow-sm">
                <div className="text-xs font-medium text-gray-500">Malls & Occupancy</div>
                <div className="text-2xl font-bold text-gray-900">{summary.malls.total}</div>
                <div className="text-xs text-gray-600">
                  Active: {summary.malls.active} · Suspended:{' '}
                  <span className="font-semibold text-red-700">{summary.malls.suspended}</span>
                </div>
                <div className="text-[11px] text-gray-500">Active Leases: {summary.malls.active_leases}</div>
              </div>

              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-1 shadow-sm">
                <div className="text-xs font-medium text-gray-500">Merchant KYC Profiles</div>
                <div className="text-2xl font-bold text-gray-900">{summary.merchant_kyc.total}</div>
                <div className="text-xs text-gray-600">
                  Pending: <span className="font-semibold text-amber-700">{summary.merchant_kyc.pending_kyc}</span> ·
                  Active: <span className="font-semibold text-green-700">{summary.merchant_kyc.active}</span>
                </div>
                <div className="text-[11px] text-gray-500">
                  Clarification: {summary.merchant_kyc.needs_clarification} · Suspended: {summary.merchant_kyc.suspended}
                </div>
              </div>

              <div className="bg-white border border-gray-200 rounded-xl p-4 space-y-1 shadow-sm">
                <div className="text-xs font-medium text-gray-500">Immutable Audit Logs</div>
                <div className="text-2xl font-bold text-gray-900">{summary.audit_logs_total}</div>
                <div className="text-xs text-gray-500">Append-only compliance ledger</div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ANALYTICS */}
      {tab === 'analytics' && (
        <PlatformAnalyticsDashboard
          key={analyticsRefreshKey}
          onAuthError={syncAuthOnForbidden}
        />
      )}

      {/* ORGANIZATIONS */}
      {tab === 'organizations' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-gray-900">Organizations ({orgsCount})</h3>
            <div className="flex gap-2">
              <input
                type="text"
                value={orgsQuery}
                onChange={(e) => {
                  setOrgsQuery(e.target.value);
                  setOrgsPage(1);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    setOrgsPage(1);
                    loadOrganizations(1);
                  }
                }}
                placeholder="Search organization..."
                className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
              />
              <button
                type="button"
                onClick={() => {
                  setOrgsPage(1);
                  loadOrganizations(1);
                }}
                className="px-3 py-1.5 bg-gray-900 text-white text-xs font-medium rounded-lg"
              >
                Filter
              </button>
            </div>
          </div>

          {orgs.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No organizations found.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Organization</th>
                    <th className="px-3 py-2 text-left">Legal Name</th>
                    <th className="px-3 py-2 text-left">Shops / Malls</th>
                    <th className="px-3 py-2 text-left">Status</th>
                    {isPlatformAdmin && <th className="px-3 py-2 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {orgs.map((o) => (
                    <tr key={o.id}>
                      <td className="px-3 py-2 font-semibold text-gray-900">
                        {o.name}
                        <div className="font-mono text-[10px] text-gray-400">{o.slug}</div>
                      </td>
                      <td className="px-3 py-2 text-gray-600">{o.legal_name || '—'}</td>
                      <td className="px-3 py-2">
                        {o.shop_count} shops · {o.mall_count} malls
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                            o.is_active ? STATUS_BADGE.ACTIVE : STATUS_BADGE.SUSPENDED
                          }`}
                        >
                          {o.is_active ? 'ACTIVE' : 'SUSPENDED'}
                        </span>
                      </td>
                      {isPlatformAdmin && (
                        <td className="px-3 py-2 text-right">
                          {o.is_active ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Suspend Organization: ${o.name}`,
                                  description:
                                    'Suspending disables tenant logins/writes across its shops and malls without deleting leases or orders.',
                                  confirmLabel: 'Confirm Suspend',
                                  confirmTone: 'danger',
                                  mode: { kind: 'org', id: o.id, op: 'suspend' },
                                })
                              }
                              className="px-2.5 py-1 border border-red-200 text-red-700 rounded hover:bg-red-50 font-medium"
                            >
                              Suspend
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Reinstate Organization: ${o.name}`,
                                  description:
                                    'Restores organization active status. Individually suspended shops or malls remain suspended until lifted separately.',
                                  confirmLabel: 'Confirm Reinstate',
                                  mode: { kind: 'org', id: o.id, op: 'reinstate' },
                                })
                              }
                              className="px-2.5 py-1 border border-green-200 text-green-700 rounded hover:bg-green-50 font-medium"
                            >
                              Reinstate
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
          {renderPagination(orgsPage, orgsCount, (p) => {
            setOrgsPage(p);
            loadOrganizations(p);
          })}
        </div>
      )}

      {/* SHOPS */}
      {tab === 'shops' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-gray-900">Shops ({shopsCount})</h3>
            <div className="flex flex-wrap gap-2">
              <select
                value={shopsStatus}
                onChange={(e) => {
                  setShopsStatus(e.target.value);
                  setShopsPage(1);
                }}
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
              >
                <option value="">All Statuses</option>
                <option value="ACTIVE">ACTIVE</option>
                <option value="PENDING_SETUP">PENDING_SETUP</option>
                <option value="INACTIVE">INACTIVE</option>
                <option value="SUSPENDED">SUSPENDED</option>
              </select>
              <input
                type="text"
                value={shopsQuery}
                onChange={(e) => {
                  setShopsQuery(e.target.value);
                  setShopsPage(1);
                }}
                placeholder="Search shop or org..."
                className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
              />
            </div>
          </div>

          {shops.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No shops match the selected filters.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Shop</th>
                    <th className="px-3 py-2 text-left">Organization</th>
                    <th className="px-3 py-2 text-left">Branches</th>
                    <th className="px-3 py-2 text-left">Status</th>
                    {isPlatformAdmin && <th className="px-3 py-2 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {shops.map((s) => (
                    <tr key={s.id}>
                      <td className="px-3 py-2 font-semibold text-gray-900">
                        {s.name} ({s.code})
                        {s.is_marketplace_enabled && (
                          <span className="ml-1.5 text-[10px] px-1.5 py-0.5 bg-brand-50 text-brand-700 rounded">
                            Marketplace
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-gray-600">
                        {s.organization_name}
                        {!s.organization_is_active && (
                          <span className="ml-1 text-[10px] text-red-600">(Org Inactive)</span>
                        )}
                      </td>
                      <td className="px-3 py-2">{s.branch_count}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                            STATUS_BADGE[s.status] || 'bg-gray-100 text-gray-700 border-gray-300'
                          }`}
                        >
                          {s.status}
                        </span>
                      </td>
                      {isPlatformAdmin && (
                        <td className="px-3 py-2 text-right">
                          {s.status !== 'SUSPENDED' ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Suspend Shop: ${s.name}`,
                                  description:
                                    'Deactivates operational branches and blocks tenant writes while preserving active mall leases and orders.',
                                  confirmLabel: 'Confirm Suspend',
                                  confirmTone: 'danger',
                                  mode: { kind: 'shop', id: s.id, op: 'suspend' },
                                })
                              }
                              className="px-2.5 py-1 border border-red-200 text-red-700 rounded hover:bg-red-50 font-medium"
                            >
                              Suspend
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Reinstate Shop: ${s.name}`,
                                  description:
                                    'Lifts suspension to prior INACTIVE status (if previously inactive) or PENDING_SETUP (requires active org).',
                                  confirmLabel: 'Confirm Reinstate',
                                  mode: { kind: 'shop', id: s.id, op: 'reinstate' },
                                })
                              }
                              className="px-2.5 py-1 border border-green-200 text-green-700 rounded hover:bg-green-50 font-medium"
                            >
                              Reinstate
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
          {renderPagination(shopsPage, shopsCount, (p) => {
            setShopsPage(p);
            loadShops(p);
          })}
        </div>
      )}

      {/* MALLS */}
      {tab === 'malls' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-gray-900">Malls ({mallsCount})</h3>
            <div className="flex flex-wrap gap-2">
              <select
                value={mallsStatus}
                onChange={(e) => {
                  setMallsStatus(e.target.value);
                  setMallsPage(1);
                }}
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
              >
                <option value="">All Statuses</option>
                <option value="ACTIVE">ACTIVE</option>
                <option value="PENDING_SETUP">PENDING_SETUP</option>
                <option value="INACTIVE">INACTIVE</option>
                <option value="SUSPENDED">SUSPENDED</option>
              </select>
              <input
                type="text"
                value={mallsQuery}
                onChange={(e) => {
                  setMallsQuery(e.target.value);
                  setMallsPage(1);
                }}
                placeholder="Search mall or city..."
                className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs"
              />
            </div>
          </div>

          {malls.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No malls match the selected filters.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Mall</th>
                    <th className="px-3 py-2 text-left">Organization</th>
                    <th className="px-3 py-2 text-left">Units / Active Leases</th>
                    <th className="px-3 py-2 text-left">Status</th>
                    {isPlatformAdmin && <th className="px-3 py-2 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {malls.map((m) => (
                    <tr key={m.id}>
                      <td className="px-3 py-2 font-semibold text-gray-900">
                        {m.name} ({m.code})
                        <div className="text-[10px] text-gray-500">{[m.city, m.state].filter(Boolean).join(', ') || m.slug}</div>
                      </td>
                      <td className="px-3 py-2 text-gray-600">{m.organization_name}</td>
                      <td className="px-3 py-2">
                        {m.unit_count} units · {m.active_lease_count} active leases
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                            STATUS_BADGE[m.status] || 'bg-gray-100 text-gray-700 border-gray-300'
                          }`}
                        >
                          {m.status}
                        </span>
                      </td>
                      {isPlatformAdmin && (
                        <td className="px-3 py-2 text-right">
                          {m.status !== 'SUSPENDED' ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Suspend Mall: ${m.name}`,
                                  description:
                                    'Hides mall from public directory and blocks tenant modifications while keeping existing leases intact.',
                                  confirmLabel: 'Confirm Suspend',
                                  confirmTone: 'danger',
                                  mode: { kind: 'mall', id: m.id, op: 'suspend' },
                                })
                              }
                              className="px-2.5 py-1 border border-red-200 text-red-700 rounded hover:bg-red-50 font-medium"
                            >
                              Suspend
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setDialog({
                                  title: `Reinstate Mall: ${m.name}`,
                                  description:
                                    'Restores pre-suspension status (keeps previously INACTIVE malls inactive; requires active organization).',
                                  confirmLabel: 'Confirm Reinstate',
                                  mode: { kind: 'mall', id: m.id, op: 'reinstate' },
                                })
                              }
                              className="px-2.5 py-1 border border-green-200 text-green-700 rounded hover:bg-green-50 font-medium"
                            >
                              Reinstate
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
          {renderPagination(mallsPage, mallsCount, (p) => {
            setMallsPage(p);
            loadMalls(p);
          })}
        </div>
      )}

      {/* MERCHANT KYC */}
      {tab === 'kyc' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-gray-900">Seller Merchant KYC Review ({kycCount})</h3>
            <select
              value={kycFilter}
              onChange={(e) => {
                setKycFilter(e.target.value);
                setKycPage(1);
              }}
              className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
            >
              <option value="">All KYC Statuses</option>
              <option value="PENDING_KYC">PENDING_KYC</option>
              <option value="ACTIVE">ACTIVE</option>
              <option value="NEEDS_CLARIFICATION">NEEDS_CLARIFICATION</option>
              <option value="SUSPENDED">SUSPENDED</option>
              <option value="NOT_STARTED">NOT_STARTED</option>
            </select>
          </div>

          {kycRows.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No merchant KYC profiles found.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Shop / Organization</th>
                    <th className="px-3 py-2 text-left">Provider / Linked Account</th>
                    <th className="px-3 py-2 text-left">KYC Status</th>
                    <th className="px-3 py-2 text-left">Settlements</th>
                    <th className="px-3 py-2 text-right">Review</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {kycRows.map((p) => (
                    <tr key={p.id}>
                      <td className="px-3 py-2">
                        <div className="font-semibold text-gray-900">{p.shop_name}</div>
                        <div className="text-[11px] text-gray-500">
                          {p.organization_name} · Shop: {p.shop_status}
                        </div>
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px]">
                        <div>{p.provider}</div>
                        <div className="text-gray-500">
                          {p.provider_account_id || 'Missing account ID'}
                          {p.bank_account_last4 ? ` · ****${p.bank_account_last4}` : ''}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                            STATUS_BADGE[p.kyc_status] || 'bg-gray-100 text-gray-700 border-gray-300'
                          }`}
                        >
                          {p.kyc_status}
                        </span>
                      </td>
                      <td className="px-3 py-2">{p.settlements_enabled ? 'Enabled' : 'Disabled'}</td>
                      <td className="px-3 py-2 text-right">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => openKycReviewDialog(p)}
                          className="px-2.5 py-1 bg-brand-600 hover:bg-brand-700 text-white rounded font-medium"
                        >
                          Review
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {renderPagination(kycPage, kycCount, (p) => {
            setKycPage(p);
            loadKyc(p);
          })}
        </div>
      )}

      {/* SUBSCRIPTION PLANS */}
      {tab === 'plans' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-gray-900">SaaS Subscription Plans ({plansCount})</h3>
              <p className="text-xs text-gray-500">Quotas use `Unlimited` (null) or integer &ge; 0 caps. Automated SaaS billing is disabled in this release.</p>
            </div>
            {isPlatformAdmin && (
              <button
                type="button"
                onClick={() => setShowCreatePlan((v) => !v)}
                className="inline-flex items-center px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-semibold rounded-lg"
              >
                <Plus className="w-3.5 h-3.5 mr-1" /> New Plan
              </button>
            )}
          </div>

          {showCreatePlan && isPlatformAdmin && (
            <form onSubmit={handleCreatePlan} className="p-4 bg-gray-50 border border-gray-200 rounded-xl space-y-3 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Plan Code</label>
                  <input
                    type="text"
                    required
                    value={newPlanCode}
                    onChange={(e) => setNewPlanCode(e.target.value)}
                    placeholder="GROWTH"
                    className="w-full px-2.5 py-1.5 border border-gray-300 rounded font-mono bg-white"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Plan Name</label>
                  <input
                    type="text"
                    required
                    value={newPlanName}
                    onChange={(e) => setNewPlanName(e.target.value)}
                    placeholder="Growth Tier"
                    className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-gray-700 mb-1">Description</label>
                  <input
                    type="text"
                    value={newPlanDesc}
                    onChange={(e) => setNewPlanDesc(e.target.value)}
                    placeholder="Multi-branch retail tier"
                    className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {[
                  {
                    label: 'Max Shops',
                    unlim: newShopsUnlimited,
                    setUnlim: setNewShopsUnlimited,
                    val: newShopsVal,
                    setVal: setNewShopsVal,
                  },
                  {
                    label: 'Max Branches',
                    unlim: newBranchesUnlimited,
                    setUnlim: setNewBranchesUnlimited,
                    val: newBranchesVal,
                    setVal: setNewBranchesVal,
                  },
                  {
                    label: 'Max Malls',
                    unlim: newMallsUnlimited,
                    setUnlim: setNewMallsUnlimited,
                    val: newMallsVal,
                    setVal: setNewMallsVal,
                  },
                ].map((q) => (
                  <div key={q.label} className="p-2.5 bg-white border border-gray-200 rounded space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-gray-700">{q.label}</span>
                      <label className="inline-flex items-center gap-1 text-[11px]">
                        <input
                          type="checkbox"
                          checked={q.unlim}
                          onChange={(e) => q.setUnlim(e.target.checked)}
                        />
                        Unlimited
                      </label>
                    </div>
                    <input
                      type="number"
                      min={0}
                      disabled={q.unlim}
                      value={q.unlim ? '' : q.val}
                      placeholder={q.unlim ? 'Unlimited' : '0'}
                      onChange={(e) => q.setVal(e.target.value)}
                      className="w-full px-2 py-1 border border-gray-300 rounded disabled:bg-gray-100"
                    />
                  </div>
                ))}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
                <div className="md:col-span-2">
                  <label className="block font-semibold text-gray-700 mb-1">Audit Reason *</label>
                  <input
                    type="text"
                    required
                    value={newPlanReason}
                    onChange={(e) => setNewPlanReason(e.target.value)}
                    placeholder="Reason for creating subscription plan"
                    className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                  />
                </div>
                <label className="inline-flex items-center gap-2 pb-2">
                  <input
                    type="checkbox"
                    checked={newPlanActive}
                    onChange={(e) => setNewPlanActive(e.target.checked)}
                  />
                  <span>Plan Active</span>
                </label>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-3 py-2 bg-gray-900 hover:bg-gray-800 text-white font-semibold rounded disabled:opacity-50"
                >
                  {busy ? 'Saving...' : 'Create Plan'}
                </button>
              </div>
            </form>
          )}

          {plans.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No subscription plans defined yet.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Plan</th>
                    <th className="px-3 py-2 text-left">Shops</th>
                    <th className="px-3 py-2 text-left">Branches</th>
                    <th className="px-3 py-2 text-left">Malls</th>
                    <th className="px-3 py-2 text-left">State</th>
                    {isPlatformAdmin && <th className="px-3 py-2 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {plans.map((p) => (
                    <tr key={p.id}>
                      <td className="px-3 py-2">
                        <div className="font-semibold text-gray-900">
                          {p.name} (<span className="font-mono">{p.code}</span>)
                        </div>
                        {p.description && <div className="text-[11px] text-gray-500">{p.description}</div>}
                      </td>
                      <td className="px-3 py-2 font-medium">{formatQuota(p.max_shops)}</td>
                      <td className="px-3 py-2 font-medium">{formatQuota(p.max_branches)}</td>
                      <td className="px-3 py-2 font-medium">{formatQuota(p.max_malls)}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                            p.is_active ? STATUS_BADGE.ACTIVE : STATUS_BADGE.INACTIVE
                          }`}
                        >
                          {p.is_active ? 'Active' : 'Inactive'}
                        </span>
                      </td>
                      {isPlatformAdmin && (
                        <td className="px-3 py-2 text-right">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => openEditPlanDialog(p)}
                            className="px-2.5 py-1 border border-gray-300 rounded hover:bg-gray-50 font-medium"
                          >
                            Edit
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {renderPagination(plansPage, plansCount, (p) => {
            setPlansPage(p);
            loadPlans(p);
          })}
        </div>
      )}

      {/* ORGANIZATION SUBSCRIPTIONS */}
      {tab === 'subscriptions' && (
        <div className="space-y-4">
          {isPlatformAdmin && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!assignOrgId || !assignPlanId || busy) return;
                setDialog({
                  title: 'Assign / Change Organization Plan',
                  description:
                    'Assigning a new plan retires any existing open subscription as CANCELLED while keeping full subscription history.',
                  confirmLabel: 'Confirm Assignment',
                  mode: {
                    kind: 'sub-assign',
                    orgId: assignOrgId,
                    planId: assignPlanId,
                    status: assignStatus,
                    startDate: assignStartDate,
                    endDate: assignEndDate,
                    notes: assignNotes.trim(),
                  },
                });
              }}
              className="bg-white border border-gray-200 rounded-xl p-5 grid grid-cols-1 md:grid-cols-7 gap-3 items-end text-xs shadow-sm"
            >
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Organization</label>
                <select
                  required
                  value={assignOrgId}
                  onChange={(e) => setAssignOrgId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                >
                  <option value="">Select Organization</option>
                  {orgs.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Active Plan</label>
                <select
                  required
                  value={assignPlanId}
                  onChange={(e) => setAssignPlanId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                >
                  <option value="">Select Plan</option>
                  {plans
                    .filter((p) => p.is_active)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.code})
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Initial Status</label>
                <select
                  value={assignStatus}
                  onChange={(e) => setAssignStatus(e.target.value as 'ACTIVE' | 'TRIALING')}
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                >
                  <option value="ACTIVE">ACTIVE</option>
                  <option value="TRIALING">TRIALING</option>
                </select>
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Start Date (Optional)</label>
                <input
                  type="date"
                  value={assignStartDate}
                  onChange={(e) => setAssignStartDate(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">End Date (Optional)</label>
                <input
                  type="date"
                  value={assignEndDate}
                  onChange={(e) => setAssignEndDate(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Notes</label>
                <input
                  type="text"
                  value={assignNotes}
                  onChange={(e) => setAssignNotes(e.target.value)}
                  placeholder="Optional note"
                  className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
                />
              </div>
              <button
                type="submit"
                disabled={busy || !assignOrgId || !assignPlanId}
                className="px-3 py-2 bg-brand-600 hover:bg-brand-700 text-white font-semibold rounded disabled:opacity-50"
              >
                Assign Plan
              </button>
            </form>
          )}

          <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-gray-900">Organization Subscriptions ({subsCount})</h3>
              <select
                value={subsStatusFilter}
                onChange={(e) => {
                  setSubsStatusFilter(e.target.value);
                  setSubsPage(1);
                }}
                className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
              >
                <option value="">All Statuses</option>
                <option value="ACTIVE">ACTIVE</option>
                <option value="TRIALING">TRIALING</option>
                <option value="PAST_DUE">PAST_DUE</option>
                <option value="SUSPENDED">SUSPENDED</option>
                <option value="EXPIRED">EXPIRED</option>
                <option value="CANCELLED">CANCELLED</option>
              </select>
            </div>

            {subs.length === 0 ? (
              <div className="py-8 text-center text-xs text-gray-500">No organization subscriptions recorded yet.</div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-xs divide-y divide-gray-200">
                  <thead className="bg-gray-50 text-gray-600">
                    <tr>
                      <th className="px-3 py-2 text-left">Organization</th>
                      <th className="px-3 py-2 text-left">Plan & Quotas</th>
                      <th className="px-3 py-2 text-left">Dates</th>
                      <th className="px-3 py-2 text-left">Status</th>
                      {isPlatformAdmin && <th className="px-3 py-2 text-right">Transitions</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {subs.map((s) => {
                      const transitions = ALLOWED_SUB_TRANSITIONS[s.status] || [];
                      return (
                        <tr key={s.id}>
                          <td className="px-3 py-2 font-semibold text-gray-900">{s.organization_name}</td>
                          <td className="px-3 py-2">
                            <div className="font-semibold">
                              {s.plan.name} ({s.plan.code})
                            </div>
                            <div className="text-[11px] text-gray-500">
                              Shops: {formatQuota(s.plan.max_shops)} · Branches: {formatQuota(s.plan.max_branches)} ·
                              Malls: {formatQuota(s.plan.max_malls)}
                            </div>
                          </td>
                          <td className="px-3 py-2 text-[11px] text-gray-600">
                            <div>Start: {s.start_date}</div>
                            <div>End: {s.end_date || 'Open-ended'}</div>
                          </td>
                          <td className="px-3 py-2">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                                STATUS_BADGE[s.status] || 'bg-gray-100 text-gray-700 border-gray-300'
                              }`}
                            >
                              {s.status}
                            </span>
                          </td>
                          {isPlatformAdmin && (
                            <td className="px-3 py-2 text-right">
                              {transitions.length === 0 ? (
                                <span className="text-[11px] text-gray-400">Terminal</span>
                              ) : (
                                <div className="flex flex-wrap justify-end gap-1">
                                  {transitions.map((nextSt) => (
                                    <button
                                      key={nextSt}
                                      type="button"
                                      disabled={busy}
                                      onClick={() => {
                                        setTransitionEndDate('');
                                        setDialog({
                                          title: `Transition Subscription → ${nextSt}`,
                                          description: `Organization: ${s.organization_name} · Plan: ${s.plan.code} (${s.status} → ${nextSt})`,
                                          confirmLabel: `Set ${nextSt}`,
                                          confirmTone:
                                            nextSt === 'SUSPENDED' || nextSt === 'CANCELLED' ? 'danger' : 'primary',
                                          mode: { kind: 'sub-transition', sub: s, nextStatus: nextSt },
                                        });
                                      }}
                                      className="px-2 py-0.5 border border-gray-300 rounded hover:bg-gray-50 text-[11px] font-medium"
                                    >
                                      {nextSt}
                                    </button>
                                  ))}
                                </div>
                              )}
                            </td>
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {renderPagination(subsPage, subsCount, (p) => {
              setSubsPage(p);
              loadSubscriptions(p);
            })}
          </div>
        </div>
      )}

      {/* AUDIT LOGS (READ-ONLY) */}
      {tab === 'audit' && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-gray-900">Immutable Platform Audit Trail ({auditCount})</h3>
              <p className="text-xs text-gray-500">Read-only ledger recording every governance and subscription mutation.</p>
            </div>
            <select
              value={auditTargetFilter}
              onChange={(e) => {
                setAuditTargetFilter(e.target.value);
                setAuditPage(1);
              }}
              className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
            >
              <option value="">All Targets</option>
              <option value="ORGANIZATION">ORGANIZATION</option>
              <option value="SHOP">SHOP</option>
              <option value="MALL">MALL</option>
              <option value="MERCHANT_KYC">MERCHANT_KYC</option>
              <option value="SUBSCRIPTION_PLAN">SUBSCRIPTION_PLAN</option>
              <option value="ORGANIZATION_SUBSCRIPTION">ORGANIZATION_SUBSCRIPTION</option>
            </select>
          </div>

          {auditLogs.length === 0 ? (
            <div className="py-8 text-center text-xs text-gray-500">No audit log entries recorded yet.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-gray-200">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Timestamp / Actor</th>
                    <th className="px-3 py-2 text-left">Action & Target</th>
                    <th className="px-3 py-2 text-left">Reason</th>
                    <th className="px-3 py-2 text-left">Before / After State</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {auditLogs.map((l) => (
                    <tr key={l.id}>
                      <td className="px-3 py-2 align-top">
                        <div className="font-mono text-[11px] text-gray-700">{l.created_at}</div>
                        <div className="font-medium text-gray-900">{l.actor_email}</div>
                        {l.request_id && <div className="font-mono text-[10px] text-gray-400">req: {l.request_id}</div>}
                      </td>
                      <td className="px-3 py-2 align-top">
                        <div className="font-semibold text-gray-900">{l.action}</div>
                        <div className="font-mono text-[10px] text-gray-500">
                          {l.target_type}: {l.target_id}
                        </div>
                      </td>
                      <td className="px-3 py-2 align-top max-w-xs text-gray-800">{l.reason}</td>
                      <td className="px-3 py-2 align-top font-mono text-[10px] text-gray-600 space-y-1">
                        <div>Prev: {formatSafeState(l.previous_state)}</div>
                        <div>New: {formatSafeState(l.new_state)}</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {renderPagination(auditPage, auditCount, (p) => {
            setAuditPage(p);
            loadAuditLogs(p);
          })}
        </div>
      )}

      {/* ACCESSIBLE CONFIRMATION DIALOG */}
      <GovernanceConfirmDialog
        open={Boolean(dialog)}
        title={dialog?.title || ''}
        description={dialog?.description || ''}
        confirmLabel={dialog?.confirmLabel || 'Confirm'}
        confirmTone={dialog?.confirmTone}
        busy={busy}
        onCancel={() => setDialog(null)}
        onConfirm={handleConfirmDialog}
      >
        {dialog?.mode.kind === 'kyc' && (
          <div className="space-y-2 p-3 bg-gray-50 border border-gray-200 rounded-lg text-xs">
            <div>
              <label className="block font-semibold text-gray-700 mb-1">KYC Review Decision</label>
              <select
                value={kycTargetStatus}
                onChange={(e) => {
                  const next = e.target.value as SellerKYCStatus;
                  setKycTargetStatus(next);
                  if (next !== 'ACTIVE') setKycSettlements(false);
                  setKycClientErr(null);
                }}
                className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
              >
                <option value="ACTIVE">ACTIVE (Approved)</option>
                <option value="NEEDS_CLARIFICATION">NEEDS_CLARIFICATION</option>
                <option value="SUSPENDED">SUSPENDED</option>
                <option value="PENDING_KYC">PENDING_KYC</option>
              </select>
            </div>
            {kycTargetStatus === 'ACTIVE' && (
              <label className="inline-flex items-center gap-2 text-gray-700">
                <input
                  type="checkbox"
                  checked={kycSettlements}
                  onChange={(e) => setKycSettlements(e.target.checked)}
                />
                <span>Enable payouts / settlements (`settlements_enabled`)</span>
              </label>
            )}
            {kycClientErr && <p className="text-red-600 font-medium">{kycClientErr}</p>}
          </div>
        )}

        {dialog?.mode.kind === 'plan-edit' && (
          <div className="space-y-2 p-3 bg-gray-50 border border-gray-200 rounded-lg text-xs">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-gray-700 mb-1">Plan Name</label>
                <input
                  type="text"
                  required
                  value={editPlanName}
                  onChange={(e) => setEditPlanName(e.target.value)}
                  className="w-full px-2 py-1 border border-gray-300 rounded bg-white"
                />
              </div>
              <label className="inline-flex items-center gap-2 pt-5">
                <input
                  type="checkbox"
                  checked={editPlanActive}
                  onChange={(e) => setEditPlanActive(e.target.checked)}
                />
                <span>Plan Active</span>
              </label>
            </div>
            <div>
              <label className="block font-semibold text-gray-700 mb-1">Description</label>
              <input
                type="text"
                value={editPlanDesc}
                onChange={(e) => setEditPlanDesc(e.target.value)}
                className="w-full px-2 py-1 border border-gray-300 rounded bg-white"
              />
            </div>
            <div className="grid grid-cols-3 gap-2">
              {[
                { label: 'Shops', u: editShopsUnlim, su: setEditShopsUnlim, v: editShopsVal, sv: setEditShopsVal },
                { label: 'Branches', u: editBranchesUnlim, su: setEditBranchesUnlim, v: editBranchesVal, sv: setEditBranchesVal },
                { label: 'Malls', u: editMallsUnlim, su: setEditMallsUnlim, v: editMallsVal, sv: setEditMallsVal },
              ].map((q) => (
                <div key={q.label} className="p-2 bg-white border border-gray-200 rounded">
                  <div className="flex justify-between items-center mb-1">
                    <span className="font-semibold">{q.label}</span>
                    <input
                      type="checkbox"
                      title="Unlimited"
                      checked={q.u}
                      onChange={(e) => q.su(e.target.checked)}
                    />
                  </div>
                  <input
                    type="number"
                    min={0}
                    disabled={q.u}
                    value={q.u ? '' : q.v}
                    placeholder="Unlimited"
                    onChange={(e) => q.sv(e.target.value)}
                    className="w-full px-1.5 py-1 border border-gray-300 rounded disabled:bg-gray-100"
                  />
                </div>
              ))}
            </div>
          </div>
        )}

        {dialog?.mode.kind === 'sub-transition' && (
          <div className="p-3 bg-gray-50 border border-gray-200 rounded-lg text-xs">
            <label className="block font-semibold text-gray-700 mb-1">End Date Override (Optional)</label>
            <input
              type="date"
              value={transitionEndDate}
              onChange={(e) => setTransitionEndDate(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-gray-300 rounded bg-white"
            />
          </div>
        )}
      </GovernanceConfirmDialog>
    </div>
  );
};
