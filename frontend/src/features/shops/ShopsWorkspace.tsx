import React, { useEffect, useRef, useState, useCallback } from 'react';
import {
  Store,
  GitBranch,
  Users,
  Plus,
  CheckCircle2,
  PowerOff,
  RefreshCw,
  ShieldAlert,
  Star,
  UserCheck,
  Loader2,
  ShoppingCart,
  Package,
  Boxes,
  BarChart3,
  TrendingUp,
  AlertTriangle,
  ArrowUpRight,
  ClipboardList,
} from 'lucide-react';
import axios from 'axios';
import { apiClient } from '../../services/api';
import { useAuthStore } from '../auth/useAuthStore';
import { CatalogWorkspace } from '../catalog/CatalogWorkspace';
import { InventoryWorkspace } from '../inventory/InventoryWorkspace';
import { PurchasingWorkspace } from '../purchasing/PurchasingWorkspace';
import { POSWorkspace } from '../pos/POSWorkspace';
import { CustomersWorkspace } from '../customers/CustomersWorkspace';
import { SellerMarketplaceWorkspace } from '../marketplace/SellerMarketplaceWorkspace';
import { SellerOrdersWorkspace } from '../marketplace/SellerOrdersWorkspace';
import { SellerPaymentsWorkspace } from '../marketplace/SellerPaymentsWorkspace';
import { ShopMallLeasesPanel } from '../marketplace/ShopMallLeasesPanel';
import { ShopAnalyticsDashboard } from '../analytics/ShopAnalyticsDashboard';
import { KpiCard, TrendBarItem, TrendSvgBarChart } from '../analytics/components/AnalyticsPrimitives';
import { ShopAnalyticsResponse } from '../analytics/types';
import { formatCount, formatMoney, getDefaultPastRange } from '../analytics/utils';
import { SaasNavIntent } from '../notifications/types';
import { SaasTabKey } from '../../layouts/navigationMeta';
import { StatusBadge, EmptyState, SkeletonBlock } from '../../components/ui/Primitives';
import { useToastStore } from '../../components/ui/useToastStore';
import { useShopStore } from './useShopStore';
import {
  Branch,
  BranchAssignment,
  BranchRole,
  OrganizationMember,
  Shop,
  ShopMembership,
  ShopRole,
} from './types';

interface ShopsWorkspaceProps {
  activeTab?: SaasTabKey;
  onTabChange?: (tab: SaasTabKey) => void;
  navIntent?: SaasNavIntent | null;
  onConsumeNavIntent?: () => void;
}

const STATUS_BADGE: Record<string, string> = {
  ACTIVE: 'bg-green-50 text-green-700 border-green-200',
  PENDING_SETUP: 'bg-amber-50 text-amber-700 border-amber-200',
  INACTIVE: 'bg-gray-100 text-gray-600 border-gray-300',
  SUSPENDED: 'bg-red-50 text-red-700 border-red-200',
  MAINTENANCE: 'bg-blue-50 text-blue-700 border-blue-200',
};

export const ShopsWorkspace: React.FC<ShopsWorkspaceProps> = ({
  activeTab: controlledTab,
  onTabChange,
  navIntent = null,
  onConsumeNavIntent,
}) => {
  const { user, activeOrganization } = useAuthStore();
  const toast = useToastStore();
  const {
    shops,
    activeShop,
    branches,
    activeBranch,
    setShops,
    setActiveShop,
    upsertShop,
    setBranches,
    setActiveBranch,
  } = useShopStore();

  const [orgMembers, setOrgMembers] = useState<OrganizationMember[]>([]);
  const [shopMembers, setShopMembers] = useState<ShopMembership[]>([]);
  const [branchStaff, setBranchStaff] = useState<BranchAssignment[]>([]);
  const [internalTab, setInternalTab] = useState<SaasTabKey>('overview');
  const activeTab = controlledTab ?? internalTab;
  const setActiveTab = useCallback(
    (next: SaasTabKey) => {
      if (onTabChange) {
        onTabChange(next);
      } else {
        setInternalTab(next);
      }
    },
    [onTabChange]
  );

  // Live Shop Overview Analytics (real API data, no fabricated figures)
  const [overviewStats, setOverviewStats] = useState<ShopAnalyticsResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewUnavailable, setOverviewUnavailable] = useState<string | null>(null);
  const [isLoadingShops, setIsLoadingShops] = useState(false);
  const [shopsLoadedOrgId, setShopsLoadedOrgId] = useState<string | null>(null);
  const [isLoadingDetails, setIsLoadingDetails] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create shop state
  const [showCreateShop, setShowCreateShop] = useState(false);
  const [shopName, setShopName] = useState('');
  const [shopCode, setShopCode] = useState('');
  const [ownerMemId, setOwnerMemId] = useState('');

  // Create branch state
  const [showCreateBranch, setShowCreateBranch] = useState(false);
  const [branchName, setBranchName] = useState('');
  const [branchCode, setBranchCode] = useState('');
  const [branchCity, setBranchCity] = useState('');

  // Assign shop member state
  const [assignOrgMemId, setAssignOrgMemId] = useState('');
  const [assignShopRole, setAssignShopRole] = useState<ShopRole>('SHOP_STAFF');

  // Assign branch staff state
  const [assignShopMemId, setAssignShopMemId] = useState('');
  const [assignBranchRole, setAssignBranchRole] = useState<BranchRole>('BRANCH_STAFF');

  // Transfer / assign ownership state
  const [transferTargetId, setTransferTargetId] = useState('');

  const orgId = activeOrganization?.organization_id;
  const shopsReqSeq = useRef(0);
  const detailsReqSeq = useRef(0);
  const staffReqSeq = useRef(0);

  const extractErr = (err: any, fallback: string): string => {
    const data = err?.response?.data;
    if (!data) return fallback;
    if (typeof data.detail === 'string') return data.detail;
    if (Array.isArray(data)) return data[0] || fallback;
    const firstKey = Object.keys(data)[0];
    if (firstKey) {
      const val = data[firstKey];
      return Array.isArray(val) ? `${firstKey}: ${val[0]}` : String(val);
    }
    return fallback;
  };

  const loadShops = useCallback(async () => {
    if (!orgId) return;
    const seq = ++shopsReqSeq.current;
    setIsLoadingShops(true);
    try {
      const [shopsRes, membersRes] = await Promise.all([
        apiClient.get<Shop[]>(`/api/v1/organizations/${orgId}/shops/`),
        apiClient.get<OrganizationMember[]>(`/api/v1/organizations/${orgId}/members/`),
      ]);
      if (seq !== shopsReqSeq.current) return;
      setShops(shopsRes.data);
      setOrgMembers(membersRes.data.filter((m) => m.status === 'ACTIVE'));
      setShopsLoadedOrgId(orgId);
    } catch (err: any) {
      if (seq !== shopsReqSeq.current) return;
      setError(extractErr(err, 'Failed to load organization shops.'));
    } finally {
      if (seq === shopsReqSeq.current) setIsLoadingShops(false);
    }
  }, [orgId, setShops]);

  const loadShopDetails = useCallback(async () => {
    const seq = ++detailsReqSeq.current;
    if (!activeShop) {
      setBranches([]);
      setShopMembers([]);
      return;
    }
    setIsLoadingDetails(true);
    try {
      const [branchesRes, membersRes] = await Promise.all([
        apiClient.get<Branch[]>(`/api/v1/shops/${activeShop.id}/branches/`),
        apiClient.get<ShopMembership[]>(`/api/v1/shops/${activeShop.id}/members/`),
      ]);
      if (seq !== detailsReqSeq.current) return;
      setBranches(branchesRes.data);
      setShopMembers(membersRes.data);
    } catch (err: any) {
      if (seq !== detailsReqSeq.current) return;
      setError(extractErr(err, 'Failed to load shop details.'));
    } finally {
      if (seq === detailsReqSeq.current) setIsLoadingDetails(false);
    }
  }, [activeShop, setBranches]);

  const loadBranchStaff = useCallback(async () => {
    const seq = ++staffReqSeq.current;
    if (!activeShop || !activeBranch) {
      setBranchStaff([]);
      return;
    }
    try {
      const res = await apiClient.get<BranchAssignment[]>(
        `/api/v1/shops/${activeShop.id}/branches/${activeBranch.id}/staff/`
      );
      if (seq !== staffReqSeq.current) return;
      setBranchStaff(res.data);
    } catch (err: any) {
      if (seq !== staffReqSeq.current) return;
      setBranchStaff([]);
      setError(extractErr(err, 'Failed to load branch staff assignments.'));
    }
  }, [activeShop, activeBranch]);

  useEffect(() => {
    setError(null);
    setNotice(null);
    setOwnerMemId('');
    setAssignOrgMemId('');
    setAssignShopMemId('');
    setTransferTargetId('');
    loadShops();
  }, [loadShops]);

  useEffect(() => {
    setAssignOrgMemId('');
    setAssignShopMemId('');
    setTransferTargetId('');
    loadShopDetails();
  }, [loadShopDetails]);

  useEffect(() => {
    loadBranchStaff();
  }, [loadBranchStaff]);

  useEffect(() => {
    if (!navIntent || isLoadingShops || !orgId || shopsLoadedOrgId !== orgId) return;
    if (navIntent.organizationId && navIntent.organizationId !== orgId) return;
    if (navIntent.shopId) {
      const matched = shops.find((s) => s.id === navIntent.shopId);
      if (matched && activeShop?.id !== matched.id) {
        setActiveShop(matched);
      }
    }
    setActiveTab(navIntent.tab);
    onConsumeNavIntent?.();
  }, [
    navIntent,
    isLoadingShops,
    orgId,
    shopsLoadedOrgId,
    shops,
    activeShop,
    setActiveShop,
    setActiveTab,
    onConsumeNavIntent,
  ]);

  useEffect(() => {
    if (!activeShop || activeTab !== 'overview') return;
    const controller = new AbortController();
    let mounted = true;
    const range = getDefaultPastRange(30);
    setOverviewLoading(true);
    setOverviewUnavailable(null);

    apiClient
      .get<ShopAnalyticsResponse>(`/api/v1/shops/${activeShop.id}/analytics/`, {
        params: {
          date_from: range.dateFrom,
          date_to: range.dateTo,
          low_stock_threshold: 5,
          top_limit: 5,
        },
        signal: controller.signal,
      })
      .then((res) => {
        if (mounted) {
          setOverviewStats(res.data);
        }
      })
      .catch((err: unknown) => {
        if (!mounted || axios.isCancel(err)) return;
        setOverviewStats(null);
        const status = (err as { response?: { status?: number } })?.response?.status;
        if (status === 403) {
          setOverviewUnavailable('Live sales analytics are restricted to managers/owners.');
        } else {
          setOverviewUnavailable('Live summary metrics could not be loaded right now.');
        }
      })
      .finally(() => {
        if (mounted) setOverviewLoading(false);
      });

    return () => {
      mounted = false;
      controller.abort();
    };
  }, [activeShop, activeTab]);

  const handleCreateShop = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!orgId || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, any> = {
        name: shopName,
        code: shopCode,
      };
      if (ownerMemId) {
        payload.owner_membership_id = ownerMemId;
      }
      const res = await apiClient.post<Shop>(`/api/v1/organizations/${orgId}/shops/`, payload);
      upsertShop(res.data);
      setActiveShop(res.data);
      setShopName('');
      setShopCode('');
      setOwnerMemId('');
      setShowCreateShop(false);
      setNotice(`Shop "${res.data.name}" created in PENDING_SETUP status.`);
    } catch (err: any) {
      setError(extractErr(err, 'Unable to create shop.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleShopLifecycle = async (action: 'activate' | 'deactivate' | 'reactivate') => {
    if (!activeShop || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const res = await apiClient.post<Shop>(`/api/v1/shops/${activeShop.id}/${action}/`, {});
      upsertShop(res.data);
      await loadShopDetails();
      setNotice(`Shop status updated to ${res.data.status}.`);
    } catch (err: any) {
      setError(extractErr(err, `Failed to ${action} shop.`));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleTransferOwnership = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeShop || !transferTargetId || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${activeShop.id}/transfer-ownership/`, {
        target_organization_membership_id: transferTargetId,
      });
      setTransferTargetId('');
      await loadShopDetails();
      setNotice('Shop ownership granted/transferred successfully.');
    } catch (err: any) {
      setError(extractErr(err, 'Ownership transfer failed.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreateBranch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeShop || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const res = await apiClient.post<Branch>(`/api/v1/shops/${activeShop.id}/branches/`, {
        name: branchName,
        code: branchCode,
        city: branchCity,
      });
      setBranchName('');
      setBranchCode('');
      setBranchCity('');
      setShowCreateBranch(false);
      await loadShopDetails();
      setActiveBranch(res.data);
      setNotice(`Branch "${res.data.name}" created.`);
    } catch (err: any) {
      setError(extractErr(err, 'Unable to create branch.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSetPrimaryBranch = async (branchId: string) => {
    if (!activeShop || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${activeShop.id}/branches/${branchId}/set-primary/`, {});
      await loadShopDetails();
      setNotice('Primary branch updated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to promote primary branch.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeactivateBranch = async (branchId: string) => {
    if (!activeShop || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.delete(`/api/v1/shops/${activeShop.id}/branches/${branchId}/`);
      await loadShopDetails();
      setNotice('Branch deactivated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to deactivate branch.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleAssignShopMember = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeShop || !assignOrgMemId || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${activeShop.id}/members/`, {
        organization_membership_id: assignOrgMemId,
        role: assignShopRole,
      });
      setAssignOrgMemId('');
      await loadShopDetails();
      setNotice('Shop member assigned.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to assign shop member.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleAssignBranchStaff = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeShop || !activeBranch || !assignShopMemId || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${activeShop.id}/branches/${activeBranch.id}/staff/`,
        {
          shop_membership_id: assignShopMemId,
          role: assignBranchRole,
        }
      );
      setAssignShopMemId('');
      await loadBranchStaff();
      setNotice('Branch staff assigned.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to assign branch staff.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  if (!activeOrganization) {
    return null;
  }

  // Authoritative UI Role & Scope Capability Mirrors (Backend enforces strictly)
  const isOrgOwner = activeOrganization.role === 'OWNER';
  const isOrgAdmin = activeOrganization.role === 'ADMIN';
  const canCreateShop = isOrgOwner || isOrgAdmin;

  const isShopOwner = activeShop?.my_shop_role === 'SHOP_OWNER';
  const isOwnerTier = isOrgOwner || isShopOwner;
  const isAllBranchesShopManager =
    activeShop?.my_shop_role === 'SHOP_MANAGER' && activeShop?.my_shop_scope === 'ALL_BRANCHES';
  const isShopWideManager = isOwnerTier || isOrgAdmin || isAllBranchesShopManager;

  const isShopOperational = activeShop?.status !== 'SUSPENDED' && activeShop?.status !== 'INACTIVE';
  const canMutateShopOperational = Boolean(isShopWideManager && isShopOperational);

  const isCurrentBranchManager = Boolean(
    activeBranch &&
    user &&
    activeShop?.my_shop_role === 'SHOP_MANAGER' &&
    branchStaff.some(
      (ba) => ba.user_id === user.id && ba.role === 'BRANCH_MANAGER' && ba.status === 'ACTIVE'
    )
  );
  const canManageActiveBranchStaff = Boolean(
    activeBranch && isShopOperational && (isShopWideManager || isCurrentBranchManager)
  );

  const isAllBranchesShopStaff =
    activeShop?.my_shop_role === 'SHOP_STAFF' && activeShop?.my_shop_scope === 'ALL_BRANCHES';
  const canOperateCurrentBranchPOS = Boolean(
    activeShop?.status === 'ACTIVE' &&
    activeBranch?.status === 'ACTIVE' &&
    (isShopWideManager ||
      isAllBranchesShopStaff ||
      (branchStaff.some(
        (ba) =>
          ba.user_id === user?.id &&
          ba.status === 'ACTIVE' &&
          (ba.role === 'BRANCH_MANAGER' || ba.role === 'BRANCH_STAFF')
      ) &&
        (activeShop?.my_shop_role === 'SHOP_MANAGER' ||
          activeShop?.my_shop_role === 'SHOP_STAFF')))
  );

  // Assignable role lists gated by caller privilege tier
  const assignableShopRoles: ShopRole[] = isOwnerTier
    ? ['SHOP_STAFF', 'SHOP_VIEWER', 'SHOP_MANAGER', 'SHOP_OWNER']
    : isOrgAdmin
      ? ['SHOP_STAFF', 'SHOP_VIEWER', 'SHOP_MANAGER']
      : ['SHOP_STAFF', 'SHOP_VIEWER'];

  const assignableBranchRoles: BranchRole[] = isShopWideManager
    ? ['BRANCH_STAFF', 'BRANCH_VIEWER', 'BRANCH_MANAGER']
    : ['BRANCH_STAFF', 'BRANCH_VIEWER'];

  return (
    <div className="space-y-5">
      {/* Header Row & Shop Selector */}
      <div className="r1-surface p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h3 className="text-base sm:text-lg font-bold text-ink-900 flex items-center gap-2">
              <Store className="w-5 h-5 text-brand-600" />
              Shops &amp; Branches Workspace
            </h3>
            <p className="text-xs text-ink-500 mt-0.5">
              Select a storefront to manage live operations, catalog, inventory, POS, and fulfillment.
            </p>
          </div>
          {canCreateShop && (
            <button
              onClick={() => setShowCreateShop((v) => !v)}
              disabled={isSubmitting}
              className="r1-btn-primary text-xs"
            >
              <Plus className="w-4 h-4" />
              New Shop
            </button>
          )}
        </div>

        {error && (
          <div role="alert" className="mt-4 p-3 bg-rose-50 border border-rose-200 text-rose-800 text-xs font-medium rounded-xl">
            {error}
          </div>
        )}
        {notice && (
          <div className="mt-4 p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-medium rounded-xl">
            {notice}
          </div>
        )}

        {/* Create Shop Form */}
        {showCreateShop && canCreateShop && (
          <form onSubmit={handleCreateShop} className="mt-5 p-4 bg-stone-50/80 rounded-xl border border-stone-200 space-y-3 r1-enter">
            <div className="text-xs font-bold uppercase tracking-wider text-ink-700">
              Create New Shop (Starts in PENDING_SETUP)
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <input
                type="text"
                required
                value={shopName}
                onChange={(e) => setShopName(e.target.value)}
                placeholder="Shop Name (e.g., Apex Casuals)"
                className="r1-input text-sm"
              />
              <input
                type="text"
                required
                value={shopCode}
                onChange={(e) => setShopCode(e.target.value)}
                placeholder="Shop Code (e.g., APX-CAS)"
                className="r1-input text-sm uppercase font-mono"
              />
              <select
                value={ownerMemId}
                onChange={(e) => setOwnerMemId(e.target.value)}
                className="r1-input text-sm"
              >
                <option value="">
                  {isOrgAdmin
                    ? 'Select Org Owner (or leave Pending Owner)'
                    : 'Default: Assign Myself as SHOP_OWNER'}
                </option>
                {orgMembers
                  .filter((m) => (isOrgAdmin ? m.role === 'OWNER' : true))
                  .map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.user.email} ({m.role})
                    </option>
                  ))}
              </select>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowCreateShop(false)}
                disabled={isSubmitting}
                className="r1-btn-secondary text-xs"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="r1-btn-primary text-xs"
              >
                {isSubmitting ? 'Creating...' : 'Create Shop'}
              </button>
            </div>
          </form>
        )}

        {/* Shops Selector Cards */}
        {isLoadingShops ? (
          <div className="mt-5 grid grid-cols-1 md:grid-cols-3 gap-3">
            <SkeletonBlock className="h-20" />
            <SkeletonBlock className="h-20" />
            <SkeletonBlock className="h-20" />
          </div>
        ) : shops.length === 0 ? (
          <div className="mt-5">
            <EmptyState
              icon={<Store className="w-5 h-5" />}
              title="No shops created in this organization yet"
              description="Create your first shop to configure branches, products, inventory, and point-of-sale operations."
            />
          </div>
        ) : (
          <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
            {shops.map((shop) => {
              const selected = activeShop?.id === shop.id;
              return (
                <button
                  key={shop.id}
                  type="button"
                  onClick={() => setActiveShop(shop)}
                  className={`text-left p-4 rounded-xl border transition-all duration-150 ${
                    selected
                      ? 'border-brand-600 bg-brand-50/50 ring-1 ring-brand-600 shadow-card'
                      : 'border-stone-200 hover:border-stone-300 bg-white hover:shadow-card'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-sm text-ink-900 truncate">{shop.name}</span>
                    <StatusBadge status={shop.status} />
                  </div>
                  <div className="text-xs text-ink-500 mt-1.5 flex items-center justify-between">
                    <span>
                      Code: <span className="font-mono text-ink-700">{shop.code}</span>
                    </span>
                    <span className="r1-tabular">{shop.branches_count} branch(es)</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Selected Shop Management Canvas */}
      {activeShop && (
        <div className="r1-surface p-5 sm:p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-stone-200/80 pb-4">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h4 className="text-lg font-bold text-ink-900">{activeShop.name}</h4>
                <StatusBadge status={activeShop.status} />
              </div>
              <p className="text-xs text-ink-500 mt-1">
                Slug: <span className="font-mono">{activeShop.slug}</span> ·{' '}
                {activeShop.is_marketplace_enabled ? 'Marketplace Enabled' : 'Private SaaS Only'}
                {activeBranch ? (
                  <>
                    {' '}
                    · Active Branch: <strong className="text-ink-700">{activeBranch.name}</strong>
                  </>
                ) : null}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(['overview', 'analytics', 'branches', 'staff', 'catalog', 'inventory', 'purchasing', 'pos', 'customers', 'marketplace', 'orders', 'payments', 'mall-leases'] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setActiveTab(tab)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-lg capitalize transition-all duration-150 ${
                    activeTab === tab
                      ? 'bg-brand-600 text-white shadow-sm'
                      : 'text-ink-500 hover:text-ink-900 hover:bg-stone-100'
                  }`}
                >
                  {tab === 'pos'
                    ? 'POS'
                    : tab === 'orders'
                    ? 'Online Orders'
                    : tab === 'mall-leases'
                    ? 'Mall Leases'
                    : tab}
                </button>
              ))}
            </div>
          </div>

          {activeShop.status === 'SUSPENDED' && (
            <div className="p-3.5 bg-rose-50 border border-rose-200 rounded-xl flex items-center text-xs font-medium text-rose-800">
              <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
              This shop is suspended by platform administration and cannot be modified or activated by tenant users.
            </div>
          )}

          {isLoadingDetails && (
            <div className="flex items-center text-xs text-ink-500">
              <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin text-brand-600" />
              Refreshing shop data...
            </div>
          )}

          {activeTab === 'overview' && (
            <div className="space-y-6 r1-enter">
              {/* Quick Operational Launchpad */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  {
                    tab: 'pos' as const,
                    title: 'Open POS Register',
                    sub: activeBranch ? `Branch ${activeBranch.code}` : 'Checkout & returns',
                    icon: <ShoppingCart className="w-4 h-4 text-brand-700" />,
                  },
                  {
                    tab: 'catalog' as const,
                    title: 'Product Catalog',
                    sub: 'SKUs, barcodes & serials',
                    icon: <Package className="w-4 h-4 text-brand-700" />,
                  },
                  {
                    tab: 'inventory' as const,
                    title: 'Stock & Transfers',
                    sub: 'Receipts & adjustments',
                    icon: <Boxes className="w-4 h-4 text-brand-700" />,
                  },
                  {
                    tab: 'orders' as const,
                    title: 'Online Orders',
                    sub: 'Pack, dispatch & returns',
                    icon: <ClipboardList className="w-4 h-4 text-brand-700" />,
                  },
                ].map((q) => (
                  <button
                    key={q.tab}
                    type="button"
                    onClick={() => setActiveTab(q.tab)}
                    className="group p-3.5 rounded-xl border border-stone-200 bg-canvas/50 hover:bg-white hover:border-brand-300 hover:shadow-card text-left transition-all duration-150 flex items-start justify-between gap-2"
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="w-8 h-8 rounded-lg bg-brand-50 border border-brand-100 flex items-center justify-center">
                        {q.icon}
                      </div>
                      <div className="text-xs font-bold text-ink-900 pt-1">{q.title}</div>
                      <div className="text-[11px] text-ink-500 truncate">{q.sub}</div>
                    </div>
                    <ArrowUpRight className="w-3.5 h-3.5 text-ink-400 group-hover:text-brand-700 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform shrink-0" />
                  </button>
                ))}
              </div>

              {/* Live 30-Day Shop KPIs & Revenue Chart */}
              {overviewLoading && !overviewStats ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                  <SkeletonBlock className="h-24" />
                  <SkeletonBlock className="h-24" />
                  <SkeletonBlock className="h-24" />
                  <SkeletonBlock className="h-24" />
                </div>
              ) : overviewStats ? (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <h5 className="text-xs font-bold uppercase tracking-wider text-ink-500 flex items-center gap-1.5">
                      <BarChart3 className="w-3.5 h-3.5 text-brand-600" />
                      Last 30 Days Performance ({overviewStats.period.date_from} → {overviewStats.period.date_to})
                    </h5>
                    <button
                      type="button"
                      onClick={() => setActiveTab('analytics')}
                      className="text-xs font-semibold text-brand-700 hover:underline inline-flex items-center gap-1"
                    >
                      Full Analytics
                      <ArrowUpRight className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    <KpiCard
                      label="Net Omnichannel Sales"
                      value={formatMoney(overviewStats.overview.net_sales_amount, overviewStats.shop.currency || activeShop.currency)}
                      subtext={`${formatCount(overviewStats.overview.total_transactions_count)} transactions · ${formatCount(overviewStats.overview.total_units_sold)} units`}
                      tone="brand"
                      icon={<TrendingUp className="w-4 h-4" />}
                    />
                    <KpiCard
                      label="Gross Realized Sales"
                      value={formatMoney(overviewStats.overview.realized_sales_amount, overviewStats.shop.currency || activeShop.currency)}
                      subtext={`POS ${overviewStats.overview.pos_share_pct}% · Online ${overviewStats.overview.marketplace_share_pct}%`}
                      tone="green"
                      icon={<ShoppingCart className="w-4 h-4" />}
                    />
                    <KpiCard
                      label="Inventory Retail Value"
                      value={formatMoney(overviewStats.inventory.retail_valuation_amount, overviewStats.shop.currency || activeShop.currency)}
                      subtext={`${formatCount(overviewStats.inventory.total_on_hand_units)} on-hand (${formatCount(overviewStats.inventory.total_available_units)} avail)`}
                      icon={<Boxes className="w-4 h-4" />}
                    />
                    <KpiCard
                      label="Stock Alerts"
                      value={`${formatCount(overviewStats.inventory.low_stock_variants_count)} low / ${formatCount(overviewStats.inventory.out_of_stock_variants_count)} OOS`}
                      subtext={`Low stock threshold ≤ ${overviewStats.inventory.low_stock_threshold} units`}
                      tone={overviewStats.inventory.out_of_stock_variants_count > 0 ? 'red' : overviewStats.inventory.low_stock_variants_count > 0 ? 'amber' : 'default'}
                      icon={<AlertTriangle className="w-4 h-4" />}
                    />
                  </div>

                  <div className="p-4 bg-white border border-stone-200 rounded-xl">
                    <TrendSvgBarChart
                      title="30-Day Omnichannel Revenue Trend (POS vs Marketplace)"
                      items={(overviewStats.daily_sales_trend || []).map((pt): TrendBarItem => ({
                        label: pt.date,
                        primaryValue: Number(pt.pos_sales_amount) || 0,
                        secondaryValue: Number(pt.marketplace_orders_amount) || 0,
                        tooltip: `${pt.date} · POS ${formatMoney(pt.pos_sales_amount, activeShop.currency)} · Online ${formatMoney(pt.marketplace_orders_amount, activeShop.currency)}`,
                      }))}
                      primaryLabel="POS Sales"
                      secondaryLabel="Marketplace"
                      valueFormatter={(v) => formatMoney(v, activeShop.currency)}
                    />
                  </div>
                </div>
              ) : overviewUnavailable ? (
                <div className="p-3.5 bg-stone-50 border border-stone-200 rounded-xl text-xs text-ink-500">
                  {overviewUnavailable}
                </div>
              ) : null}

              {/* Lifecycle & Ownership Governance */}
              {isOwnerTier && activeShop.status !== 'SUSPENDED' && (
                <div className="pt-4 border-t border-stone-200/80 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h5 className="text-xs font-bold uppercase tracking-wider text-ink-700">
                        Shop Lifecycle &amp; Ownership
                      </h5>
                      <p className="text-xs text-ink-500">
                        Control storefront availability or transfer SHOP_OWNER responsibility.
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {activeShop.status === 'PENDING_SETUP' && (
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => {
                            void handleShopLifecycle('activate').then(() =>
                              toast.success('Shop activated', `${activeShop.name} is now ACTIVE.`)
                            );
                          }}
                          className="r1-btn-primary text-xs"
                        >
                          <CheckCircle2 className="w-4 h-4" />
                          Activate Shop
                        </button>
                      )}
                      {activeShop.status === 'ACTIVE' && (
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => handleShopLifecycle('deactivate')}
                          className="r1-btn-secondary text-xs text-rose-700 border-rose-200 hover:bg-rose-50"
                        >
                          <PowerOff className="w-4 h-4" />
                          Deactivate Shop
                        </button>
                      )}
                      {activeShop.status === 'INACTIVE' && (
                        <button
                          type="button"
                          disabled={isSubmitting}
                          onClick={() => handleShopLifecycle('reactivate')}
                          className="inline-flex items-center gap-1.5 px-3 py-2 bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold rounded-lg disabled:opacity-50"
                        >
                          <RefreshCw className="w-4 h-4" />
                          Reopen for Setup
                        </button>
                      )}
                    </div>
                  </div>

                  <form
                    onSubmit={handleTransferOwnership}
                    className="p-3.5 bg-stone-50/80 rounded-xl border border-stone-200 flex flex-wrap items-center gap-3"
                  >
                    <span className="text-xs font-semibold text-ink-700">
                      Transfer / Assign SHOP_OWNER:
                    </span>
                    <select
                      value={transferTargetId}
                      onChange={(e) => setTransferTargetId(e.target.value)}
                      className="r1-input w-auto text-xs py-1.5"
                    >
                      <option value="">Select active organization member...</option>
                      {orgMembers.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.user.email} ({m.role})
                        </option>
                      ))}
                    </select>
                    <button
                      type="submit"
                      disabled={!transferTargetId || isSubmitting}
                      className="r1-btn-primary text-xs py-1.5"
                    >
                      {isSubmitting ? 'Saving...' : 'Grant Owner Role'}
                    </button>
                  </form>
                </div>
              )}
            </div>
          )}

          {activeTab === 'branches' && (
            <div className="space-y-4">
              <div className="flex justify-between items-center">
                <h5 className="text-sm font-semibold text-gray-800 flex items-center">
                  <GitBranch className="w-4 h-4 mr-1.5 text-brand-600" />
                  Branches ({branches.length})
                </h5>
                {canMutateShopOperational && (
                  <button
                    type="button"
                    disabled={isSubmitting}
                    onClick={() => setShowCreateBranch((v) => !v)}
                    className="inline-flex items-center px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
                  >
                    <Plus className="w-3.5 h-3.5 mr-1" />
                    Add Branch
                  </button>
                )}
              </div>

              {showCreateBranch && canMutateShopOperational && (
                <form
                  onSubmit={handleCreateBranch}
                  className="p-4 bg-gray-50 rounded-lg border border-gray-200 grid grid-cols-1 md:grid-cols-4 gap-3"
                >
                  <input
                    type="text"
                    required
                    value={branchName}
                    onChange={(e) => setBranchName(e.target.value)}
                    placeholder="Branch Name"
                    className="px-3 py-1.5 border border-gray-300 rounded-lg text-sm"
                  />
                  <input
                    type="text"
                    required
                    value={branchCode}
                    onChange={(e) => setBranchCode(e.target.value)}
                    placeholder="Code (e.g. BLR-01)"
                    className="px-3 py-1.5 border border-gray-300 rounded-lg text-sm uppercase"
                  />
                  <input
                    type="text"
                    value={branchCity}
                    onChange={(e) => setBranchCity(e.target.value)}
                    placeholder="City"
                    className="px-3 py-1.5 border border-gray-300 rounded-lg text-sm"
                  />
                  <button
                    type="submit"
                    disabled={isSubmitting}
                    className="px-3 py-1.5 bg-brand-600 text-white text-sm rounded-lg hover:bg-brand-700 disabled:opacity-50"
                  >
                    {isSubmitting ? 'Saving...' : 'Create Branch'}
                  </button>
                </form>
              )}

              <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg">
                {branches.length === 0 ? (
                  <div className="p-4 text-sm text-gray-500">No branches configured yet.</div>
                ) : (
                  branches.map((b) => (
                    <div
                      key={b.id}
                      onClick={() => setActiveBranch(b)}
                      className={`p-3 flex items-center justify-between cursor-pointer ${activeBranch?.id === b.id ? 'bg-brand-50/30' : 'hover:bg-gray-50'
                        }`}
                    >
                      <div>
                        <div className="font-medium text-sm text-gray-900 flex items-center space-x-2">
                          <span>{b.name}</span>
                          {b.is_primary && (
                            <span className="inline-flex items-center px-2 py-0.5 text-[11px] bg-brand-50 text-brand-700 border border-brand-200 rounded-full">
                              <Star className="w-3 h-3 mr-1" />
                              Primary
                            </span>
                          )}
                          <span
                            className={`px-2 py-0.5 text-[11px] rounded-full border ${STATUS_BADGE[b.status] || STATUS_BADGE.INACTIVE
                              }`}
                          >
                            {b.status}
                          </span>
                        </div>
                        <div className="text-xs text-gray-500">
                          Code: <span className="font-mono">{b.code}</span>
                          {b.city ? ` · ${b.city}` : ''}
                        </div>
                      </div>
                      {canMutateShopOperational && (
                        <div className="flex items-center space-x-2">
                          {!b.is_primary && b.status === 'ACTIVE' && (
                            <button
                              type="button"
                              disabled={isSubmitting}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSetPrimaryBranch(b.id);
                              }}
                              className="px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-100 disabled:opacity-50"
                            >
                              Set Primary
                            </button>
                          )}
                          {b.status === 'ACTIVE' && !b.is_primary && (
                            <button
                              type="button"
                              disabled={isSubmitting}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleDeactivateBranch(b.id);
                              }}
                              className="px-2.5 py-1 text-xs text-red-600 border border-red-200 rounded-lg hover:bg-red-50 disabled:opacity-50"
                            >
                              Deactivate
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {activeTab === 'staff' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {/* Shop Staff Roster */}
              <div className="space-y-3">
                <h5 className="text-sm font-semibold text-gray-800 flex items-center">
                  <Users className="w-4 h-4 mr-1.5 text-brand-600" />
                  Shop Members ({shopMembers.length})
                </h5>
                {canMutateShopOperational && (
                  <form onSubmit={handleAssignShopMember} className="flex flex-wrap gap-2">
                    <select
                      value={assignOrgMemId}
                      onChange={(e) => setAssignOrgMemId(e.target.value)}
                      className="flex-1 px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
                    >
                      <option value="">Org Member...</option>
                      {orgMembers.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.user.email}
                        </option>
                      ))}
                    </select>
                    <select
                      value={assignShopRole}
                      onChange={(e) => setAssignShopRole(e.target.value as ShopRole)}
                      className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
                    >
                      {assignableShopRoles.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                    <button
                      type="submit"
                      disabled={!assignOrgMemId || isSubmitting}
                      className="px-3 py-1.5 bg-brand-600 text-white text-xs rounded-lg disabled:opacity-50"
                    >
                      Assign
                    </button>
                  </form>
                )}

                <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg">
                  {shopMembers.map((m) => (
                    <div key={m.id} className="p-2.5 flex justify-between items-center text-xs">
                      <div>
                        <div className="font-medium text-gray-900">{m.email}</div>
                        <div className="text-gray-500">{m.scope}</div>
                      </div>
                      <span className="px-2 py-0.5 bg-gray-100 rounded font-medium">{m.role}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Branch Staff Assignments */}
              <div className="space-y-3">
                <h5 className="text-sm font-semibold text-gray-800 flex items-center">
                  <UserCheck className="w-4 h-4 mr-1.5 text-brand-600" />
                  Branch Staff {activeBranch ? `(${activeBranch.name})` : ''}
                </h5>
                {activeBranch ? (
                  <>
                    {canManageActiveBranchStaff && (
                      <form onSubmit={handleAssignBranchStaff} className="flex flex-wrap gap-2">
                        <select
                          value={assignShopMemId}
                          onChange={(e) => setAssignShopMemId(e.target.value)}
                          className="flex-1 px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
                        >
                          <option value="">Shop Member...</option>
                          {shopMembers
                            .filter((m) => m.status === 'ACTIVE')
                            .map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.email} ({m.role})
                              </option>
                            ))}
                        </select>
                        <select
                          value={assignBranchRole}
                          onChange={(e) => setAssignBranchRole(e.target.value as BranchRole)}
                          className="px-2.5 py-1.5 border border-gray-300 rounded-lg text-xs bg-white"
                        >
                          {assignableBranchRoles.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                        <button
                          type="submit"
                          disabled={!assignShopMemId || isSubmitting}
                          className="px-3 py-1.5 bg-brand-600 text-white text-xs rounded-lg disabled:opacity-50"
                        >
                          Assign
                        </button>
                      </form>
                    )}
                    <div className="divide-y divide-gray-200 border border-gray-200 rounded-lg">
                      {branchStaff.length === 0 ? (
                        <div className="p-3 text-xs text-gray-500">No explicit branch assignments.</div>
                      ) : (
                        branchStaff.map((ba) => (
                          <div key={ba.id} className="p-2.5 flex justify-between items-center text-xs">
                            <span className="font-medium text-gray-900">{ba.email}</span>
                            <span className="px-2 py-0.5 bg-gray-100 rounded font-medium">{ba.role}</span>
                          </div>
                        ))
                      )}
                    </div>
                  </>
                ) : (
                  <div className="p-3 text-xs text-gray-500 border border-gray-200 rounded-lg">
                    Select a branch in the Branches tab to view branch-specific assignments.
                  </div>
                )}
              </div>
            </div>
          )}

          {activeTab === 'catalog' && (
            <CatalogWorkspace
              shop={activeShop}
              canManageCatalog={Boolean(
                isShopWideManager &&
                activeShop.status !== 'INACTIVE' &&
                activeShop.status !== 'SUSPENDED'
              )}
              canManageImages={Boolean(
                (isShopWideManager &&
                  activeShop.status !== 'INACTIVE' &&
                  activeShop.status !== 'SUSPENDED') ||
                (activeShop.status === 'ACTIVE' &&
                  shopMembers.some(
                    (m) =>
                      m.user_id === user?.id &&
                      m.status === 'ACTIVE' &&
                      m.role === 'SHOP_STAFF'
                  ))
              )}
            />
          )}

          {activeTab === 'inventory' && (
            <InventoryWorkspace
              shop={activeShop}
              branches={branches}
              activeBranch={activeBranch}
              isShopWideManager={isShopWideManager}
              isCurrentBranchManager={isCurrentBranchManager}
              onSelectBranch={setActiveBranch}
            />
          )}

          {activeTab === 'purchasing' && (
            <PurchasingWorkspace
              shop={activeShop}
              branches={branches}
              activeBranch={activeBranch}
              isShopWideManager={isShopWideManager}
              isCurrentBranchManager={isCurrentBranchManager}
            />
          )}

          {activeTab === 'pos' && (
            <POSWorkspace
              shop={activeShop}
              branches={branches}
              activeBranch={activeBranch}
              canOperatePOS={canOperateCurrentBranchPOS}
              isCurrentBranchManager={isShopWideManager || isCurrentBranchManager}
              onSelectBranch={setActiveBranch}
            />
          )}

            {activeTab === 'customers' && (
            <CustomersWorkspace
              shop={activeShop}
              branches={branches}
              activeBranch={activeBranch}
              canOperateCustomers={Boolean(
                activeShop.status === 'ACTIVE' &&
                (isShopWideManager ||
                  isAllBranchesShopStaff ||
                  canOperateCurrentBranchPOS)
              )}
              isCustomerManager={Boolean(isShopWideManager || isCurrentBranchManager)}
            />
          )}

          {activeTab === 'marketplace' && (
            <SellerMarketplaceWorkspace
              shop={activeShop}
              branches={branches}
              canManageMarketplace={Boolean(
                isShopWideManager && activeShop.status === 'ACTIVE'
              )}
              isOwnerTier={Boolean(isOwnerTier)}
              onShopUpdated={(updated) => {
                upsertShop(updated);
                setActiveShop(updated);
              }}
            />
          )}

          {activeTab === 'orders' && (
            <SellerOrdersWorkspace
              shop={activeShop}
              canCancelOrders={Boolean(
                activeShop.status === 'ACTIVE' &&
                (isShopWideManager || isCurrentBranchManager || isOwnerTier)
              )}
            />
          )}

          {activeTab === 'payments' && (
            <SellerPaymentsWorkspace
              shop={activeShop}
              canManageShop={Boolean(
                activeShop.status === 'ACTIVE' && (isShopWideManager || isOwnerTier)
              )}
            />
          )}

          {activeTab === 'mall-leases' && (
            <ShopMallLeasesPanel
              shop={activeShop}
              branches={branches}
              canManageLeases={Boolean(
                activeShop.status === 'ACTIVE' && (isShopWideManager || isOwnerTier)
              )}
            />
          )}

          {activeTab === 'analytics' && (
            <ShopAnalyticsDashboard
              key={activeShop.id}
              shop={activeShop}
              branches={branches}
            />
          )}
        </div>
      )}
    </div>
  );
};
