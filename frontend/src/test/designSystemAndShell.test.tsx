import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { StatusBadge, EmptyState } from '../components/ui/Primitives';
import { CommandPalette } from '../components/ui/CommandPalette';
import { TrendSvgBarChart } from '../features/analytics/components/AnalyticsPrimitives';
import { Package } from 'lucide-react';

describe('RetailOne Meridian Design System Components', () => {
  it('StatusBadge renders semantic labels and EmptyState invokes action', () => {
    const onAction = vi.fn();
    render(
      <div>
        <StatusBadge status="ACTIVE" />
        <StatusBadge status="PENDING_SETUP" label="Setup Pending" />
        <EmptyState
          icon={<Package className="w-5 h-5" />}
          title="No products yet"
          description="Create your first garment SKU."
          action={
            <button type="button" onClick={onAction}>
              Add Product
            </button>
          }
        />
      </div>
    );

    expect(screen.getByText('ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('Setup Pending')).toBeInTheDocument();
    expect(screen.getByText('No products yet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add Product' }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it('CommandPalette filters workspace actions and triggers selection cleanly', () => {
    const onClose = vi.fn();
    const onSelectPos = vi.fn();
    const onSelectMall = vi.fn();

    render(
      <CommandPalette
        isOpen={true}
        onClose={onClose}
        actions={[
          {
            id: 'pos',
            label: 'Point of Sale',
            group: 'Operations',
            keywords: 'pos checkout register',
            icon: <Package className="w-4 h-4" />,
            onSelect: onSelectPos,
          },
          {
            id: 'malls',
            label: 'Mall Ecosystem',
            group: 'Ecosystem Pillars',
            keywords: 'malls floors units',
            icon: <Package className="w-4 h-4" />,
            onSelect: onSelectMall,
          },
        ]}
      />
    );

    const searchInput = screen.getByPlaceholderText(/Jump to workspace/i);
    fireEvent.change(searchInput, { target: { value: 'pos' } });

    expect(screen.getByText('Point of Sale')).toBeInTheDocument();
    expect(screen.queryByText('Mall Ecosystem')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Point of Sale'));
    expect(onSelectPos).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('TrendSvgBarChart renders accessible SVG chart and interactive hover tooltip', () => {
    const { container } = render(
      <TrendSvgBarChart
        title="Revenue Trend"
        primaryLabel="POS"
        secondaryLabel="Online"
        valueFormatter={(v) => `₹${v.toFixed(0)}`}
        items={[
          { label: '2026-11-01', primaryValue: 1200, secondaryValue: 300, tooltip: '2026-11-01 · ₹1500' },
          { label: '2026-11-02', primaryValue: 800, secondaryValue: 0, tooltip: '2026-11-02 · ₹800' },
        ]}
      />
    );

    expect(screen.getByRole('img', { name: 'Revenue Trend' })).toBeInTheDocument();
    const groups = container.querySelectorAll('svg g');
    expect(groups.length).toBe(2);
    expect(screen.getAllByText('2026-11-01 · ₹1500')).toHaveLength(1);
    fireEvent.mouseEnter(groups[0]);
    expect(screen.getAllByText('2026-11-01 · ₹1500')).toHaveLength(2);
  });
});
