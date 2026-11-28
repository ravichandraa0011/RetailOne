import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { apiClient } from '../services/api';
import { PaginationBar } from '../components/PaginationBar';
import { useCartStore } from '../features/marketplace/useCartStore';
import { MarketplaceStorefront } from '../features/marketplace/MarketplaceStorefront';

describe('PaginationBar, Cart Store & Marketplace Storefront', () => {
  beforeEach(() => {
    useCartStore.getState().reset();
    vi.restoreAllMocks();
  });

  it('PaginationBar calculates pages and invokes callbacks on Next/Prev', () => {
    const onPageChange = vi.fn();
    render(<PaginationBar page={1} count={120} pageSize={50} onPageChange={onPageChange} label="orders" />);

    expect(screen.getByText(/120 orders/i)).toBeInTheDocument();
    const prev = screen.getByRole('button', { name: /Previous page/i });
    const next = screen.getByRole('button', { name: /Next page/i });
    expect(prev).toBeDisabled();
    expect(next).toBeEnabled();

    fireEvent.click(next);
    expect(onPageChange).toHaveBeenCalledWith(2);
  });

  it('useCartStore tracks isLoading during addItem and clears loading state cleanly', async () => {
    let resolveFn!: (v: unknown) => void;
    const pending = new Promise((r) => {
      resolveFn = r;
    });
    vi.spyOn(apiClient, 'post').mockReturnValueOnce(pending as never);

    const callPromise = useCartStore.getState().addItem('offer-1', 1);
    expect(useCartStore.getState().isLoading).toBe(true);

    resolveFn({
      data: {
        id: 'cart-1',
        groups: [],
        subtotal_amount: '1000.00',
        total_amount: '1000.00',
        shipping_fee: '0.00',
        item_count: 1,
        has_unavailable_items: false,
      },
    });
    await callPromise;
    expect(useCartStore.getState().isLoading).toBe(false);
    expect(useCartStore.getState().cart.item_count).toBe(1);
  });

  it('MarketplaceStorefront omits legacy Phase 9 Offline label and caps qty input at available_qty', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/marketplace/products/')) {
        return {
          data: {
            count: 1,
            results: [
              {
                id: 'lst-1',
                shop_id: 'shop-1',
                shop_name: 'Heritage Silk',
                shop_slug: 'heritage-silk',
                product_id: 'prod-1',
                title: 'Festive Kurta',
                description: 'Pure silk',
                brand: 'HS',
                category_name: 'Ethnic',
                gender: 'MEN',
                fabric: 'Silk',
                status: 'PUBLISHED',
                min_price: '1499.00',
                max_price: '1499.00',
                in_stock: true,
                total_available_qty: 3,
                primary_image_url: null,
                images: [],
                variant_offers: [
                  {
                    id: 'off-1',
                    variant_id: 'var-1',
                    sku: 'HS-KRT-M',
                    size: 'M',
                    color: 'Gold',
                    is_listed: true,
                    marketplace_price: '1499.00',
                    effective_price: '1499.00',
                    available_qty: 3,
                    max_qty_per_order: 10,
                    in_stock: true,
                  },
                ],
                published_at: '2026-01-01T00:00:00Z',
              },
            ],
          },
        };
      }
      return { data: { count: 0, results: [] } };
    });

    render(<MarketplaceStorefront onRequireAuth={vi.fn()} />);
    expect(screen.queryByText(/Phase 9 Offline/i)).not.toBeInTheDocument();

    const card = await screen.findByText('Festive Kurta');
    fireEvent.click(card);

    await waitFor(() => {
      const qtyInput = screen.getByRole('spinbutton') as HTMLInputElement;
      expect(qtyInput.max).toBe('3');
    });
  });
});
