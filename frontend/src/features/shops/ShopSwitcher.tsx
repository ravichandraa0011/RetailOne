import React from 'react';
import { Store, ChevronDown } from 'lucide-react';
import { useShopStore } from './useShopStore';

export const ShopSwitcher: React.FC = () => {
  const { shops, activeShop, setActiveShop } = useShopStore();

  if (shops.length === 0) {
    return (
      <div className="inline-flex items-center gap-1.5 text-xs text-ink-500 bg-stone-100 border border-stone-200 px-3 py-1.5 rounded-lg">
        <Store className="w-3.5 h-3.5 text-ink-400" />
        <span>No Shops</span>
      </div>
    );
  }

  return (
    <div className="relative inline-flex items-center bg-white border border-stone-200 hover:border-stone-300 px-2.5 py-1.5 rounded-lg shadow-card transition-colors">
      <Store className="w-3.5 h-3.5 text-brand-600 mr-2 shrink-0" />
      <select
        aria-label="Active Shop"
        value={activeShop?.id || ''}
        onChange={(e) => {
          const selected = shops.find((s) => s.id === e.target.value);
          setActiveShop(selected || null);
        }}
        className="appearance-none bg-transparent text-xs font-semibold text-ink-900 focus:outline-none cursor-pointer pr-5 max-w-[180px] truncate"
      >
        {shops.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name} [{s.status}]
          </option>
        ))}
      </select>
      <ChevronDown className="w-3.5 h-3.5 text-ink-400 pointer-events-none absolute right-2" />
    </div>
  );
};
