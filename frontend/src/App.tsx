import React, { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient, bootstrapAuthSession, logoutSession } from './services/api';
import { User } from './features/auth/types';
import { useAuthStore } from './features/auth/useAuthStore';
import { LoginForm } from './features/auth/LoginForm';
import { RegisterForm } from './features/auth/RegisterForm';
import { ShopsWorkspace } from './features/shops/ShopsWorkspace';
import { TenantSubscriptionPanel } from './features/shops/TenantSubscriptionPanel';
import { useShopStore } from './features/shops/useShopStore';
import { MallWorkspace } from './features/mall/MallWorkspace';
import { MarketplaceStorefront } from './features/marketplace/MarketplaceStorefront';
import { PlatformAdminWorkspace } from './features/platform-admin/PlatformAdminWorkspace';
import { useCartStore } from './features/marketplace/useCartStore';
import { NotificationsInbox } from './features/notifications/NotificationsInbox';
import {
  MallNavIntent,
  MarketplaceNavIntent,
  NotificationItem,
  SaasNavIntent,
} from './features/notifications/types';
import { useNotificationStore } from './features/notifications/useNotificationStore';
import { canNavigateNotification, isValidUuid } from './features/notifications/utils';
import { AppMode, AppShell } from './layouts/AppShell';
import { SaasTabKey } from './layouts/navigationMeta';
import { EmptyState, StatusBadge } from './components/ui/Primitives';
import {
  ArrowLeft,
  Boxes,
  Building2,
  ChevronDown,
  ChevronUp,
  Layers,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  ShoppingCart,
  Store,
} from 'lucide-react';

const resolveModeFromPathname = (pathname: string): AppMode => {
  if (pathname.startsWith('/marketplace')) return 'marketplace';
  if (pathname.startsWith('/malls')) return 'malls';
  if (pathname.startsWith('/platform')) return 'platform';
  if (pathname.startsWith('/notifications')) return 'notifications';
  return 'saas';
};

export const App: React.FC = () => {
  const { user, isAuthenticated, setUser, setActiveOrganization, activeOrganization } = useAuthStore();
  const activeShop = useShopStore((s) => s.activeShop);
  const resetCart = useCartStore((s) => s.reset);
  const resetNotifications = useNotificationStore((s) => s.reset);

  const [isRegister, setIsRegister] = useState(false);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [hydratingAuth, setHydratingAuth] = useState(true);
  const [mode, setMode] = useState<AppMode>(() => resolveModeFromPathname(window.location.pathname));
  const [saasTab, setSaasTab] = useState<SaasTabKey>('overview');
  const [showOrgQuotas, setShowOrgQuotas] = useState(false);
  const [showAuthPrompt, setShowAuthPrompt] = useState(false);

  const [saasNavIntent, setSaasNavIntent] = useState<SaasNavIntent | null>(null);
  const [mallNavIntent, setMallNavIntent] = useState<MallNavIntent | null>(null);
  const [marketplaceNavIntent, setMarketplaceNavIntent] = useState<MarketplaceNavIntent | null>(null);
  const navNonceRef = useRef(0);

  const consumeSaasNavIntent = useCallback(() => setSaasNavIntent(null), []);
  const consumeMallNavIntent = useCallback(() => setMallNavIntent(null), []);
  const consumeMarketplaceNavIntent = useCallback(() => setMarketplaceNavIntent(null), []);

  const isPlatformOperator = Boolean(
    isAuthenticated && user?.is_platform_operator && user?.platform_role
  );

  useEffect(() => {
    let active = true;
    bootstrapAuthSession().finally(() => {
      if (active) setHydratingAuth(false);
    });
    const handlePopState = () => {
      setMode(resolveModeFromPathname(window.location.pathname));
    };
    window.addEventListener('popstate', handlePopState);
    return () => {
      active = false;
      window.removeEventListener('popstate', handlePopState);
    };
  }, []);

  const handleSwitchMode = useCallback(
    (next: AppMode) => {
      if (next === 'platform' && !isPlatformOperator) {
        return;
      }
      if (next === 'notifications' && !isAuthenticated) {
        return;
      }
      setMode(next);
      setShowAuthPrompt(false);
      const targetPath =
        next === 'marketplace'
          ? '/marketplace'
          : next === 'malls'
          ? '/malls'
          : next === 'platform'
          ? '/platform'
          : next === 'notifications'
          ? '/notifications'
          : '/';
      if (window.location.pathname !== targetPath) {
        window.history.pushState({}, '', targetPath);
      }
      if (next === 'platform' && isAuthenticated) {
        apiClient
          .get<User>('/api/v1/auth/me/')
          .then((res) => setUser(res.data))
          .catch(() => {});
      }
    },
    [isAuthenticated, isPlatformOperator, setUser]
  );

  const handleLogout = useCallback(async () => {
    await logoutSession();
    resetCart();
    resetNotifications();
    setSaasNavIntent(null);
    setMallNavIntent(null);
    setMarketplaceNavIntent(null);
    setSaasTab('overview');
    if (mode === 'notifications' || mode === 'platform') {
      setMode('saas');
      if (window.location.pathname !== '/') {
        window.history.pushState({}, '', '/');
      }
    }
  }, [mode, resetCart, resetNotifications]);

  const handleNavigateNotification = useCallback(
    (notif: NotificationItem) => {
      if (!isAuthenticated || !user || !canNavigateNotification(notif, user)) {
        return;
      }
      navNonceRef.current += 1;
      const nonce = navNonceRef.current;

      switch (notif.action_route) {
        case 'BUYER_ORDER_DETAIL': {
          setMarketplaceNavIntent({ view: 'orders', nonce });
          handleSwitchMode('marketplace');
          return;
        }

        case 'ORG_SUBSCRIPTION': {
          const targetOrg = user.memberships?.find(
            (m) => m.organization_id === notif.organization_id && m.status === 'ACTIVE'
          );
          if (!targetOrg) return;
          if (activeOrganization?.organization_id !== targetOrg.organization_id) {
            setActiveOrganization(targetOrg);
          }
          setShowOrgQuotas(true);
          handleSwitchMode('saas');
          return;
        }

        case 'SHOP_ORDERS':
        case 'SHOP_MALL_LEASES': {
          const targetOrg = user.memberships?.find(
            (m) => m.organization_id === notif.organization_id && m.status === 'ACTIVE'
          );
          if (!targetOrg) return;
          if (activeOrganization?.organization_id !== targetOrg.organization_id) {
            setActiveOrganization(targetOrg);
          }
          const rawShopId = notif.metadata?.shop_id;
          const nextTab = notif.action_route === 'SHOP_ORDERS' ? 'orders' : 'mall-leases';
          setSaasTab(nextTab);
          setSaasNavIntent({
            tab: nextTab,
            organizationId: targetOrg.organization_id,
            shopId: isValidUuid(rawShopId) ? rawShopId : null,
            nonce,
          });
          handleSwitchMode('saas');
          return;
        }

        case 'MALL_LEASES': {
          const targetOrg = user.memberships?.find(
            (m) => m.organization_id === notif.organization_id && m.status === 'ACTIVE'
          );
          if (!targetOrg) return;
          if (activeOrganization?.organization_id !== targetOrg.organization_id) {
            setActiveOrganization(targetOrg);
          }
          const rawMallId = notif.metadata?.mall_id;
          setMallNavIntent({
            tab: 'leases',
            organizationId: targetOrg.organization_id,
            mallId: isValidUuid(rawMallId) ? rawMallId : null,
            nonce,
          });
          handleSwitchMode('malls');
          return;
        }

        case 'PLATFORM_GOVERNANCE': {
          if (!isPlatformOperator) return;
          handleSwitchMode('platform');
          return;
        }
      }
    },
    [
      isAuthenticated,
      user,
      activeOrganization,
      setActiveOrganization,
      handleSwitchMode,
      isPlatformOperator,
    ]
  );

  const renderAuthGate = () => (
    <div className="py-6 sm:py-10 r1-enter">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-center max-w-5xl mx-auto">
        {/* Left: Product Value Architecture */}
        <div className="lg:col-span-6 space-y-6">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-brand-50 text-brand-800 border border-brand-200 text-xs font-semibold">
            RetailOne Unified Commerce OS
          </div>
          <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-ink-900 leading-tight">
            Built for multi-branch retail, marketplaces, and modern malls.
          </h1>
          <p className="text-sm text-ink-500 leading-relaxed max-w-lg">
            Operate autonomous store registers, track serialized garments from receipt to sale, manage
            mall leasing occupancy, and fulfill multi-vendor marketplace orders in one cohesive workspace.
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            {[
              {
                icon: <ShoppingCart className="w-4 h-4 text-brand-700" />,
                title: 'Fast Branch POS',
                desc: 'Barcode/QR scanning, serial assignment & inspected returns.',
              },
              {
                icon: <Boxes className="w-4 h-4 text-brand-700" />,
                title: 'Ledger Inventory',
                desc: 'Branch stock transfers, adjustments & atomic serial lifecycles.',
              },
              {
                icon: <Store className="w-4 h-4 text-brand-700" />,
                title: 'Multi-Vendor Storefront',
                desc: 'Optional marketplace listings with split-order tracking.',
              },
              {
                icon: <Building2 className="w-4 h-4 text-brand-700" />,
                title: 'Mall Digital Twin',
                desc: 'Floor & unit occupancy leases with strict tenant privacy walls.',
              },
            ].map((item) => (
              <div
                key={item.title}
                className="p-3.5 bg-white border border-stone-200/90 rounded-xl shadow-card flex items-start gap-3"
              >
                <div className="w-8 h-8 rounded-lg bg-brand-50 border border-brand-100 flex items-center justify-center shrink-0">
                  {item.icon}
                </div>
                <div>
                  <div className="text-xs font-bold text-ink-900">{item.title}</div>
                  <div className="text-[11px] text-ink-500 mt-0.5 leading-snug">{item.desc}</div>
                </div>
              </div>
            ))}
          </div>

          {mode === 'marketplace' && (
            <button
              type="button"
              onClick={() => setShowAuthPrompt(false)}
              className="r1-btn-secondary text-xs"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Public Marketplace Storefront
            </button>
          )}
        </div>

        {/* Right: Sign In / Register Panel */}
        <div className="lg:col-span-6 flex justify-center lg:justify-end">
          <div className="w-full max-w-md space-y-3">
            {authNotice && !isRegister && (
              <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-medium rounded-xl">
                {authNotice}
              </div>
            )}
            {isRegister ? (
              <RegisterForm
                onSuccess={() => {
                  setIsRegister(false);
                  setAuthNotice('Account created — please sign in.');
                }}
                onToggleLogin={() => setIsRegister(false)}
              />
            ) : (
              <LoginForm
                onToggleRegister={() => {
                  setAuthNotice(null);
                  setIsRegister(true);
                }}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <AppShell
      mode={mode}
      onSwitchMode={handleSwitchMode}
      saasTab={saasTab}
      onSelectSaasTab={setSaasTab}
      isAuthenticated={isAuthenticated}
      user={user}
      activeOrganization={activeOrganization}
      activeShop={activeShop}
      isPlatformOperator={isPlatformOperator}
      onRequireAuth={() => setShowAuthPrompt(true)}
      onLogout={() => void handleLogout()}
      onNavigateNotification={handleNavigateNotification}
    >
      {hydratingAuth && !isAuthenticated ? (
        <div className="flex flex-col items-center justify-center py-24 text-sm text-ink-500 gap-3">
          <Loader2 className="w-6 h-6 animate-spin text-brand-600" />
          <span>Restoring RetailOne session...</span>
        </div>
      ) : mode === 'marketplace' && (!showAuthPrompt || isAuthenticated) ? (
        <MarketplaceStorefront
          onRequireAuth={() => setShowAuthPrompt(true)}
          navIntent={marketplaceNavIntent}
          onConsumeNavIntent={consumeMarketplaceNavIntent}
        />
      ) : !isAuthenticated ? (
        renderAuthGate()
      ) : mode === 'notifications' ? (
        <NotificationsInbox onNavigateNotification={handleNavigateNotification} />
      ) : mode === 'platform' ? (
        isPlatformOperator ? (
          <PlatformAdminWorkspace />
        ) : (
          <div className="r1-surface border-rose-200 p-8 text-center space-y-3 max-w-lg mx-auto my-8">
            <div className="w-11 h-11 rounded-2xl bg-rose-50 border border-rose-200 flex items-center justify-center mx-auto">
              <ShieldAlert className="w-6 h-6 text-rose-600" />
            </div>
            <h2 className="text-lg font-bold text-ink-900">403 — Platform Access Denied</h2>
            <p className="text-sm text-ink-500">
              Your account does not hold active RetailOne Platform Operator authorization.
            </p>
            <button
              type="button"
              onClick={() => handleSwitchMode('saas')}
              className="r1-btn-primary"
            >
              Return to Business Workspace
            </button>
          </div>
        )
      ) : !activeOrganization ? (
        <div className="max-w-xl mx-auto my-10">
          <EmptyState
            icon={<Building2 className="w-5 h-5" />}
            title="Consumer Account / No Organization Selected"
            description="Your account has no active business organization membership. You can browse and order from the public Marketplace or join an organization."
            action={
              <button
                type="button"
                onClick={() => handleSwitchMode('marketplace')}
                className="r1-btn-primary text-xs"
              >
                <Store className="w-3.5 h-3.5" />
                Explore Marketplace
              </button>
            }
          />
        </div>
      ) : (
        <div className="space-y-5">
          {/* Streamlined Organization Context Strip */}
          <div className="r1-surface px-5 py-3.5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3 min-w-0">
                <div className="w-9 h-9 rounded-xl bg-brand-50 border border-brand-100 flex items-center justify-center text-brand-700 shrink-0">
                  <Layers className="w-4 h-4" />
                </div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-bold text-ink-900 truncate">
                      {activeOrganization.organization_name}
                    </h2>
                    <StatusBadge status={activeOrganization.status || 'ACTIVE'} />
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-stone-100 text-ink-700 border border-stone-200">
                      <ShieldCheck className="w-3 h-3 text-brand-600" />
                      {activeOrganization.role}
                    </span>
                  </div>
                  <p className="text-[11px] text-ink-500 mt-0.5 font-mono truncate">
                    Tenant ID: {activeOrganization.organization_id} ·{' '}
                    {user?.memberships?.length || 0} org membership(s)
                  </p>
                </div>
              </div>

              {mode === 'saas' && (
                <button
                  type="button"
                  onClick={() => setShowOrgQuotas((q) => !q)}
                  className="r1-btn-secondary text-xs py-1.5 px-3"
                >
                  {showOrgQuotas ? (
                    <>
                      Hide Plan &amp; Quotas
                      <ChevronUp className="w-3.5 h-3.5" />
                    </>
                  ) : (
                    <>
                      Plan &amp; Quotas
                      <ChevronDown className="w-3.5 h-3.5" />
                    </>
                  )}
                </button>
              )}
            </div>

            {mode === 'saas' && showOrgQuotas && (
              <div className="r1-enter">
                <TenantSubscriptionPanel organizationId={activeOrganization.organization_id} />
              </div>
            )}
          </div>

          {mode === 'malls' ? (
            <MallWorkspace navIntent={mallNavIntent} onConsumeNavIntent={consumeMallNavIntent} />
          ) : (
            <ShopsWorkspace
              activeTab={saasTab}
              onTabChange={setSaasTab}
              navIntent={saasNavIntent}
              onConsumeNavIntent={consumeSaasNavIntent}
            />
          )}
        </div>
      )}
    </AppShell>
  );
};

export default App;
