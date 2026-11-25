import { create } from 'zustand';
import { Branch, Shop } from './types';

interface ShopState {
  shops: Shop[];
  activeShop: Shop | null;
  branches: Branch[];
  activeBranch: Branch | null;

  setShops: (shops: Shop[]) => void;
  setActiveShop: (shop: Shop | null) => void;
  upsertShop: (shop: Shop) => void;
  setBranches: (branches: Branch[]) => void;
  setActiveBranch: (branch: Branch | null) => void;
  reset: () => void;
}

export const useShopStore = create<ShopState>((set) => ({
  shops: [],
  activeShop: null,
  branches: [],
  activeBranch: null,

  setShops: (shops) =>
    set((state) => {
      const stillPresent = state.activeShop
        ? shops.find((s) => s.id === state.activeShop?.id) || null
        : null;
      return {
        shops,
        activeShop: stillPresent || (shops.length > 0 ? shops[0] : null),
      };
    }),

  setActiveShop: (activeShop) =>
    set({
      activeShop,
      branches: [],
      activeBranch: null,
    }),

  upsertShop: (updated) =>
    set((state) => {
      const exists = state.shops.some((s) => s.id === updated.id);
      const shops = exists
        ? state.shops.map((s) => (s.id === updated.id ? updated : s))
        : [...state.shops, updated];
      const activeShop = state.activeShop?.id === updated.id ? updated : state.activeShop;
      return { shops, activeShop };
    }),

  setBranches: (branches) =>
    set((state) => {
      const stillPresent = state.activeBranch
        ? branches.find((b) => b.id === state.activeBranch?.id) || null
        : null;
      const primary = branches.find((b) => b.is_primary) || null;
      return {
        branches,
        activeBranch: stillPresent || primary || (branches.length > 0 ? branches[0] : null),
      };
    }),

  setActiveBranch: (activeBranch) => set({ activeBranch }),

  reset: () =>
    set({
      shops: [],
      activeShop: null,
      branches: [],
      activeBranch: null,
    }),
}));
