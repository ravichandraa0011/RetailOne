import React, { useCallback, useEffect, useState } from 'react';
import {
  Archive,
  CheckCircle2,
  Globe,
  Loader2,
  PauseCircle,
  Plus,
  Save,
  Settings,
  Tag,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { PaginationBar } from '../../components/PaginationBar';
import { Branch, Shop } from '../shops/types';
import {
  MarketplaceListing,
  PaginatedResponse,
  ShopMarketplaceSettings,
} from './types';

interface CatalogProductLite {
  id: string;
  product_code: string;
  name: string;
  status: string;
  base_price: string | null;
}

interface SellerMarketplaceWorkspaceProps {
  shop: Shop;
  branches: Branch[];
  canManageMarketplace: boolean;
  isOwnerTier: boolean;
  onShopUpdated: (updated: Shop) => void;
}

const LISTING_STATUS_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  PUBLISHED: 'bg-green-50 text-green-700 border-green-200',
  PAUSED: 'bg-gray-100 text-gray-700 border-gray-300',
  ARCHIVED: 'bg-red-50 text-red-700 border-red-200',
};

const extractErr = (err: unknown, fallback: string): string => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const SellerMarketplaceWorkspace: React.FC<SellerMarketplaceWorkspaceProps> = ({
  shop,
  branches,
  canManageMarketplace,
  isOwnerTier,
  onShopUpdated,
}) => {
  const [settings, setSettings] = useState<ShopMarketplaceSettings | null>(null);
  const [listings, setListings] = useState<MarketplaceListing[]>([]);
  const [listingsPage, setListingsPage] = useState(1);
  const [listingsCount, setListingsCount] = useState(0);
  const [catalogProducts, setCatalogProducts] = useState<CatalogProductLite[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Settings form state
  const [defaultBranchId, setDefaultBranchId] = useState('');
  const [acceptsDelivery, setAcceptsDelivery] = useState(true);
  const [acceptsPickup, setAcceptsPickup] = useState(true);
  const [acceptsCod, setAcceptsCod] = useState(true);
  const [acceptsPayAtPickup, setAcceptsPayAtPickup] = useState(true);
  const [acceptsOnlinePayment, setAcceptsOnlinePayment] = useState(true);
  const [publicTagline, setPublicTagline] = useState('');

  // New listing form
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [selectedProductId, setSelectedProductId] = useState('');
  const [titleOverride, setTitleOverride] = useState('');
  const [descOverride, setDescOverride] = useState('');

  // Editing offer prices inline per listing
  const [editingListingId, setEditingListingId] = useState<string | null>(null);
  const [offerEdits, setOfferEdits] = useState<
    Record<string, { is_listed: boolean; marketplace_price: string }>
  >({});

  const activeBranches = branches.filter((b) => b.status === 'ACTIVE');

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [settingsRes, listingsRes, prodRes] = await Promise.all([
        apiClient.get<ShopMarketplaceSettings>(`/api/v1/shops/${shop.id}/marketplace/settings/`),
        apiClient.get<PaginatedResponse<MarketplaceListing>>(`/api/v1/shops/${shop.id}/marketplace/listings/`, {
          params: { page: listingsPage },
        }),
        apiClient.get<CatalogProductLite[] | PaginatedResponse<CatalogProductLite>>(
          `/api/v1/shops/${shop.id}/products/`
        ),
      ]);
      const st = settingsRes.data;
      setSettings(st);
      setDefaultBranchId(st.default_fulfillment_branch || '');
      setAcceptsDelivery(st.accepts_delivery);
      setAcceptsPickup(st.accepts_pickup);
      setAcceptsCod(st.accepts_cod);
      setAcceptsPayAtPickup(st.accepts_pay_at_pickup);
      setAcceptsOnlinePayment(st.accepts_online_payment);
      setPublicTagline(st.public_tagline || '');

      const lstRows = listingsRes.data.results || [];
      setListings(lstRows);
      setListingsCount(listingsRes.data.count || 0);

      const rawProds = Array.isArray(prodRes.data) ? prodRes.data : prodRes.data.results || [];
      setCatalogProducts(rawProds.filter((p) => p.status !== 'ARCHIVED'));
    } catch (err) {
      setError(extractErr(err, 'Failed to load marketplace settings & listings.'));
    } finally {
      setLoading(false);
    }
  }, [shop.id, listingsPage]);

  useEffect(() => {
    setListingsPage(1);
  }, [shop.id]);

  useEffect(() => {
    loadWorkspace();
  }, [loadWorkspace]);

  const handleToggleMarketplaceOptIn = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.patch<Shop>(`/api/v1/shops/${shop.id}/`, {
        is_marketplace_enabled: !shop.is_marketplace_enabled,
      });
      onShopUpdated(res.data);
      setNotice(
        res.data.is_marketplace_enabled
          ? 'Marketplace participation enabled for this shop.'
          : 'Marketplace participation disabled.'
      );
      await loadWorkspace();
    } catch (err) {
      setError(extractErr(err, 'Failed to toggle marketplace opt-in.'));
    } finally {
      setBusy(false);
    }
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.patch<ShopMarketplaceSettings>(
        `/api/v1/shops/${shop.id}/marketplace/settings/`,
        {
          default_fulfillment_branch_id: defaultBranchId || undefined,
          accepts_delivery: acceptsDelivery,
          accepts_pickup: acceptsPickup,
          accepts_cod: acceptsCod,
          accepts_pay_at_pickup: acceptsPayAtPickup,
          accepts_online_payment: acceptsOnlinePayment,
          public_tagline: publicTagline,
        }
      );
      setSettings(res.data);
      setNotice('Marketplace fulfillment settings saved.');
    } catch (err) {
      setError(extractErr(err, 'Failed to update marketplace settings.'));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateListing = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProductId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(`/api/v1/shops/${shop.id}/marketplace/listings/`, {
        product_id: selectedProductId,
        title_override: titleOverride,
        description_override: descOverride,
      });
      setSelectedProductId('');
      setTitleOverride('');
      setDescOverride('');
      setShowCreateForm(false);
      setNotice('Marketplace listing created in DRAFT status.');
      await loadWorkspace();
    } catch (err) {
      setError(extractErr(err, 'Failed to create marketplace listing.'));
    } finally {
      setBusy(false);
    }
  };

  const handleListingTransition = async (listingId: string, action: 'publish' | 'pause' | 'archive') => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiClient.post(`/api/v1/shops/${shop.id}/marketplace/listings/${listingId}/${action}/`, {});
      setNotice(`Listing ${action}ed successfully.`);
      await loadWorkspace();
    } catch (err) {
      setError(extractErr(err, `Failed to ${action} listing.`));
    } finally {
      setBusy(false);
    }
  };

  const startEditOffers = (lst: MarketplaceListing) => {
    setEditingListingId(lst.id);
    const map: Record<string, { is_listed: boolean; marketplace_price: string }> = {};
    for (const off of lst.variant_offers) {
      map[off.variant_id] = {
        is_listed: off.is_listed,
        marketplace_price: off.marketplace_price ?? '',
      };
    }
    setOfferEdits(map);
  };

  const handleSaveOfferEdits = async (listing: MarketplaceListing) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const payloadOffers = listing.variant_offers.map((off) => {
        const draft = offerEdits[off.variant_id];
        const rawPrice = (draft?.marketplace_price ?? '').trim();
        return {
          variant_id: off.variant_id,
          is_listed: draft ? draft.is_listed : off.is_listed,
          marketplace_price: rawPrice === '' ? null : rawPrice,
          max_qty_per_order: off.max_qty_per_order,
        };
      });
      await apiClient.patch(`/api/v1/shops/${shop.id}/marketplace/listings/${listing.id}/`, {
        variant_offers: payloadOffers,
      });
      setEditingListingId(null);
      setNotice('Listing variant prices and visibility updated.');
      await loadWorkspace();
    } catch (err) {
      setError(extractErr(err, 'Failed to update variant offers.'));
    } finally {
      setBusy(false);
    }
  };

  const listedProductIds = new Set(listings.map((l) => l.product_id));
  const unlistedProducts = catalogProducts.filter((p) => !listedProductIds.has(p.id));

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">{error}</div>
      )}
      {notice && (
        <div className="p-3 bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg">{notice}</div>
      )}

      {/* Participation & Fulfillment Settings */}
      <div className="p-4 bg-gray-50 border border-gray-200 rounded-xl space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center space-x-2">
            <Globe className="w-5 h-5 text-brand-600" />
            <div>
              <h5 className="text-sm font-bold text-gray-900">Marketplace Participation & Single Fulfillment Branch</h5>
              <p className="text-xs text-gray-500">
                Owner-tier controls public opt-in; managers configure delivery/pickup & listings.
              </p>
            </div>
          </div>

          <div className="flex items-center space-x-2">
            <span
              className={`px-2.5 py-1 text-xs font-semibold rounded-full border ${
                shop.is_marketplace_enabled
                  ? 'bg-green-50 text-green-700 border-green-200'
                  : 'bg-gray-100 text-gray-600 border-gray-300'
              }`}
            >
              {shop.is_marketplace_enabled ? 'Opted In' : 'Private SaaS Only'}
            </span>
            {isOwnerTier && shop.status !== 'SUSPENDED' && (
              <button
                type="button"
                disabled={busy}
                onClick={handleToggleMarketplaceOptIn}
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-brand-600 hover:bg-brand-700 text-white disabled:opacity-50"
              >
                {shop.is_marketplace_enabled ? 'Disable Marketplace' : 'Enable Marketplace'}
              </button>
            )}
          </div>
        </div>

        <form onSubmit={handleSaveSettings} className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-gray-200">
          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">
              Default Fulfillment Branch (Single Branch per Shop)
            </label>
            <select
              disabled={!canManageMarketplace || busy}
              value={defaultBranchId}
              onChange={(e) => setDefaultBranchId(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white disabled:bg-gray-100"
            >
              <option value="">Select ACTIVE branch...</option>
              {activeBranches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} ({b.code}){b.is_primary ? ' — Primary' : ''}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">Public Tagline</label>
            <input
              type="text"
              disabled={!canManageMarketplace || busy}
              value={publicTagline}
              onChange={(e) => setPublicTagline(e.target.value)}
              placeholder="e.g. Curated menswear & ethnic essentials"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white disabled:bg-gray-100"
            />
          </div>

          <div className="md:col-span-2 flex flex-wrap items-center gap-6 text-xs text-gray-700">
            <label className="inline-flex items-center space-x-2">
              <input
                type="checkbox"
                disabled={!canManageMarketplace || busy}
                checked={acceptsDelivery}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setAcceptsDelivery(checked);
                  if (checked) setAcceptsCod(true);
                }}
              />
              <span>Accepts Delivery</span>
            </label>
            <label className="inline-flex items-center space-x-2">
              <input
                type="checkbox"
                disabled={!canManageMarketplace || busy}
                checked={acceptsCod}
                onChange={(e) => setAcceptsCod(e.target.checked)}
              />
              <span>Cash on Delivery (COD)</span>
            </label>
            <label className="inline-flex items-center space-x-2">
              <input
                type="checkbox"
                disabled={!canManageMarketplace || busy}
                checked={acceptsPickup}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setAcceptsPickup(checked);
                  if (checked) setAcceptsPayAtPickup(true);
                }}
              />
              <span>Accepts Store Pickup</span>
            </label>
            <label className="inline-flex items-center space-x-2">
              <input
                type="checkbox"
                disabled={!canManageMarketplace || busy}
                checked={acceptsPayAtPickup}
                onChange={(e) => setAcceptsPayAtPickup(e.target.checked)}
              />
              <span>Pay at Pickup</span>
            </label>
            <label className="inline-flex items-center space-x-2">
              <input
                type="checkbox"
                disabled={!canManageMarketplace || busy}
                checked={acceptsOnlinePayment}
                onChange={(e) => setAcceptsOnlinePayment(e.target.checked)}
              />
              <span>Online Prepaid (PA / Sandbox)</span>
            </label>

            {canManageMarketplace && (
              <button
                type="submit"
                disabled={busy}
                className="ml-auto inline-flex items-center px-3 py-1.5 bg-gray-900 hover:bg-gray-800 text-white text-xs font-medium rounded-lg disabled:opacity-50"
              >
                <Save className="w-3.5 h-3.5 mr-1.5" />
                Save Settings
              </button>
            )}
          </div>
        </form>
        {settings && (
          <div className="text-[11px] text-gray-500">
            Active Branch Snapshot: {settings.default_fulfillment_branch_name || 'None'} (
            {settings.default_fulfillment_branch_code || '—'}) · Supports Offline Settlement &amp; Sandbox Online Payment
          </div>
        )}
      </div>

      {/* Listings Header */}
      <div className="flex items-center justify-between">
        <h5 className="text-sm font-bold text-gray-900 flex items-center">
          <Tag className="w-4 h-4 mr-1.5 text-brand-600" />
          Marketplace Listings ({listings.length})
        </h5>
        {canManageMarketplace && (
          <button
            type="button"
            disabled={busy || unlistedProducts.length === 0}
            onClick={() => setShowCreateForm((v) => !v)}
            className="inline-flex items-center px-3 py-1.5 bg-brand-600 hover:bg-brand-700 text-white text-xs font-medium rounded-lg disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5 mr-1" />
            New Listing
          </button>
        )}
      </div>

      {showCreateForm && canManageMarketplace && (
        <form onSubmit={handleCreateListing} className="p-4 bg-gray-50 border border-gray-200 rounded-xl space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              required
              value={selectedProductId}
              onChange={(e) => setSelectedProductId(e.target.value)}
              className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            >
              <option value="">Select Catalog Product...</option>
              {unlistedProducts.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.product_code}) [{p.status}]
                </option>
              ))}
            </select>
            <input
              type="text"
              value={titleOverride}
              onChange={(e) => setTitleOverride(e.target.value)}
              placeholder="Optional public title override"
              className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            />
            <input
              type="text"
              value={descOverride}
              onChange={(e) => setDescOverride(e.target.value)}
              placeholder="Optional description override"
              className="px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreateForm(false)}
              className="px-3 py-1.5 text-xs border border-gray-300 rounded-lg hover:bg-gray-100"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!selectedProductId || busy}
              className="px-3 py-1.5 bg-brand-600 text-white text-xs rounded-lg disabled:opacity-50"
            >
              Create Draft Listing
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <div className="flex items-center text-sm text-gray-500 py-4">
          <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Loading listings...
        </div>
      ) : listings.length === 0 ? (
        <div className="p-6 text-center text-sm text-gray-500 border border-dashed border-gray-300 rounded-xl">
          No marketplace listings yet. Create a listing from your active catalog products.
        </div>
      ) : (
        <div className="space-y-3">
          {listings.map((lst) => (
            <div key={lst.id} className="p-4 border border-gray-200 rounded-xl bg-white space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-sm text-gray-900">{lst.title}</span>
                    <span
                      className={`px-2 py-0.5 text-[11px] font-semibold rounded-full border ${
                        LISTING_STATUS_BADGE[lst.status] || LISTING_STATUS_BADGE.DRAFT
                      }`}
                    >
                      {lst.status}
                    </span>
                    <span className="text-[11px] text-gray-500">Catalog: {lst.product_status}</span>
                  </div>
                  <div className="text-xs text-gray-500 mt-0.5">
                    SKU Offers: {lst.variant_offers.length} · Total Available: {lst.total_available_qty} · Price Range:{' '}
                    {lst.min_price ? `₹${lst.min_price}` : 'Unpriced'}
                  </div>
                </div>

                {canManageMarketplace && lst.status !== 'ARCHIVED' && (
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => (editingListingId === lst.id ? setEditingListingId(null) : startEditOffers(lst))}
                      className="inline-flex items-center px-2.5 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                    >
                      <Settings className="w-3.5 h-3.5 mr-1" />
                      {editingListingId === lst.id ? 'Close Prices' : 'Prices & Variants'}
                    </button>
                    {(lst.status === 'DRAFT' || lst.status === 'PAUSED') && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleListingTransition(lst.id, 'publish')}
                        className="inline-flex items-center px-2.5 py-1 text-xs bg-green-600 text-white rounded-lg hover:bg-green-700 disabled:opacity-50"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                        Publish
                      </button>
                    )}
                    {lst.status === 'PUBLISHED' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleListingTransition(lst.id, 'pause')}
                        className="inline-flex items-center px-2.5 py-1 text-xs bg-amber-600 text-white rounded-lg hover:bg-amber-700 disabled:opacity-50"
                      >
                        <PauseCircle className="w-3.5 h-3.5 mr-1" />
                        Pause
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleListingTransition(lst.id, 'archive')}
                      className="inline-flex items-center px-2.5 py-1 text-xs text-red-600 border border-red-200 rounded-lg hover:bg-red-50 disabled:opacity-50"
                    >
                      <Archive className="w-3.5 h-3.5 mr-1" />
                      Archive
                    </button>
                  </div>
                )}
              </div>

              {editingListingId === lst.id && (
                <div className="pt-3 border-t border-gray-100 space-y-2">
                  <div className="text-xs font-semibold text-gray-700">
                    Variant Pricing (blank override uses Catalog Variant Override / Product Base Price)
                  </div>
                  <div className="divide-y divide-gray-100 border border-gray-200 rounded-lg">
                    {lst.variant_offers.map((off) => {
                      const edit = offerEdits[off.variant_id] || {
                        is_listed: off.is_listed,
                        marketplace_price: off.marketplace_price ?? '',
                      };
                      return (
                        <div key={off.id} className="p-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div>
                            <span className="font-mono font-semibold">{off.sku}</span> ({off.size || '—'} /{' '}
                            {off.color || '—'}) · Avail: {off.available_qty} (On hand: {off.on_hand ?? 0}, Reserved:{' '}
                            {off.reserved ?? 0})
                          </div>
                          <div className="flex items-center gap-3">
                            <label className="inline-flex items-center space-x-1">
                              <input
                                type="checkbox"
                                checked={edit.is_listed}
                                onChange={(e) =>
                                  setOfferEdits((prev) => ({
                                    ...prev,
                                    [off.variant_id]: { ...edit, is_listed: e.target.checked },
                                  }))
                                }
                              />
                              <span>Listed</span>
                            </label>
                            <input
                              type="number"
                              step="0.01"
                              min="0.01"
                              placeholder={off.effective_price || 'Price ₹'}
                              value={edit.marketplace_price}
                              onChange={(e) =>
                                setOfferEdits((prev) => ({
                                  ...prev,
                                  [off.variant_id]: { ...edit, marketplace_price: e.target.value },
                                }))
                              }
                              className="w-28 px-2 py-1 border border-gray-300 rounded text-xs"
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleSaveOfferEdits(lst)}
                      className="px-3 py-1.5 bg-brand-600 text-white text-xs rounded-lg hover:bg-brand-700 disabled:opacity-50"
                    >
                      Save Variant Offers
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
          <PaginationBar
            page={listingsPage}
            count={listingsCount}
            onPageChange={setListingsPage}
            disabled={loading}
            label="listings"
          />
        </div>
      )}
    </div>
  );
};
