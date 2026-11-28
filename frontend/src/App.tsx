import React, { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient, bootstrapAuthSession, logoutSession } from './services/api';
import { User } from './features/auth/types';
import { useAuthStore } from './features/auth/useAuthStore';
import { LoginForm } from './features/auth/LoginForm';
import { RegisterForm } from './features/auth/RegisterForm';
import { OrganizationSwitcher } from './features/auth/OrganizationSwitcher';
import { ShopSwitcher } from './features/shops/ShopSwitcher';
import { ShopsWorkspace } from './features/shops/ShopsWorkspace';
import { TenantSubscriptionPanel } from './features/shops/TenantSubscriptionPanel';
import { MallWorkspace } from './features/mall/MallWorkspace';
import { MarketplaceStorefront } from './features/marketplace/MarketplaceStorefront';
import { PlatformAdminWorkspace } from './features/platform-admin/PlatformAdminWorkspace';
import { useCartStore } from './features/marketplace/useCartStore';
import { NotificationBell } from './features/notifications/NotificationBell';
import { NotificationsInbox } from './features/notifications/NotificationsInbox';
import {
  MallNavIntent,
  MarketplaceNavIntent,
  NotificationItem,
  SaasNavIntent,
} from './features/notifications/types';
import { useNotificationStore } from './features/notifications/useNotificationStore';
import { canNavigateNotification, isValidUuid } from './features/notifications/utils';
import { ShieldCheck, ShieldAlert, LogOut, Store, Briefcase, Building2 } from 'lucide-react';

type AppMode = 'saas' | 'malls' | 'marketplace' | 'platform' | 'notifications';

const resolveModeFromPathname = (pathname: string): AppMode => {
  if (pathname.startsWith('/marketplace')) return 'marketplace';
  if (pathname.startsWith('/malls')) return 'malls';
  if (pathname.startsWith('/platform')) return 'platform';
  if (pathname.startsWith('/notifications')) return 'notifications';
  return 'saas';
};

export const App: React.FC = () => {
  const { user, isAuthenticated, setUser, setActiveOrganization, activeOrganization } = useAuthStore();
  const resetCart = useCartStore((s) => s.reset);
  const resetNotifications = useNotificationStore((s) => s.reset);
  const [isRegister, setIsRegister] = useState(false);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [hydratingAuth, setHydratingAuth] = useState(true);
  const [mode, setMode] = useState<AppMode>(() => resolveModeFromPathname(window.location.pathname));
  const [showAuthPrompt, setShowAuthPrompt] = useState(false);
  const [saasNavIntent, setSaasNavIntent] = useState<SaasNavIntent | null>(null);
  const [mallNavIntent, setMallNavIntent] = useState<MallNavIntent | null>(null);
  const [marketplaceNavIntent, setMarketplaceNavIntent] = useState<MarketplaceNavIntent | null>(null);
  const navNonceRef = useRef(0);

  const consumeSaasNavIntent = useCallback(() => setSaasNavIntent(null), []);
  const consumeMallNavIntent = useCallback(() => setMallNavIntent(null), []);
  const consumeMarketplaceNavIntent = useCallback(() => setMarketplaceNavIntent(null), []);

  const isPlatformOperator = Boolean(isAuthenticated && user?.is_platform_operator && user?.platform_role);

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

  const handleSwitchMode = (next: AppMode) => {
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
  };

  const handleLogout = async () => {
    await logoutSession();
    resetCart();
    resetNotifications();
    setSaasNavIntent(null);
    setMallNavIntent(null);
    setMarketplaceNavIntent(null);
    if (mode === 'notifications' || mode === 'platform') {
      setMode('saas');
      if (window.location.pathname !== '/') {
        window.history.pushState({}, '', '/');
      }
    }
  };

  const handleNavigateNotification = (notif: NotificationItem) => {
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
        setSaasNavIntent({
          tab: notif.action_route === 'SHOP_ORDERS' ? 'orders' : 'mall-leases',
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
  };

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-2 focus:bg-brand-600 focus:text-white focus:rounded-lg focus:text-xs focus:font-semibold"
      >
        Skip to main content
      </a>
      {/* Top Navigation Bar */}
      <header className="bg-white border-b border-gray-200 px-6 py-3 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center space-x-3">
          <div className="w-8 h-8 rounded-lg bg-brand-600 flex items-center justify-center text-white font-bold text-lg">
            R
          </div>
          <div>
            <h1 className="text-lg font-bold leading-tight">RetailOne</h1>
            <p className="text-xs text-gray-500">Retail SaaS, Marketplace & Mall Ecosystem</p>
          </div>
        </div>

        <nav aria-label="Primary navigation" className="flex items-center space-x-2">
          <button
            type="button"
            aria-current={mode === 'marketplace' ? 'page' : undefined}
            onClick={() => handleSwitchMode('marketplace')}
            className={`inline-flex items-center px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              mode === 'marketplace'
                ? 'bg-brand-600 text-white'
                : 'text-gray-700 hover:bg-gray-100 border border-gray-200'
            }`}
          >
            <Store className="w-4 h-4 mr-1.5" />
            Marketplace
          </button>
          <button
            type="button"
            aria-current={mode === 'saas' ? 'page' : undefined}
            onClick={() => handleSwitchMode('saas')}
            className={`inline-flex items-center px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              mode === 'saas'
                ? 'bg-brand-600 text-white'
                : 'text-gray-700 hover:bg-gray-100 border border-gray-200'
            }`}
          >
            <Briefcase className="w-4 h-4 mr-1.5" />
            Business SaaS
          </button>
          <button
            type="button"
            aria-current={mode === 'malls' ? 'page' : undefined}
            onClick={() => handleSwitchMode('malls')}
            className={`inline-flex items-center px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              mode === 'malls'
                ? 'bg-brand-600 text-white'
                : 'text-gray-700 hover:bg-gray-100 border border-gray-200'
            }`}
          >
            <Building2 className="w-4 h-4 mr-1.5" />
            Malls
          </button>
          {isPlatformOperator && (
            <button
              type="button"
              aria-current={mode === 'platform' ? 'page' : undefined}
              onClick={() => handleSwitchMode('platform')}
              className={`inline-flex items-center px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                mode === 'platform'
                  ? 'bg-brand-600 text-white'
                  : 'text-gray-700 hover:bg-gray-100 border border-gray-200'
              }`}
            >
              <ShieldCheck className="w-4 h-4 mr-1.5" />
              Platform Admin
            </button>
          )}
        </nav>

        {isAuthenticated && user ? (
          <div className="flex items-center space-x-3 sm:space-x-4">
            {(mode === 'saas' || mode === 'malls') && (
              <>
                <OrganizationSwitcher />
                {mode === 'saas' && <ShopSwitcher />}
              </>
            )}

            <NotificationBell
              isInboxOpen={mode === 'notifications'}
              onOpenInbox={() => handleSwitchMode('notifications')}
              onNavigateNotification={handleNavigateNotification}
            />

            <div className="text-right">
              <div className="text-sm font-semibold">{user.first_name || user.email}</div>
              <div className="text-xs text-gray-500">{user.email}</div>
            </div>

            <button
              type="button"
              onClick={() => {
                void handleLogout();
              }}
              title="Sign Out"
              aria-label="Sign out"
              className="p-2 text-gray-500 hover:text-red-600 rounded-lg hover:bg-gray-100 transition-colors"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setShowAuthPrompt(true)}
            className="px-3 py-1.5 text-sm font-medium text-brand-700 border border-brand-200 rounded-lg hover:bg-brand-50"
          >
            Sign In / Register
          </button>
        )}
      </header>

      {/* Main Content Area */}
      <main id="main-content" className="max-w-6xl mx-auto p-6">
        {hydratingAuth && !isAuthenticated ? (
          <div className="flex items-center justify-center py-16 text-sm text-gray-500">
            Restoring session...
          </div>
        ) : mode === 'marketplace' && (!showAuthPrompt || isAuthenticated) ? (
          <MarketplaceStorefront
            onRequireAuth={() => setShowAuthPrompt(true)}
            navIntent={marketplaceNavIntent}
            onConsumeNavIntent={consumeMarketplaceNavIntent}
          />
        ) : !isAuthenticated ? (
          <div className="flex flex-col items-center justify-center py-12">
            {authNotice && !isRegister && (
              <div className="w-full max-w-md mb-4 p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm rounded-lg">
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
            {mode === 'marketplace' && (
              <button
                type="button"
                onClick={() => setShowAuthPrompt(false)}
                className="mt-4 text-xs text-gray-500 hover:underline"
              >
                Back to Public Marketplace Storefront
              </button>
            )}
          </div>
        ) : mode === 'notifications' ? (
          <NotificationsInbox onNavigateNotification={handleNavigateNotification} />
        ) : mode === 'platform' ? (
          isPlatformOperator ? (
            <PlatformAdminWorkspace />
          ) : (
            <div className="bg-white border border-red-200 rounded-xl p-8 text-center space-y-3 shadow-sm max-w-lg mx-auto my-8">
              <ShieldAlert className="w-8 h-8 text-red-600 mx-auto" />
              <h2 className="text-lg font-bold text-gray-900">403 — Platform Access Denied</h2>
              <p className="text-sm text-gray-600">
                Your account does not hold active RetailOne Platform Operator authorization.
              </p>
              <button
                type="button"
                onClick={() => handleSwitchMode('saas')}
                className="px-4 py-2 bg-brand-600 hover:bg-brand-700 text-white text-sm font-medium rounded-lg"
              >
                Return to Business Workspace
              </button>
            </div>
          )
        ) : (
          <div className="space-y-6">
            {/* Active Organization Dashboard Card */}
            <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
              <div className="flex items-center justify-between border-b border-gray-100 pb-4 mb-4">
                <div>
                  <h2 className="text-xl font-bold text-gray-900">
                    {activeOrganization ? activeOrganization.organization_name : 'Consumer Account / No Organization'}
                  </h2>
                  <p className="text-sm text-gray-500">
                    Tenant ID: {activeOrganization?.organization_id || 'N/A'}
                  </p>
                </div>

                {activeOrganization && (
                  <span className="inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-brand-50 text-brand-700 border border-brand-200">
                    <ShieldCheck className="w-3.5 h-3.5 mr-1" />
                    Role: {activeOrganization.role}
                  </span>
                )}
              </div>

              {/* Multi-Tenant Role Isolation Explanation */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mt-6">
                <div className="p-4 bg-gray-50 rounded-lg border border-gray-100">
                  <div className="text-xs text-gray-500 font-medium">Your Role in this Tenant</div>
                  <div className="text-lg font-bold text-gray-900 mt-1">
                    {activeOrganization?.role || 'Consumer'}
                  </div>
                  <p className="text-xs text-gray-500 mt-1">
                    Roles are organization-scoped, not global.
                  </p>
                </div>

                <div className="p-4 bg-gray-50 rounded-lg border border-gray-100">
                  <div className="text-xs text-gray-500 font-medium">Tenant Status</div>
                  <div className="text-lg font-bold text-green-700 mt-1">
                    {activeOrganization?.status || 'Active'}
                  </div>
                  <p className="text-xs text-gray-500 mt-1">Validated server-side on every request.</p>
                </div>

                <div className="p-4 bg-gray-50 rounded-lg border border-gray-100">
                  <div className="text-xs text-gray-500 font-medium">Total Memberships</div>
                  <div className="text-lg font-bold text-gray-900 mt-1">
                    {user?.memberships?.length || 0} Organizations
                  </div>
                  <p className="text-xs text-gray-500 mt-1">Switch tenants using the top navigation.</p>
                </div>
              </div>

              {activeOrganization && mode === 'saas' && (
                <TenantSubscriptionPanel organizationId={activeOrganization.organization_id} />
              )}
            </div>

            {activeOrganization &&
              (mode === 'malls' ? (
                <MallWorkspace
                  navIntent={mallNavIntent}
                  onConsumeNavIntent={consumeMallNavIntent}
                />
              ) : (
                <ShopsWorkspace
                  navIntent={saasNavIntent}
                  onConsumeNavIntent={consumeSaasNavIntent}
                />
              ))}
          </div>
        )}
      </main>
    </div>
  );
};

export default App;
