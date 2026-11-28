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
} from 'lucide-react';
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
import { SaasNavIntent } from '../notifications/types';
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
  navIntent = null,
  onConsumeNavIntent,
}) => {
  const { user, activeOrganization } = useAuthStore();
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
  const [activeTab, setActiveTab] = useState<'overview' | 'analytics' | 'branches' | 'staff' | 'catalog' | 'inventory' | 'purchasing' | 'pos' | 'customers' | 'marketplace' | 'orders' | 'payments' | 'mall-leases'>('overview');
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
    onConsumeNavIntent,
  ]);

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
    <div className="space-y-6">
      {/* Header Row & Create Shop Action */}
      <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h3 className="text-lg font-bold text-gray-900 flex items-center">
              <Store className="w-5 h-5 mr-2 text-brand-600" />
              Shops &amp; Branches Workspace
            </h3>
            <p className="text-sm text-gray-500">
              Manage merchant shops, primary physical branches, and scoped staff assignments.
            </p>
          </div>
          {canCreateShop && (
            <button
              onClick={() => setShowCreateShop((v) => !v)}
              disabled={isSubmitting}
              className="inline-flex items-center px-3.5 py-2 bg-brand-600 hover:bg-brand-700 text-white text-sm font-medium rounded-lg transition-colors disabled:opacity-50"
            >
              <Plus className="w-4 h-4 mr-1.5" />
              New Shop
            </button>
          )}
        </div>

        {error && (
          <div className="mt-4 p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">
            {error}
          </div>
        )}
        {notice && (
          <div className="mt-4 p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg">
            {notice}
          </div>
        )}

        {/* Create Shop Form */}
        {showCreateShop && canCreateShop && (
          <form onSubmit={handleCreateShop} className="mt-5 p-4 bg-gray-50 rounded-lg border border-gray-200 space-y-3">
            <div className="text-sm font-semibold text-gray-800">
              Create New Shop (Starts in PENDING_SETUP)
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <input
                type="text"
                required
                value={shopName}
                onChange={(e) => setShopName(e.target.value)}
                placeholder="Shop Name (e.g., Apex Casuals)"
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm"
              />
              <input
                type="text"
                required
                value={shopCode}
                onChange={(e) => setShopCode(e.target.value)}
                placeholder="Shop Code (e.g., APX-CAS)"
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm uppercase"
              />
              <select
                value={ownerMemId}
                onChange={(e) => setOwnerMemId(e.target.value)}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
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
            <div className="flex justify-end space-x-2">
              <button
                type="button"
                onClick={() => setShowCreateShop(false)}
                disabled={isSubmitting}
                className="px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-200 rounded-lg disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="px-4 py-1.5 bg-brand-600 text-white text-sm font-medium rounded-lg hover:bg-brand-700 disabled:opacity-50"
              >
                {isSubmitting ? 'Creating...' : 'Create Shop'}
              </button>
            </div>
          </form>
        )}

        {/* Shops List */}
        {isLoadingShops ? (
          <div className="mt-5 flex items-center text-sm text-gray-500">
            <Loader2 className="w-4 h-4 mr-2 animate-spin" />
            Loading shops...
          </div>
        ) : (
          shops.length > 0 && (
            <div className="mt-5 grid grid-cols-1 md:grid-cols-3 gap-3">
              {shops.map((shop) => (
                <button
                  key={shop.id}
                  type="button"
                  onClick={() => setActiveShop(shop)}
                  className={`text-left p-4 rounded-lg border transition-all ${activeShop?.id === shop.id
                      ? 'border-brand-600 bg-brand-50/40 ring-1 ring-brand-600'
                      : 'border-gray-200 hover:border-gray-300 bg-white'
                    }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-sm text-gray-900">{shop.name}</span>
                    <span
                      className={`px-2 py-0.5 text-[11px] font-semibold rounded-full border ${STATUS_BADGE[shop.status] || STATUS_BADGE.INACTIVE
                        }`}
                    >
                      {shop.status}
                    </span>
                  </div>
                  <div className="text-xs text-gray-500 mt-1">
                    Code: <span className="font-mono">{shop.code}</span> · {shop.branches_count} branch(es)
                  </div>
                </button>
              ))}
            </div>
          )
        )}
      </div>

      {/* Selected Shop Management Tabs */}
      {activeShop && (
        <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-gray-200 pb-4">
            <div>
              <div className="flex items-center space-x-2">
                <h4 className="text-lg font-bold text-gray-900">{activeShop.name}</h4>
                <span
                  className={`px-2.5 py-0.5 text-xs font-semibold rounded-full border ${STATUS_BADGE[activeShop.status] || STATUS_BADGE.INACTIVE
                    }`}
                >
                  {activeShop.status}
                </span>
              </div>
              <p className="text-xs text-gray-500 mt-0.5">
                Slug: <span className="font-mono">{activeShop.slug}</span> · Marketplace Opt-In:{' '}
                {activeShop.is_marketplace_enabled ? 'Enabled' : 'Disabled (Private SaaS)'}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {(['overview', 'analytics', 'branches', 'staff', 'catalog', 'inventory', 'purchasing', 'pos', 'customers', 'marketplace', 'orders', 'payments', 'mall-leases'] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setActiveTab(tab)}
                  className={`px-3 py-1.5 text-sm font-medium rounded-lg capitalize ${activeTab === tab
                      ? 'bg-brand-600 text-white'
                      : 'text-gray-600 hover:bg-gray-100'
                    }`}
                >
                  {tab === 'pos' ? 'POS' : tab === 'orders' ? 'Online Orders' : tab === 'mall-leases' ? 'Mall Leases' : tab}
                </button>
              ))}
            </div>
          </div>

          {activeShop.status === 'SUSPENDED' && (
            <div className="p-3 bg-red-50 border border-red-200 rounded-lg flex items-center text-sm text-red-800">
              <ShieldAlert className="w-4 h-4 mr-2 shrink-0" />
              This shop is suspended by platform administration and cannot be modified or activated by tenant users.
            </div>
          )}

          {isLoadingDetails && (
            <div className="flex items-center text-xs text-gray-500">
              <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />
              Refreshing shop data...
            </div>
          )}

          {activeTab === 'overview' && (
            <div className="space-y-4">
              {isOwnerTier && activeShop.status !== 'SUSPENDED' && (
                <div className="flex flex-wrap gap-2">
                  {activeShop.status === 'PENDING_SETUP' && (
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => handleShopLifecycle('activate')}
                      className="inline-flex items-center px-3 py-1.5 bg-green-600 hover:bg-green-700 text-white text-sm font-medium rounded-lg disabled:opacity-50"
                    >
                      <CheckCircle2 className="w-4 h-4 mr-1.5" />
                      Activate Shop
                    </button>
                  )}
                  {activeShop.status === 'ACTIVE' && (
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => handleShopLifecycle('deactivate')}
                      className="inline-flex items-center px-3 py-1.5 bg-gray-700 hover:bg-gray-800 text-white text-sm font-medium rounded-lg disabled:opacity-50"
                    >
                      <PowerOff className="w-4 h-4 mr-1.5" />
                      Deactivate Shop
                    </button>
                  )}
                  {activeShop.status === 'INACTIVE' && (
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => handleShopLifecycle('reactivate')}
                      className="inline-flex items-center px-3 py-1.5 bg-amber-600 hover:bg-amber-700 text-white text-sm font-medium rounded-lg disabled:opacity-50"
                    >
                      <RefreshCw className="w-4 h-4 mr-1.5" />
                      Reopen for Setup
                    </button>
                  )}
                </div>
              )}

              {isOwnerTier && activeShop.status !== 'SUSPENDED' && (
                <form
                  onSubmit={handleTransferOwnership}
                  className="p-4 bg-gray-50 rounded-lg border border-gray-200 flex flex-wrap items-center gap-3"
                >
                  <span className="text-xs font-semibold text-gray-700">Transfer / Assign SHOP_OWNER:</span>
                  <select
                    value={transferTargetId}
                    onChange={(e) => setTransferTargetId(e.target.value)}
                    className="px-3 py-1.5 border border-gray-300 rounded-lg text-sm bg-white"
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
                    className="px-3 py-1.5 bg-brand-600 text-white text-sm rounded-lg disabled:opacity-50"
                  >
                    {isSubmitting ? 'Saving...' : 'Grant Owner Role'}
                  </button>
                </form>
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
