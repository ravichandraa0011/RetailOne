import React from 'react';
import { useAuthStore } from './useAuthStore';
import { Building2, ChevronDown } from 'lucide-react';

export const OrganizationSwitcher: React.FC = () => {
  const { user, activeOrganization, setActiveOrganization } = useAuthStore();

  const memberships = user?.memberships || [];

  if (memberships.length === 0) {
    return (
      <div className="flex items-center text-xs text-gray-500 bg-gray-100 px-3 py-1.5 rounded-lg">
        <Building2 className="w-4 h-4 mr-1.5 text-gray-400" />
        No Organization
      </div>
    );
  }

  return (
    <div className="relative inline-block text-left">
      <div className="flex items-center space-x-2 bg-white border border-gray-200 px-3 py-1.5 rounded-lg shadow-sm">
        <Building2 className="w-4 h-4 text-brand-600" />
        <select
          value={activeOrganization?.organization_id || ''}
          onChange={(e) => {
            const selected = memberships.find((m) => m.organization_id === e.target.value);
            setActiveOrganization(selected || null);
          }}
          className="bg-transparent text-sm font-medium text-gray-800 focus:outline-none cursor-pointer pr-4"
        >
          {memberships.map((m) => (
            <option key={m.organization_id} value={m.organization_id}>
              {m.organization_name} ({m.role})
            </option>
          ))}
        </select>
        <ChevronDown className="w-3.5 h-3.5 text-gray-400 pointer-events-none -ml-3" />
      </div>
    </div>
  );
};
