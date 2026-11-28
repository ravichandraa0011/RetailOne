import { create } from 'zustand';
import { apiClient } from '../../services/api';
import { MarketplaceCart } from './types';

const EMPTY_CART: MarketplaceCart = {
  id: null,
  groups: [],
  subtotal_amount: '0.00',
  total_amount: '0.00',
  shipping_fee: '0.00',
  item_count: 0,
  has_unavailable_items: false,
};

interface CartState {
  cart: MarketplaceCart;
  isLoading: boolean;
  fetchCart: () => Promise<void>;
  addItem: (listingVariantId: string, quantity: number) => Promise<MarketplaceCart>;
  updateItemQuantity: (itemId: string, quantity: number) => Promise<MarketplaceCart>;
  clearCart: () => Promise<void>;
  reset: () => void;
}

export const useCartStore = create<CartState>((set) => ({
  cart: EMPTY_CART,
  isLoading: false,

  fetchCart: async () => {
    set({ isLoading: true });
    try {
      const res = await apiClient.get<MarketplaceCart>('/api/v1/marketplace/cart/');
      set({ cart: res.data });
    } finally {
      set({ isLoading: false });
    }
  },

  addItem: async (listingVariantId, quantity) => {
    set({ isLoading: true });
    try {
      const res = await apiClient.post<MarketplaceCart>('/api/v1/marketplace/cart/items/', {
        listing_variant_id: listingVariantId,
        quantity,
      });
      set({ cart: res.data });
      return res.data;
    } finally {
      set({ isLoading: false });
    }
  },

  updateItemQuantity: async (itemId, quantity) => {
    set({ isLoading: true });
    try {
      const res = await apiClient.patch<MarketplaceCart>(`/api/v1/marketplace/cart/items/${itemId}/`, {
        quantity,
      });
      set({ cart: res.data });
      return res.data;
    } finally {
      set({ isLoading: false });
    }
  },

  clearCart: async () => {
    set({ isLoading: true });
    try {
      const res = await apiClient.delete<MarketplaceCart>('/api/v1/marketplace/cart/');
      set({ cart: res.data });
    } finally {
      set({ isLoading: false });
    }
  },

  reset: () => {
    set({ cart: EMPTY_CART, isLoading: false });
  },
}));
