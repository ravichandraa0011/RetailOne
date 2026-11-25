import React from 'react';
import { Store, ChevronDown } from 'lucide-react';
import { useShopStore } from './useShopStore';

export const ShopSwitcher: React.FC = () => {
  const { shops, activeShop, setActiveShop } = useShopStore();

  if (shops.length === 0) {
    return (
      <div className="flex items-center text-xs text-gray-500 bg-gray-100 px-3 py-1.5 rounded-lg">
        <Store className="w-4 h-4 mr-1.5 text-gray-400" />
        No Shops
      </div>
    );
  }

  return (
    <div className="relative inline-block text-left">
      <div className="flex items-center space-x-2 bg-white border border-gray-200 px-3 py-1.5 rounded-lg shadow-sm">
        <Store className="w-4 h-4 text-brand-600" />
        <select
          value={activeShop?.id || ''}
          onChange={(e) => {
            const selected = shops.find((s) => s.id === e.target.value);
            setActiveShop(selected || null);
          }}
          className="bg-transparent text-sm font-medium text-gray-800 focus:outline-none cursor-pointer pr-4"
        >
          {shops.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} [{s.status}]
            </option>
          ))}
        </select>
        <ChevronDown className="w-3.5 h-3.5 text-gray-400 pointer-events-none -ml-3" />
      </div>
    </div>
  );
};
