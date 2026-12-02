import React from 'react';
import { useAuthStore } from './useAuthStore';
import { Building2, ChevronDown } from 'lucide-react';

export const OrganizationSwitcher: React.FC = () => {
  const { user, activeOrganization, setActiveOrganization } = useAuthStore();

  const memberships = user?.memberships || [];

  if (memberships.length === 0) {
    return (
      <div className="inline-flex items-center gap-1.5 text-xs text-ink-500 bg-stone-100 border border-stone-200 px-3 py-1.5 rounded-lg">
        <Building2 className="w-3.5 h-3.5 text-ink-400" />
        <span>No Organization</span>
      </div>
    );
  }

  return (
    <div className="relative inline-flex items-center bg-white border border-stone-200 hover:border-stone-300 px-2.5 py-1.5 rounded-lg shadow-card transition-colors">
      <Building2 className="w-3.5 h-3.5 text-brand-600 mr-2 shrink-0" />
      <select
        aria-label="Active Organization"
        value={activeOrganization?.organization_id || ''}
        onChange={(e) => {
          const selected = memberships.find((m) => m.organization_id === e.target.value);
          setActiveOrganization(selected || null);
        }}
        className="appearance-none bg-transparent text-xs font-semibold text-ink-900 focus:outline-none cursor-pointer pr-5 max-w-[180px] truncate"
      >
        {memberships.map((m) => (
          <option key={m.organization_id} value={m.organization_id}>
            {m.organization_name} ({m.role})
          </option>
        ))}
      </select>
      <ChevronDown className="w-3.5 h-3.5 text-ink-400 pointer-events-none absolute right-2" />
    </div>
  );
};
