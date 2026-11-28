import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { apiClient } from '../services/api';
import { POSWorkspace } from '../features/pos/POSWorkspace';
import { POSReturnsPanel } from '../features/pos/POSReturnsPanel';
import { Branch, Shop } from '../features/shops/types';

const mockShop: Shop = {
  id: 'shop-1',
  organization: 'org-1',
  organization_name: 'Heritage Org',
  name: 'Heritage Silk House',
  slug: 'heritage-silk-house',
  code: 'HSH',
  shop_type: 'APPAREL_BOUTIQUE',
  description: '',
  contact_email: 'shop@hsh.test',
  contact_phone: '+919900112233',
  tax_identifier: '',
  status: 'ACTIVE',
  currency: 'INR',
  timezone: 'Asia/Kolkata',
  is_marketplace_enabled: true,
  my_shop_role: 'SHOP_OWNER',
  my_shop_scope: 'ALL_BRANCHES',
  primary_branch_id: 'br-1',
  branches_count: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const mockBranch: Branch = {
  id: 'br-1',
  shop: 'shop-1',
  name: 'MG Road',
  code: 'MGR',
  is_primary: true,
  phone_number: '+919900112233',
  email: 'mgr@hsh.test',
  status: 'ACTIVE',
  address_line1: '12 MG Road',
  address_line2: '',
  city: 'Bengaluru',
  state: 'KA',
  postal_code: '560001',
  country: 'India',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

describe('POS Serial Scanning & Returns RBAC', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('recognizes relative /api/ QR payloads and preserves multi-serial availability on scan', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockImplementation(async (url: string, config?: unknown) => {
      if (url.includes('/catalog/')) {
        return { data: { count: 0, results: [] } };
      }
      if (url.includes('/pos/sales/')) {
        return { data: { count: 0, results: [] } };
      }
      if (url.includes('/pos/branches/br-1/serials/')) {
        const params = (config as { params?: Record<string, string> })?.params;
        if (params?.qr) {
          return {
            data: {
              count: 2,
              results: [
                {
                  id: 'ser-1',
                  serial_number: 'ITEM-000001',
                  status: 'IN_STOCK',
                  product_id: 'prod-1',
                  product_code: 'PRD-0001',
                  product_name: 'Kanjeevaram Saree',
                  variant_id: 'var-1',
                  sku: 'KNJ-RED-F',
                  size: 'Free',
                  color: 'Red',
                  unit_price: '12000.00',
                  branch_id: 'br-1',
                  notes: '',
                },
                {
                  id: 'ser-2',
                  serial_number: 'ITEM-000002',
                  status: 'IN_STOCK',
                  product_id: 'prod-1',
                  product_code: 'PRD-0001',
                  product_name: 'Kanjeevaram Saree',
                  variant_id: 'var-1',
                  sku: 'KNJ-RED-F',
                  size: 'Free',
                  color: 'Red',
                  unit_price: '12000.00',
                  branch_id: 'br-1',
                  notes: '',
                },
              ],
            },
          };
        }
      }
      return { data: { count: 0, results: [] } };
    });

    render(
      <POSWorkspace
        shop={mockShop}
        branches={[mockBranch]}
        activeBranch={mockBranch}
        canOperatePOS={true}
        isCurrentBranchManager={true}
        onSelectBranch={vi.fn()}
      />
    );

    const scanInput = await screen.findByPlaceholderText(/Quick scan item serial/i);
    fireEvent.change(scanInput, {
      target: { value: '/api/v1/shops/shop-1/catalog/qr/resolve/?variant_id=var-1' },
    });
    fireEvent.submit(scanInput.closest('form')!);

    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledWith(
        '/api/v1/shops/shop-1/pos/branches/br-1/serials/',
        expect.objectContaining({
          params: expect.objectContaining({
            qr: '/api/v1/shops/shop-1/catalog/qr/resolve/?variant_id=var-1',
          }),
        })
      );
    });
    await waitFor(() => {
      expect(screen.getByText(/Found 2 IN_STOCK serials for KNJ-RED-F/i)).toBeInTheDocument();
    });
  });

  it('filters POS returns by active branch and restricts 409 recovery inspection to branch managers', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/return-eligibility/')) {
        return {
          data: {
            sale_id: 'sale-1',
            sale_number: 'POS-0001',
            receipt_number: 'RCP-0001',
            sale_branch_id: 'br-1',
            sale_branch_code: 'MGR',
            sale_branch_name: 'MG Road',
            requested_branch_id: 'br-1',
            requested_branch_code: 'MGR',
            same_branch_eligible: true,
            completed_at: '2026-01-01T00:00:00Z',
            return_window_days: 10,
            is_within_return_window: true,
            requires_manager_window_override: false,
            customer_id: null,
            customer_name: '',
            customer_phone: '',
            items: [],
            payments: [],
          },
        };
      }
      if (url.includes('/pos/returns/')) {
        return {
          data: {
            count: 1,
            results: [
              {
                id: 'ret-1',
                return_number: 'RET-0001',
                original_sale_id: 'sale-1',
                original_sale_number: 'POS-0001',
                original_receipt_number: 'RCP-0001',
                shop_id: 'shop-1',
                return_branch_id: 'br-1',
                return_branch_code: 'MGR',
                status: 'APPROVED',
                refund_status: 'PENDING',
                return_subtotal_amount: '12000.00',
                approved_refund_amount: '12000.00',
                settled_refund_amount: '0.00',
                restock_total_quantity: 1,
                reconciliation_required: true,
                reconciliation_reason: 'Variant archived',
                return_reason: 'Defect',
                return_notes: '',
                window_overridden: false,
                window_override_reason: '',
                customer_id: null,
                customer_name: '',
                customer_phone: '',
                return_receipt_number: null,
                items: [
                  {
                    id: 'ri-1',
                    sale_item_id: 'si-1',
                    variant_id: 'var-1',
                    product_name_snapshot: 'Kanjeevaram Saree',
                    sku_snapshot: 'KNJ-RED-F',
                    track_serial_numbers: true,
                    returned_quantity: 1,
                    original_unit_price: '12000.00',
                    refund_line_amount: '12000.00',
                    inspection_condition: 'DEFECTIVE',
                    inspection_notes: '',
                    qty_restock_sellable: 1,
                    qty_quarantine: 0,
                    qty_damaged: 0,
                    qty_return_to_supplier: 0,
                    qty_dispose: 0,
                    serials: [{ id: 'rs-1', serial_id: 'ser-1', serial_number: 'ITEM-000001', condition: 'DEFECTIVE', disposition: 'RESTOCK_SELLABLE', reason_code: '', notes: '' }],
                    inspection_details: [],
                  },
                ],
                refunds: [],
                inspection_logs: [],
                created_at: '2026-01-01T00:00:00Z',
              },
            ],
          },
        };
      }
      return { data: { count: 0, results: [] } };
    });

    render(
      <POSReturnsPanel
        shop={mockShop}
        currentBranch={mockBranch}
        completedSales={[]}
        canOperatePOS={true}
        isCurrentBranchManager={false}
        initialSaleIdForReturn={null}
        onClearInitialSaleId={vi.fn()}
        onRefreshParentSales={vi.fn()}
        onError={vi.fn()}
        onNotice={vi.fn()}
        makeIdempotencyKey={() => 'k-1'}
        extractErr={(_e, f) => f}
      />
    );

    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledWith(
        '/api/v1/shops/shop-1/pos/returns/',
        expect.objectContaining({ params: expect.objectContaining({ branch_id: 'br-1' }) })
      );
    });

    const retRowBtn = await screen.findByText(/RET-0001 ← POS-0001/i);
    fireEvent.click(retRowBtn.closest('button')!);

    // Cashiers cannot edit inspection during manager-only 409 APPROVED recovery
    expect(screen.queryByRole('button', { name: /Submit Inspection/i })).not.toBeInTheDocument();
  });
});
