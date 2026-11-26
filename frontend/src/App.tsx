import React, { useState } from 'react';
import { apiClient } from './services/api';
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
import { ShieldCheck, ShieldAlert, LogOut, Store, Briefcase, Building2 } from 'lucide-react';

export const App: React.FC = () => {
  const { user, isAuthenticated, setUser, logout, activeOrganization } = useAuthStore();
  const resetCart = useCartStore((s) => s.reset);
  const [isRegister, setIsRegister] = useState(false);
  const [mode, setMode] = useState<'saas' | 'malls' | 'marketplace' | 'platform'>(() => {
    if (window.location.pathname.startsWith('/marketplace')) return 'marketplace';
    if (window.location.pathname.startsWith('/malls')) return 'malls';
    if (window.location.pathname.startsWith('/platform')) return 'platform';
    return 'saas';
  });
  const [showAuthPrompt, setShowAuthPrompt] = useState(false);

  const isPlatformOperator = Boolean(isAuthenticated && user?.is_platform_operator && user?.platform_role);

  const handleSwitchMode = (next: 'saas' | 'malls' | 'marketplace' | 'platform') => {
    if (next === 'platform' && !isPlatformOperator) {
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

  const handleLogout = () => {
    resetCart();
    logout();
  };

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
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

        <div className="flex items-center space-x-2">
          <button
            type="button"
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
        </div>

        {isAuthenticated && user ? (
          <div className="flex items-center space-x-4">
            {(mode === 'saas' || mode === 'malls') && (
              <>
                <OrganizationSwitcher />
                {mode === 'saas' && <ShopSwitcher />}
              </>
            )}

            <div className="text-right">
              <div className="text-sm font-semibold">{user.first_name || user.email}</div>
              <div className="text-xs text-gray-500">{user.email}</div>
            </div>

            <button
              onClick={handleLogout}
              title="Sign Out"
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
      <main className="max-w-6xl mx-auto p-6">
        {mode === 'marketplace' && (!showAuthPrompt || isAuthenticated) ? (
          <MarketplaceStorefront onRequireAuth={() => setShowAuthPrompt(true)} />
        ) : !isAuthenticated ? (
          <div className="flex flex-col items-center justify-center py-12">
            {isRegister ? (
              <RegisterForm
                onSuccess={() => {
                  setIsRegister(false);
                }}
                onToggleLogin={() => setIsRegister(false)}
              />
            ) : (
              <LoginForm onToggleRegister={() => setIsRegister(true)} />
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

            {activeOrganization && (mode === 'malls' ? <MallWorkspace /> : <ShopsWorkspace />)}
          </div>
        )}
      </main>
    </div>
  );
};

export default App;
