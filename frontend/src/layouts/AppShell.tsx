import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  Briefcase,
  Building2,
  ChevronDown,
  ChevronRight,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  ShieldCheck,
  Store,
  User as UserIcon,
  X,
} from 'lucide-react';
import { User, UserMembershipSummary } from '../features/auth/types';
import { OrganizationSwitcher } from '../features/auth/OrganizationSwitcher';
import { ShopSwitcher } from '../features/shops/ShopSwitcher';
import { Shop } from '../features/shops/types';
import { NotificationBell } from '../features/notifications/NotificationBell';
import { NotificationItem } from '../features/notifications/types';
import { CommandAction, CommandPalette } from '../components/ui/CommandPalette';
import { SAAS_TAB_META, SaasTabKey } from './navigationMeta';
import { ToastViewport } from '../components/ui/ToastViewport';

export type AppMode = 'saas' | 'malls' | 'marketplace' | 'platform' | 'notifications';

interface AppShellProps {
  mode: AppMode;
  onSwitchMode: (next: AppMode) => void;
  saasTab: SaasTabKey;
  onSelectSaasTab: (tab: SaasTabKey) => void;
  isAuthenticated: boolean;
  user: User | null;
  activeOrganization: UserMembershipSummary | null;
  activeShop: Shop | null;
  isPlatformOperator: boolean;
  onRequireAuth: () => void;
  onLogout: () => void;
  onNavigateNotification: (notif: NotificationItem) => void;
  children: React.ReactNode;
}

const MODE_LABELS: Record<AppMode, string> = {
  saas: 'Business SaaS',
  marketplace: 'Marketplace',
  malls: 'Mall Ecosystem',
  platform: 'Platform Governance',
  notifications: 'Notifications',
};

const SAAS_GROUPS = ['Overview', 'Operations', 'Inventory', 'Channels', 'Organization'] as const;

export const AppShell: React.FC<AppShellProps> = ({
  mode,
  onSwitchMode,
  saasTab,
  onSelectSaasTab,
  isAuthenticated,
  user,
  activeOrganization,
  activeShop,
  isPlatformOperator,
  onRequireAuth,
  onLogout,
  onNavigateNotification,
  children,
}) => {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const profileRef = useRef<HTMLDivElement | null>(null);

  // Global Cmd/Ctrl+K shortcut for Command Palette
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // Close profile dropdown on outside click or Escape
  useEffect(() => {
    if (!profileOpen) return;
    const handleClick = (e: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) {
        setProfileOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setProfileOpen(false);
    };
    document.addEventListener('mousedown', handleClick);
    document.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleClick);
      document.removeEventListener('keydown', handleEsc);
    };
  }, [profileOpen]);

  const toggleGroup = (group: string) => {
    setCollapsedGroups((prev) => ({ ...prev, [group]: !prev[group] }));
  };

  const commandActions: CommandAction[] = useMemo(() => {
    const base: CommandAction[] = [
      {
        id: 'mode-marketplace',
        label: 'Marketplace Storefront',
        group: 'Ecosystem Pillars',
        keywords: 'shop buy storefront cart catalog public',
        icon: <Store className="w-4 h-4" />,
        onSelect: () => onSwitchMode('marketplace'),
      },
      {
        id: 'mode-saas',
        label: 'Business SaaS Workspace',
        group: 'Ecosystem Pillars',
        keywords: 'business org shops workspace pos',
        icon: <Briefcase className="w-4 h-4" />,
        onSelect: () => onSwitchMode('saas'),
      },
      {
        id: 'mode-malls',
        label: 'Mall Ecosystem',
        group: 'Ecosystem Pillars',
        keywords: 'malls floors units leases occupancy',
        icon: <Building2 className="w-4 h-4" />,
        onSelect: () => onSwitchMode('malls'),
      },
    ];

    if (isAuthenticated) {
      base.push({
        id: 'mode-notifications',
        label: 'Notifications Inbox',
        group: 'Account',
        keywords: 'alerts inbox unread',
        icon: <Bell className="w-4 h-4" />,
        onSelect: () => onSwitchMode('notifications'),
      });
    }

    if (isPlatformOperator) {
      base.push({
        id: 'mode-platform',
        label: 'Platform Governance',
        group: 'Administration',
        keywords: 'admin kyc plans subscriptions audit logs',
        icon: <ShieldCheck className="w-4 h-4" />,
        onSelect: () => onSwitchMode('platform'),
      });
    }

    if (isAuthenticated && activeOrganization && activeShop) {
      for (const item of SAAS_TAB_META) {
        const Icon = item.icon;
        base.push({
          id: `saas-${item.id}`,
          label: item.label,
          group: `Shop: ${activeShop.name}`,
          keywords: `${item.group} ${item.id} ${activeShop.name}`,
          icon: <Icon className="w-4 h-4" />,
          onSelect: () => {
            onSwitchMode('saas');
            onSelectSaasTab(item.id);
          },
        });
      }
    }

    return base;
  }, [
    isAuthenticated,
    isPlatformOperator,
    activeOrganization,
    activeShop,
    onSwitchMode,
    onSelectSaasTab,
  ]);

  const activeSaasTabMeta = SAAS_TAB_META.find((t) => t.id === saasTab);

  const renderSidebarBody = (isMobile: boolean) => {
    const collapsed = !isMobile && sidebarCollapsed;

    const pillarButtons: Array<{
      id: AppMode;
      label: string;
      icon: React.ReactNode;
      visible: boolean;
    }> = [
      {
        id: 'saas',
        label: 'Business SaaS',
        icon: <Briefcase className="w-4 h-4 shrink-0" />,
        visible: true,
      },
      {
        id: 'marketplace',
        label: 'Marketplace',
        icon: <Store className="w-4 h-4 shrink-0" />,
        visible: true,
      },
      {
        id: 'malls',
        label: 'Malls',
        icon: <Building2 className="w-4 h-4 shrink-0" />,
        visible: true,
      },
      {
        id: 'platform',
        label: 'Platform Admin',
        icon: <ShieldCheck className="w-4 h-4 shrink-0" />,
        visible: isPlatformOperator,
      },
    ];

    return (
      <div className="flex flex-col h-full bg-rail text-white select-none">
        {/* Brand Header */}
        <div className="h-16 px-3.5 flex items-center justify-between border-b border-rail-border shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-brand-600 flex items-center justify-center text-white font-extrabold text-sm tracking-tight shadow-sm shrink-0">
              R1
            </div>
            {!collapsed && (
              <div className="min-w-0">
                <div className="text-sm font-bold tracking-tight text-white truncate">RetailOne</div>
                <div className="text-[11px] text-emerald-300/75 truncate">Commerce OS</div>
              </div>
            )}
          </div>
          {isMobile ? (
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="Close navigation menu"
              className="p-1.5 text-stone-400 hover:text-white hover:bg-rail-elevated rounded-lg"
            >
              <X className="w-4 h-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setSidebarCollapsed((c) => !c)}
              title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              className="p-1.5 text-stone-400 hover:text-white hover:bg-rail-elevated rounded-lg transition-colors"
            >
              {collapsed ? (
                <PanelLeftOpen className="w-4 h-4" />
              ) : (
                <PanelLeftClose className="w-4 h-4" />
              )}
            </button>
          )}
        </div>

        {/* Navigation Links */}
        <nav
          aria-label={isMobile ? 'Mobile primary navigation' : 'Primary navigation'}
          className="flex-1 overflow-y-auto px-2.5 py-4 space-y-5"
        >
          <div>
            {!collapsed && (
              <div className="px-2.5 mb-2 text-[10px] font-semibold uppercase tracking-wider text-stone-400">
                Ecosystem
              </div>
            )}
            <div className="space-y-1">
              {pillarButtons
                .filter((p) => p.visible)
                .map((pillar) => {
                  const active = mode === pillar.id;
                  return (
                    <button
                      key={pillar.id}
                      type="button"
                      title={collapsed ? pillar.label : undefined}
                      aria-current={active ? 'page' : undefined}
                      onClick={() => {
                        onSwitchMode(pillar.id);
                        if (isMobile) setMobileMenuOpen(false);
                      }}
                      className={`group relative w-full flex items-center ${
                        collapsed ? 'justify-center px-2' : 'justify-start px-3'
                      } py-2 rounded-xl text-xs font-semibold transition-all duration-150 ${
                        active
                          ? 'bg-brand-600 text-white shadow-sm'
                          : 'text-stone-300 hover:text-white hover:bg-rail-elevated'
                      }`}
                    >
                      {pillar.icon}
                      {!collapsed && <span className="ml-2.5 truncate">{pillar.label}</span>}
                    </button>
                  );
                })}
            </div>
          </div>

          {/* Shop Section Tree when inside Business SaaS */}
          {mode === 'saas' && isAuthenticated && activeOrganization && activeShop && (
            <div className="pt-3 border-t border-rail-border space-y-3">
              {!collapsed && (
                <div className="px-2.5 flex items-center justify-between">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 truncate">
                    {activeShop.name}
                  </span>
                  <span className="text-[10px] font-mono text-emerald-300/80">{activeShop.code}</span>
                </div>
              )}

              {SAAS_GROUPS.map((groupName) => {
                const groupItems = SAAS_TAB_META.filter((item) => item.group === groupName);
                const isGroupCollapsed = Boolean(collapsedGroups[groupName]);

                return (
                  <div key={groupName} className="space-y-0.5">
                    {!collapsed && (
                      <button
                        type="button"
                        onClick={() => toggleGroup(groupName)}
                        className="w-full flex items-center justify-between px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-stone-400 hover:text-stone-200 transition-colors"
                      >
                        <span>{groupName}</span>
                        {isGroupCollapsed ? (
                          <ChevronRight className="w-3 h-3" />
                        ) : (
                          <ChevronDown className="w-3 h-3" />
                        )}
                      </button>
                    )}

                    {(!isGroupCollapsed || collapsed) &&
                      groupItems.map((item) => {
                        const Icon = item.icon;
                        const active = saasTab === item.id;
                        return (
                          <button
                            key={item.id}
                            type="button"
                            title={collapsed ? `${groupName}: ${item.label}` : undefined}
                            onClick={() => {
                              onSelectSaasTab(item.id);
                              if (isMobile) setMobileMenuOpen(false);
                            }}
                            className={`w-full flex items-center ${
                              collapsed ? 'justify-center px-2' : 'justify-start px-3'
                            } py-1.5 rounded-lg text-xs font-medium transition-all duration-150 ${
                              active
                                ? 'bg-rail-elevated text-emerald-300 border border-emerald-500/30'
                                : 'text-stone-300/90 hover:text-white hover:bg-rail-elevated/70 border border-transparent'
                            }`}
                          >
                            <Icon className="w-3.5 h-3.5 shrink-0" />
                            {!collapsed && <span className="ml-2.5 truncate">{item.label}</span>}
                          </button>
                        );
                      })}
                  </div>
                );
              })}
            </div>
          )}
        </nav>

        {/* Bottom Sidebar Footer */}
        <div className="p-2.5 border-t border-rail-border shrink-0">
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            title="Quick search (Ctrl+K)"
            className={`w-full flex items-center ${
              collapsed ? 'justify-center px-2' : 'justify-between px-3'
            } py-2 rounded-xl bg-rail-elevated hover:bg-rail-border text-stone-300 text-xs transition-colors`}
          >
            <span className="flex items-center gap-2">
              <Search className="w-3.5 h-3.5 text-emerald-400" />
              {!collapsed && <span>Quick Jump</span>}
            </span>
            {!collapsed && (
              <kbd className="px-1.5 py-0.5 text-[10px] font-mono bg-rail text-stone-400 rounded border border-rail-border">
                ⌘K
              </kbd>
            )}
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className="min-h-screen flex bg-canvas text-ink-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-2 focus:bg-brand-600 focus:text-white focus:rounded-lg focus:text-xs focus:font-semibold"
      >
        Skip to main content
      </a>

      {/* Persistent Desktop Sidebar */}
      <aside
        className={`hidden lg:block shrink-0 transition-all duration-200 ${
          sidebarCollapsed ? 'w-[72px]' : 'w-64'
        }`}
      >
        <div className="sticky top-0 h-screen">{renderSidebarBody(false)}</div>
      </aside>

      {/* Mobile Navigation Drawer */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-40 lg:hidden flex r1-fade-in"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div
            className="fixed inset-0 bg-rail/60 backdrop-blur-[2px]"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div className="relative w-72 max-w-[85vw] h-full shadow-popover r1-drawer-in">
            {renderSidebarBody(true)}
          </div>
        </div>
      )}

      {/* Main Content Shell */}
      <div className="flex-1 min-w-0 flex flex-col">
        {/* Top Context & Utility Header */}
        <header className="sticky top-0 z-30 h-16 bg-white/90 backdrop-blur-md border-b border-stone-200/90 px-4 sm:px-6 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              className="lg:hidden p-2 -ml-1 text-ink-700 hover:bg-stone-100 rounded-lg transition-colors"
            >
              <Menu className="w-5 h-5" />
            </button>

            {/* Mobile brand pill */}
            <div className="flex lg:hidden items-center gap-2 shrink-0">
              <span className="w-7 h-7 rounded-lg bg-brand-600 text-white font-bold text-xs flex items-center justify-center">
                R1
              </span>
              <span className="font-bold text-sm text-ink-900">RetailOne</span>
            </div>

            {/* Dynamic Breadcrumbs */}
            <div className="hidden sm:flex items-center gap-1.5 text-xs text-ink-500 min-w-0">
              <span className="font-semibold text-ink-900 shrink-0">{MODE_LABELS[mode]}</span>
              {mode === 'saas' && activeOrganization && (
                <>
                  <ChevronRight className="w-3.5 h-3.5 text-ink-400 shrink-0" />
                  <span className="truncate max-w-[140px]">
                    {activeOrganization.organization_name}
                  </span>
                </>
              )}
              {mode === 'saas' && activeShop && (
                <>
                  <ChevronRight className="w-3.5 h-3.5 text-ink-400 shrink-0" />
                  <span className="truncate max-w-[140px] font-medium text-ink-700">
                    {activeShop.name}
                  </span>
                </>
              )}
              {mode === 'saas' && activeShop && activeSaasTabMeta && (
                <>
                  <ChevronRight className="w-3.5 h-3.5 text-ink-400 shrink-0" />
                  <span className="px-2 py-0.5 rounded-md bg-brand-50 text-brand-800 font-semibold truncate">
                    {activeSaasTabMeta.label}
                  </span>
                </>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              aria-label="Search workspaces"
              className="hidden md:inline-flex items-center gap-2 px-2.5 py-1.5 text-xs text-ink-500 bg-stone-100/80 hover:bg-stone-100 border border-stone-200 rounded-lg transition-colors"
            >
              <Search className="w-3.5 h-3.5" />
              <span>Quick Jump</span>
              <kbd className="text-[10px] font-mono text-ink-400">⌘K</kbd>
            </button>

            {isAuthenticated && user ? (
              <>
                {(mode === 'saas' || mode === 'malls') && (
                  <div className="hidden xl:flex items-center gap-2">
                    <OrganizationSwitcher />
                    {mode === 'saas' && <ShopSwitcher />}
                  </div>
                )}

                <NotificationBell
                  isInboxOpen={mode === 'notifications'}
                  onOpenInbox={() => onSwitchMode('notifications')}
                  onNavigateNotification={onNavigateNotification}
                />

                {/* User Profile Dropdown */}
                <div ref={profileRef} className="relative">
                  <button
                    type="button"
                    onClick={() => setProfileOpen((o) => !o)}
                    aria-expanded={profileOpen}
                    aria-haspopup="menu"
                    className="flex items-center gap-2 pl-2 pr-2.5 py-1.5 rounded-xl border border-stone-200 bg-white hover:bg-stone-50 transition-colors"
                  >
                    <span className="w-7 h-7 rounded-lg bg-brand-600/10 text-brand-800 font-bold text-xs flex items-center justify-center shrink-0">
                      {(user.first_name?.[0] || user.email[0] || 'U').toUpperCase()}
                    </span>
                    <div className="hidden sm:block text-left leading-tight max-w-[165px]">
                      <div className="text-xs font-semibold text-ink-900 truncate">
                        {user.first_name
                          ? `${user.first_name} ${user.last_name || ''}`.trim()
                          : user.email}
                      </div>
                      <div className="text-[11px] text-ink-500 truncate">{user.email}</div>
                    </div>
                    <ChevronDown className="w-3.5 h-3.5 text-ink-400 shrink-0" />
                  </button>

                  {profileOpen && (
                    <div
                      role="menu"
                      className="r1-modal-in absolute right-0 mt-2 w-64 bg-white border border-stone-200 rounded-xl shadow-popover p-2 z-50"
                    >
                      <div className="px-3 py-2 border-b border-stone-100">
                        <div className="text-xs font-semibold text-ink-900 truncate">
                          {user.first_name
                            ? `${user.first_name} ${user.last_name || ''}`.trim()
                            : 'RetailOne Member'}
                        </div>
                        <div className="text-[11px] text-ink-500 truncate">{user.email}</div>
                        {activeOrganization && (
                          <div className="mt-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-brand-50 text-brand-800 text-[10px] font-semibold">
                            <UserIcon className="w-2.5 h-2.5" />
                            {activeOrganization.role} · {activeOrganization.organization_name}
                          </div>
                        )}
                      </div>

                      <div className="py-1 space-y-0.5">
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setProfileOpen(false);
                            onSwitchMode('notifications');
                          }}
                          className="w-full flex items-center gap-2 px-3 py-2 text-xs font-medium text-ink-700 hover:bg-stone-50 rounded-lg"
                        >
                          <Bell className="w-3.5 h-3.5 text-ink-400" />
                          Notifications Inbox
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setProfileOpen(false);
                            onLogout();
                          }}
                          className="w-full flex items-center gap-2 px-3 py-2 text-xs font-medium text-rose-700 hover:bg-rose-50 rounded-lg"
                        >
                          <LogOut className="w-3.5 h-3.5" />
                          Sign Out
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </>
            ) : (
              <button type="button" onClick={onRequireAuth} className="r1-btn-primary text-xs py-1.5">
                Sign In / Register
              </button>
            )}
          </div>
        </header>

        {/* Compact Tenant Context Bar on smaller screens (below xl) */}
        {isAuthenticated && (mode === 'saas' || mode === 'malls') && (
          <div className="xl:hidden bg-white border-b border-stone-200 px-4 sm:px-6 py-2 flex flex-wrap items-center gap-2">
            <OrganizationSwitcher />
            {mode === 'saas' && <ShopSwitcher />}
          </div>
        )}

        {/* Main Workspace Canvas */}
        <main id="main-content" className="flex-1 w-full max-w-[1440px] mx-auto px-4 sm:px-6 py-6">
          <div className="r1-enter">{children}</div>
        </main>
      </div>

      <CommandPalette
        isOpen={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        actions={commandActions}
      />
      <ToastViewport />
    </div>
  );
};
