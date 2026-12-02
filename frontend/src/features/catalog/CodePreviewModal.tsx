import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CheckCircle2, Download, Loader2, Printer, QrCode, Barcode, X } from 'lucide-react';
import { apiClient } from '../../services/api';
import { CatalogQRResolution } from './types';

export interface CodePreviewTarget {
  kind: 'BARCODE' | 'QR';
  shopId: string;
  productId?: string;
  variantId?: string;
  serialId?: string;
  title: string;
  subtitle: string;
  codeText: string;
  shopName: string;
}

interface CodePreviewModalProps {
  target: CodePreviewTarget | null;
  onClose: () => void;
}

const buildEndpoint = (target: CodePreviewTarget): string => {
  if (target.serialId) {
    return target.kind === 'BARCODE'
      ? `/api/v1/shops/${target.shopId}/serials/${target.serialId}/barcode/`
      : `/api/v1/shops/${target.shopId}/serials/${target.serialId}/qr/`;
  }
  if (target.kind === 'BARCODE' && target.variantId && target.productId) {
    return `/api/v1/shops/${target.shopId}/products/${target.productId}/variants/${target.variantId}/barcode/`;
  }
  if (target.variantId && target.productId) {
    return `/api/v1/shops/${target.shopId}/products/${target.productId}/variants/${target.variantId}/qr/`;
  }
  return `/api/v1/shops/${target.shopId}/products/${target.productId}/qr/`;
};

const extractErr = (err: unknown, fallback: string): string => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data || data instanceof Blob) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val) && typeof val[0] === 'string') return val[0];
    if (typeof val === 'string') return val;
  }
  return fallback;
};

export const CodePreviewModal: React.FC<CodePreviewModalProps> = ({ target, onClose }) => {
  const [format, setFormat] = useState<'svg' | 'png'>('svg');
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isDownloading, setIsDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resolved, setResolved] = useState<CatalogQRResolution | null>(null);
  const [isResolving, setIsResolving] = useState(false);
  const activeUrlRef = useRef<string | null>(null);
  const requestSeqRef = useRef(0);

  const revokeActiveUrl = useCallback(() => {
    if (activeUrlRef.current) {
      URL.revokeObjectURL(activeUrlRef.current);
      activeUrlRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      requestSeqRef.current += 1;
      revokeActiveUrl();
    };
  }, [revokeActiveUrl]);

  const loadPreview = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    if (!target) {
      revokeActiveUrl();
      setPreviewUrl(null);
      setResolved(null);
      setError(null);
      return;
    }

    setIsLoading(true);
    setError(null);
    setResolved(null);
    try {
      const endpoint = buildEndpoint(target);
      const res = await apiClient.get<Blob>(endpoint, {
        params: { output: format },
        responseType: 'blob',
      });
      if (seq !== requestSeqRef.current) {
        return;
      }
      const nextUrl = URL.createObjectURL(res.data);
      revokeActiveUrl();
      activeUrlRef.current = nextUrl;
      setPreviewUrl(nextUrl);
    } catch (err: unknown) {
      if (seq !== requestSeqRef.current) {
        return;
      }
      revokeActiveUrl();
      setPreviewUrl(null);
      setError(extractErr(err, 'Unable to render code preview.'));
    } finally {
      if (seq === requestSeqRef.current) {
        setIsLoading(false);
      }
    }
  }, [target, format, revokeActiveUrl]);

  useEffect(() => {
    loadPreview();
  }, [loadPreview]);

  if (!target) return null;

  const handleDownload = async () => {
    if (isDownloading) return;
    setIsDownloading(true);
    setError(null);
    try {
      const endpoint = buildEndpoint(target);
      const res = await apiClient.get<Blob>(endpoint, {
        params: { output: format, download: '1' },
        responseType: 'blob',
      });
      const blobUrl = URL.createObjectURL(res.data);
      const safeStem = target.codeText.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._]+|[._]+$/g, '') || 'code';
      const prefix = target.kind === 'BARCODE' ? 'barcode' : 'qr';
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = `${prefix}-${safeStem}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    } catch (err: unknown) {
      setError(extractErr(err, 'Unable to download code file.'));
    } finally {
      setIsDownloading(false);
    }
  };

  const handlePrint = () => {
    if (!previewUrl) return;
    const popup = window.open('', '_blank', 'width=520,height=640');
    if (!popup) {
      setError('Popup blocked by browser. Allow popups to print this tag or use Download.');
      return;
    }
    const doc = popup.document;
    doc.title = `${target.title} - ${target.kind === 'BARCODE' ? 'Code-128 Barcode' : 'QR Tag'}`;

    const style = doc.createElement('style');
    style.textContent = `
      body { font-family: system-ui, -apple-system, sans-serif; margin: 24px; color: #111827; }
      .tag { border: 1px solid #d1d5db; border-radius: 12px; padding: 20px; text-align: center; max-width: 360px; margin: 0 auto; }
      .shop { font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: #6b7280; margin-bottom: 6px; }
      .title { font-size: 15px; font-weight: 700; margin-bottom: 4px; }
      .sub { font-size: 12px; color: #4b5563; margin-bottom: 14px; }
      img { max-width: 100%; max-height: 220px; display: block; margin: 0 auto; }
      .code { font-family: monospace; font-size: 12px; margin-top: 10px; color: #374151; }
    `;
    doc.head.appendChild(style);

    const card = doc.createElement('div');
    card.className = 'tag';

    const shopEl = doc.createElement('div');
    shopEl.className = 'shop';
    shopEl.textContent = target.shopName;

    const titleEl = doc.createElement('div');
    titleEl.className = 'title';
    titleEl.textContent = target.title;

    const subEl = doc.createElement('div');
    subEl.className = 'sub';
    subEl.textContent = target.subtitle;

    const imgEl = doc.createElement('img');
    imgEl.src = previewUrl;
    imgEl.alt = target.codeText;
    imgEl.onload = () => {
      popup.focus();
      popup.print();
    };

    const codeEl = doc.createElement('div');
    codeEl.className = 'code';
    codeEl.textContent = target.codeText;

    card.append(shopEl, titleEl, subEl, imgEl, codeEl);
    doc.body.appendChild(card);
  };

  const handleVerifyResolver = async () => {
    if (isResolving || target.kind !== 'QR') return;
    setIsResolving(true);
    setError(null);
    try {
      const params: Record<string, string> = {};
      if (target.productId) params.product_id = target.productId;
      if (target.variantId) params.variant_id = target.variantId;
      if (target.serialId) params.serial_id = target.serialId;
      const res = await apiClient.get<CatalogQRResolution>(
        `/api/v1/shops/${target.shopId}/catalog/qr/resolve/`,
        { params }
      );
      setResolved(res.data);
    } catch (err: unknown) {
      setError(extractErr(err, 'Unable to resolve QR target on server.'));
    } finally {
      setIsResolving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 bg-rail/60 backdrop-blur-[2px] z-50 flex items-center justify-center p-4 r1-fade-in"
      role="dialog"
      aria-modal="true"
      aria-label={target.title}
    >
      <div className="r1-modal-in bg-white rounded-2xl max-w-md w-full p-5 space-y-4 shadow-popover border border-stone-200">
        <div className="flex items-start justify-between gap-3 border-b border-gray-100 pb-3">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-brand-700">
              {target.kind === 'BARCODE' ? (
                <Barcode className="w-4 h-4" />
              ) : (
                <QrCode className="w-4 h-4" />
              )}
              <span>
                {target.kind === 'BARCODE'
                  ? 'Internal Code-128 Barcode'
                  : 'RetailOne Dynamic QR Tag'}
              </span>
            </div>
            <h4 className="text-base font-bold text-gray-900 truncate mt-0.5">{target.title}</h4>
            <p className="text-xs text-gray-500 truncate">{target.subtitle}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-700 rounded-lg"
            title="Close"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex items-center justify-between text-xs">
          <span className="font-mono bg-gray-100 px-2 py-1 rounded text-gray-800">
            {target.codeText}
          </span>
          <div className="inline-flex rounded-lg border border-gray-200 overflow-hidden">
            <button
              type="button"
              onClick={() => setFormat('svg')}
              className={`px-2.5 py-1 font-medium ${
                format === 'svg' ? 'bg-gray-900 text-white' : 'bg-white text-gray-600 hover:bg-gray-50'
              }`}
            >
              SVG
            </button>
            <button
              type="button"
              onClick={() => setFormat('png')}
              className={`px-2.5 py-1 font-medium ${
                format === 'png' ? 'bg-gray-900 text-white' : 'bg-white text-gray-600 hover:bg-gray-50'
              }`}
            >
              PNG
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="bg-red-50 border border-red-200 text-red-700 text-xs px-3 py-2 rounded-lg"
          >
            {error}
          </div>
        )}

        <div className="bg-white border border-gray-200 rounded-xl p-4 min-h-[160px] flex flex-col items-center justify-center">
          {isLoading ? (
            <div className="flex items-center gap-2 text-xs text-gray-500">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Rendering {format.toUpperCase()}...</span>
            </div>
          ) : previewUrl ? (
            <img
              src={previewUrl}
              alt={`${target.kind} for ${target.codeText}`}
              className="max-h-48 max-w-full object-contain"
            />
          ) : (
            <span className="text-xs text-gray-400">Preview unavailable.</span>
          )}
        </div>

        <p className="text-[11px] text-gray-500">
          {target.kind === 'BARCODE'
            ? 'For internal store & POS scanner use only (Code-128). Does not use synthetic EAN/UPC or GS1 allocations.'
            : 'Encodes a stable, non-secret authenticated server resolver endpoint for authorized RetailOne users.'}
        </p>

        {resolved && (
          <div className="bg-emerald-50 border border-emerald-200 rounded-lg p-3 text-xs space-y-1">
            <div className="flex items-center gap-1.5 font-semibold text-emerald-800">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>
                Server Resolver Verified ({resolved.entity_type} · {resolved.product.status})
              </span>
            </div>
            <div className="text-emerald-900">
              {resolved.product.name} ({resolved.product.product_code})
              {resolved.variant ? ` · SKU ${resolved.variant.sku}` : ''}
              {resolved.serial ? ` · Serial ${resolved.serial.serial_number} (${resolved.serial.status})` : ''}
              {resolved.variant?.effective_price
                ? ` · ${resolved.shop.currency} ${resolved.variant.effective_price}`
                : ''}
            </div>
            <div className="font-mono text-[10px] text-emerald-700 break-all">
              {resolved.qr_url}
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
          {target.kind === 'QR' && (
            <button
              type="button"
              disabled={isResolving || isLoading}
              onClick={handleVerifyResolver}
              className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium border border-emerald-300 text-emerald-700 rounded-lg hover:bg-emerald-50 disabled:opacity-50"
            >
              {isResolving ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5" />
              )}
              <span>Verify Resolver</span>
            </button>
          )}
          <button
            type="button"
            disabled={!previewUrl || isLoading}
            onClick={handlePrint}
            className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 disabled:opacity-50"
          >
            <Printer className="w-3.5 h-3.5" />
            <span>Print Label</span>
          </button>
          <button
            type="button"
            disabled={isDownloading || isLoading}
            onClick={handleDownload}
            className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
          >
            {isDownloading ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Download className="w-3.5 h-3.5" />
            )}
            <span>Download {format.toUpperCase()}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
