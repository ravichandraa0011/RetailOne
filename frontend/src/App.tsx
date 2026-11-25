import React, { useState } from 'react';
import { useAuthStore } from './features/auth/useAuthStore';
import { LoginForm } from './features/auth/LoginForm';
import { RegisterForm } from './features/auth/RegisterForm';
import { OrganizationSwitcher } from './features/auth/OrganizationSwitcher';
import { ShopSwitcher } from './features/shops/ShopSwitcher';
import { ShopsWorkspace } from './features/shops/ShopsWorkspace';
import { ShieldCheck, LogOut } from 'lucide-react';

export const App: React.FC = () => {
  const { user, isAuthenticated, logout, activeOrganization } = useAuthStore();
  const [isRegister, setIsRegister] = useState(false);

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      {/* Top Navigation Bar */}
      <header className="bg-white border-b border-gray-200 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center space-x-3">
          <div className="w-8 h-8 rounded-lg bg-brand-600 flex items-center justify-center text-white font-bold text-lg">
            R
          </div>
          <div>
            <h1 className="text-lg font-bold leading-tight">RetailOne</h1>
            <p className="text-xs text-gray-500">Retail SaaS, Marketplace & Mall Ecosystem</p>
          </div>
        </div>

        {isAuthenticated && user && (
          <div className="flex items-center space-x-4">
            <OrganizationSwitcher />
            <ShopSwitcher />

            <div className="text-right">
              <div className="text-sm font-semibold">{user.first_name || user.email}</div>
              <div className="text-xs text-gray-500">{user.email}</div>
            </div>

            <button
              onClick={logout}
              title="Sign Out"
              className="p-2 text-gray-500 hover:text-red-600 rounded-lg hover:bg-gray-100 transition-colors"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        )}
      </header>

      {/* Main Content Area */}
      <main className="max-w-6xl mx-auto p-6">
        {!isAuthenticated ? (
          <div className="flex flex-col items-center justify-center py-12">
            {isRegister ? (
              <RegisterForm
                onSuccess={() => setIsRegister(false)}
                onToggleLogin={() => setIsRegister(false)}
              />
            ) : (
              <LoginForm onToggleRegister={() => setIsRegister(true)} />
            )}
          </div>
        ) : (
          <div className="space-y-6">
            {/* Active Organization Dashboard Card */}
            <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
              <div className="flex items-center justify-between border-b border-gray-100 pb-4 mb-4">
                <div>
                  <h2 className="text-xl font-bold text-gray-900">
                    {activeOrganization ? activeOrganization.organization_name : 'No Organization Selected'}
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
                    {activeOrganization?.role || 'None'}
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
            </div>

            {activeOrganization && <ShopsWorkspace />}
          </div>
        )}
      </main>
    </div>
  );
};

export default App;
