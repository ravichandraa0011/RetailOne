import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Barcode,
  CheckCircle2,
  FolderTree,
  Hash,
  ImagePlus,
  Loader2,
  Package,
  Plus,
  QrCode,
  RefreshCw,
  Search,
  Star,
  Tag,
  Trash2,
  Archive,
  Edit3,
  Upload,
  X,
} from 'lucide-react';
import { apiClient } from '../../services/api';
import { Shop } from '../shops/types';
import { CodePreviewModal, CodePreviewTarget } from './CodePreviewModal';
import {
  BarcodeType,
  GenderAudience,
  ItemSerialNumber,
  Product,
  ProductCategory,
  ProductImage,
  ProductPhotoType,
  ProductVariant,
  SerialStatus,
} from './types';

interface PendingImageUpload {
  localId: string;
  file: File;
  previewUrl: string;
  photoType: ProductPhotoType;
  variantId: string;
  altText: string;
  isPrimary: boolean;
}

const MAX_IMAGES_PER_PRODUCT = 10;
const MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024;
const ALLOWED_IMAGE_MIME_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);
const ALLOWED_IMAGE_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp']);

const isClientAllowedImageFile = (file: File): boolean => {
  const mime = (file.type || '').trim().toLowerCase();
  if (mime) {
    return ALLOWED_IMAGE_MIME_TYPES.has(mime);
  }
  const dotIdx = file.name.lastIndexOf('.');
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx + 1).trim().toLowerCase() : '';
  return ALLOWED_IMAGE_EXTENSIONS.has(ext);
};

const validateClientImageFile = (file: File): string | null => {
  if (!isClientAllowedImageFile(file)) {
    return `${file.name}: unsupported format (use JPEG, PNG, or WEBP).`;
  }
  if (file.size <= 0 || file.size > MAX_IMAGE_SIZE_BYTES) {
    return `${file.name}: file size must be between 1 B and 5 MB.`;
  }
  return null;
};

const PHOTO_TYPE_OPTIONS: { value: ProductPhotoType; label: string }[] = [
  { value: 'FRONT', label: 'Front' },
  { value: 'BACK', label: 'Back' },
  { value: 'SIDE', label: 'Side' },
  { value: 'DETAIL', label: 'Detail' },
  { value: 'OTHER', label: 'Other' },
];

const PHOTO_TYPE_LABELS: Record<ProductPhotoType, string> = {
  FRONT: 'Front',
  BACK: 'Back',
  SIDE: 'Side',
  DETAIL: 'Detail',
  OTHER: 'Other',
};

interface CatalogWorkspaceProps {
  shop: Shop;
  canManageCatalog: boolean;
  canManageImages: boolean;
}

const PRODUCT_STATUS_BADGE: Record<string, string> = {
  DRAFT: 'bg-amber-50 text-amber-700 border-amber-200',
  ACTIVE: 'bg-green-50 text-green-700 border-green-200',
  ARCHIVED: 'bg-gray-100 text-gray-600 border-gray-300',
};

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

const resolveImageUrl = (url: string | null) => {
  if (!url) return '';
  if (url.startsWith('http://') || url.startsWith('https://')) return url;
  return `${API_BASE_URL}${url}`;
};

const extractErr = (err: any, fallback: string) => {
  const data = err?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data.non_field_errors === 'string') return data.non_field_errors;
  if (Array.isArray(data.non_field_errors)) return data.non_field_errors[0];
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const val = data[firstKey];
    if (Array.isArray(val)) return `${firstKey}: ${val[0]}`;
    if (typeof val === 'string') return `${firstKey}: ${val}`;
  }
  return fallback;
};

export const CatalogWorkspace: React.FC<CatalogWorkspaceProps> = ({
  shop,
  canManageCatalog,
  canManageImages,
}) => {
  const [categories, setCategories] = useState<ProductCategory[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [selectedProductId, setSelectedProductId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Category modal/form state
  const [showNewCategory, setShowNewCategory] = useState(false);
  const [catName, setCatName] = useState('');
  const [catParentId, setCatParentId] = useState('');

  // Product create/edit form state
  const [showProductForm, setShowProductForm] = useState(false);
  const [editingProductId, setEditingProductId] = useState<string | null>(null);
  const [prodName, setProdName] = useState('');
  const [prodCode, setProdCode] = useState('');
  const [prodCategoryId, setProdCategoryId] = useState('');
  const [prodBrand, setProdBrand] = useState('');
  const [prodAudience, setProdAudience] = useState<GenderAudience>('UNSPECIFIED');
  const [prodFabric, setProdFabric] = useState('');
  const [prodFit, setProdFit] = useState('');
  const [prodSeason, setProdSeason] = useState('');
  const [prodBasePrice, setProdBasePrice] = useState('');
  const [prodDescription, setProdDescription] = useState('');
  const [prodCare, setProdCare] = useState('');
  const [prodTrackSerials, setProdTrackSerials] = useState(false);

  // Serial tracking panel state
  const [productSerials, setProductSerials] = useState<ItemSerialNumber[]>([]);
  const [serialsLoading, setSerialsLoading] = useState(false);
  const [serialStatusFilter, setSerialStatusFilter] = useState<SerialStatus | ''>('');
  const [serialVariantFilter, setSerialVariantFilter] = useState('');
  const [serialSearch, setSerialSearch] = useState('');
  const [editingSerialId, setEditingSerialId] = useState<string | null>(null);
  const [editingSerialNotes, setEditingSerialNotes] = useState('');

  // Variant form state
  const [showNewVariant, setShowNewVariant] = useState(false);
  const [varSize, setVarSize] = useState('');
  const [varColor, setVarColor] = useState('');
  const [varSku, setVarSku] = useState('');
  const [varBarcodeType, setVarBarcodeType] = useState<BarcodeType>('INTERNAL_CODE128');
  const [varBarcode, setVarBarcode] = useState('');
  const [varPriceOverride, setVarPriceOverride] = useState('');

  // Image upload queue, edit metadata, and replace state
  const [uploadQueue, setUploadQueue] = useState<PendingImageUpload[]>([]);
  const uploadInputRef = useRef<HTMLInputElement | null>(null);
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const activePreviewUrlsRef = useRef<Set<string>>(new Set());

  const [editingImageId, setEditingImageId] = useState<string | null>(null);
  const [editImagePhotoType, setEditImagePhotoType] = useState<ProductPhotoType>('OTHER');
  const [editImageVariantId, setEditImageVariantId] = useState('');
  const [editImageAltText, setEditImageAltText] = useState('');

  const [replaceTargetId, setReplaceTargetId] = useState<string | null>(null);
  const [replaceFile, setReplaceFile] = useState<File | null>(null);
  const [replacePreviewUrl, setReplacePreviewUrl] = useState<string | null>(null);
  const [codePreviewTarget, setCodePreviewTarget] = useState<CodePreviewTarget | null>(null);

  const registerPreviewUrl = useCallback((file: File): string => {
    const url = URL.createObjectURL(file);
    activePreviewUrlsRef.current.add(url);
    return url;
  }, []);

  const revokePreviewUrl = useCallback((url: string | null | undefined) => {
    if (!url || !activePreviewUrlsRef.current.has(url)) return;
    URL.revokeObjectURL(url);
    activePreviewUrlsRef.current.delete(url);
  }, []);

  const clearPendingImageState = useCallback(() => {
    setUploadQueue((prev) => {
      prev.forEach((item) => revokePreviewUrl(item.previewUrl));
      return [];
    });
    setReplacePreviewUrl((prev) => {
      revokePreviewUrl(prev);
      return null;
    });
    setReplaceFile(null);
    setReplaceTargetId(null);
    setEditingImageId(null);
    if (uploadInputRef.current) uploadInputRef.current.value = '';
    if (replaceInputRef.current) replaceInputRef.current.value = '';
  }, [revokePreviewUrl]);

  useEffect(() => {
    const tracked = activePreviewUrlsRef.current;
    return () => {
      tracked.forEach((url) => URL.revokeObjectURL(url));
      tracked.clear();
    };
  }, []);

  useEffect(() => {
    clearPendingImageState();
    setCodePreviewTarget(null);
    setSerialVariantFilter('');
    setEditingSerialId(null);
    setEditingSerialNotes('');
  }, [selectedProductId, shop.id, clearPendingImageState]);

  const shopWritable = shop.status !== 'INACTIVE' && shop.status !== 'SUSPENDED';

  const loadCatalog = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const params: Record<string, string> = {};
      if (searchQuery.trim()) params.search = searchQuery.trim();
      if (canManageCatalog && statusFilter) params.status = statusFilter;
      if (categoryFilter) params.category = categoryFilter;

      const [catRes, prodRes] = await Promise.all([
        apiClient.get<ProductCategory[]>(`/api/v1/shops/${shop.id}/categories/`),
        apiClient.get<Product[]>(`/api/v1/shops/${shop.id}/products/`, { params }),
      ]);
      setCategories(catRes.data);
      setProducts(prodRes.data);
      if (prodRes.data.length > 0) {
        const stillExists = prodRes.data.find((p) => p.id === selectedProductId);
        if (!stillExists) setSelectedProductId(prodRes.data[0].id);
      } else {
        setSelectedProductId(null);
      }
    } catch (err: any) {
      setError(extractErr(err, 'Failed to load shop catalog.'));
    } finally {
      setIsLoading(false);
    }
  }, [shop.id, searchQuery, statusFilter, categoryFilter, canManageCatalog, selectedProductId]);

  useEffect(() => {
    loadCatalog();
  }, [loadCatalog]);

  const selectedProduct = products.find((p) => p.id === selectedProductId) || null;

  const loadProductSerials = useCallback(async () => {
    if (!selectedProduct || !selectedProduct.track_serial_numbers) {
      setProductSerials([]);
      return;
    }
    setSerialsLoading(true);
    try {
      const params: Record<string, string> = {};
      if (serialStatusFilter) params.status = serialStatusFilter;
      if (serialVariantFilter) params.variant_id = serialVariantFilter;
      if (serialSearch.trim()) params.search = serialSearch.trim();
      const res = await apiClient.get<ItemSerialNumber[]>(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/serials/`,
        { params }
      );
      setProductSerials(res.data);
    } catch (err: any) {
      setError(extractErr(err, 'Failed to load product serial numbers.'));
    } finally {
      setSerialsLoading(false);
    }
  }, [shop.id, selectedProduct, serialStatusFilter, serialVariantFilter, serialSearch]);

  useEffect(() => {
    loadProductSerials();
  }, [loadProductSerials]);

  const handleSaveSerialNotes = async (serialId: string) => {
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.patch<ItemSerialNumber>(
        `/api/v1/shops/${shop.id}/serials/${serialId}/`,
        { notes: editingSerialNotes }
      );
      setEditingSerialId(null);
      await loadProductSerials();
      setNotice('Serial notes updated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to update serial notes.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const canManageSelectedImages =
    Boolean(selectedProduct) &&
    shopWritable &&
    ((canManageCatalog && selectedProduct!.status !== 'ARCHIVED') ||
      (canManageImages && selectedProduct!.status === 'ACTIVE' && shop.status === 'ACTIVE'));

  const resetProductForm = () => {
    setEditingProductId(null);
    setProdName('');
    setProdCode('');
    setProdCategoryId('');
    setProdBrand('');
    setProdAudience('UNSPECIFIED');
    setProdFabric('');
    setProdFit('');
    setProdSeason('');
    setProdBasePrice('');
    setProdDescription('');
    setProdCare('');
    setProdTrackSerials(false);
    setShowProductForm(false);
  };

  const openEditProduct = (product: Product) => {
    setEditingProductId(product.id);
    setProdName(product.name);
    setProdCode(product.product_code);
    setProdCategoryId(product.category || '');
    setProdBrand(product.brand || '');
    setProdAudience(product.gender_audience);
    setProdFabric(product.fabric || '');
    setProdFit(product.fit || '');
    setProdSeason(product.season || '');
    setProdBasePrice(product.base_price ?? '');
    setProdDescription(product.description || '');
    setProdCare(product.care_instructions || '');
    setProdTrackSerials(Boolean(product.track_serial_numbers));
    setShowProductForm(true);
  };

  const handleCreateCategory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${shop.id}/categories/`, {
        name: catName,
        parent_id: catParentId || null,
      });
      setCatName('');
      setCatParentId('');
      setShowNewCategory(false);
      await loadCatalog();
      setNotice('Category created.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to create category.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeactivateCategory = async (categoryId: string) => {
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.delete(`/api/v1/shops/${shop.id}/categories/${categoryId}/`);
      await loadCatalog();
      setNotice('Category deactivated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to deactivate category.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSaveProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, any> = {
        name: prodName,
        category_id: prodCategoryId || null,
        brand: prodBrand,
        gender_audience: prodAudience,
        fabric: prodFabric,
        fit: prodFit,
        season: prodSeason,
        base_price: prodBasePrice.trim() ? prodBasePrice.trim() : null,
        description: prodDescription,
        care_instructions: prodCare,
        track_serial_numbers: prodTrackSerials,
      };
      if (editingProductId) {
        const res = await apiClient.patch<Product>(
          `/api/v1/shops/${shop.id}/products/${editingProductId}/`,
          payload
        );
        resetProductForm();
        await loadCatalog();
        setSelectedProductId(res.data.id);
        setNotice(`Updated product "${res.data.name}".`);
      } else {
        if (prodCode.trim()) payload.product_code = prodCode.trim();
        const res = await apiClient.post<Product>(`/api/v1/shops/${shop.id}/products/`, payload);
        resetProductForm();
        await loadCatalog();
        setSelectedProductId(res.data.id);
        setNotice(`Draft product "${res.data.name}" created. Activate when ready.`);
      }
    } catch (err: any) {
      setError(extractErr(err, 'Unable to save product.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleActivateProduct = async (productId: string) => {
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${shop.id}/products/${productId}/activate/`, {});
      await loadCatalog();
      setNotice('Product activated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to activate product.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleArchiveProduct = async (productId: string) => {
    if (!canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(`/api/v1/shops/${shop.id}/products/${productId}/archive/`, {});
      await loadCatalog();
      setNotice('Product archived.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to archive product.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreateVariant = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProduct || !canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const payload: Record<string, any> = {
        size: varSize,
        color: varColor,
        barcode_type: varBarcodeType,
      };
      if (varSku.trim()) payload.sku = varSku.trim();
      if (varBarcodeType !== 'NONE' && varBarcode.trim()) payload.internal_barcode = varBarcode.trim();
      if (varPriceOverride.trim()) payload.price_override = varPriceOverride.trim();

      await apiClient.post(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/variants/`,
        payload
      );
      setVarSize('');
      setVarColor('');
      setVarSku('');
      setVarBarcode('');
      setVarPriceOverride('');
      setShowNewVariant(false);
      await loadCatalog();
      setNotice('Variant / SKU added.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to add variant.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleToggleVariantActive = async (variant: ProductVariant) => {
    if (!selectedProduct || !canManageCatalog || !shopWritable || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      if (variant.is_active) {
        await apiClient.delete(
          `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/variants/${variant.id}/`
        );
        setNotice(`SKU ${variant.sku} deactivated.`);
      } else {
        await apiClient.patch(
          `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/variants/${variant.id}/`,
          { is_active: true }
        );
        setNotice(`SKU ${variant.sku} reactivated.`);
      }
      await loadCatalog();
    } catch (err: any) {
      setError(extractErr(err, 'Unable to update variant status.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSelectUploadFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (uploadInputRef.current) uploadInputRef.current.value = '';
    if (!selectedProduct || files.length === 0) return;

    setError(null);
    const existingCount = selectedProduct.images.length;
    const availableSlots = Math.max(0, MAX_IMAGES_PER_PRODUCT - existingCount - uploadQueue.length);
    const issues: string[] = [];
    const additions: PendingImageUpload[] = [];

    for (const file of files) {
      if (additions.length >= availableSlots) {
        issues.push(`Maximum limit of ${MAX_IMAGES_PER_PRODUCT} photos per product reached.`);
        break;
      }
      const validationErr = validateClientImageFile(file);
      if (validationErr) {
        issues.push(validationErr);
        continue;
      }
      const noImagesYet = existingCount === 0 && uploadQueue.length === 0 && additions.length === 0;
      additions.push({
        localId: `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
        file,
        previewUrl: registerPreviewUrl(file),
        photoType: noImagesYet ? 'FRONT' : 'OTHER',
        variantId: '',
        altText: '',
        isPrimary: noImagesYet,
      });
    }

    if (issues.length > 0) {
      setError(issues.join(' '));
    }
    if (additions.length > 0) {
      setUploadQueue((prev) => [...prev, ...additions]);
    }
  };

  const handleUpdateQueuedItem = (
    localId: string,
    patch: Partial<Pick<PendingImageUpload, 'photoType' | 'variantId' | 'altText' | 'isPrimary'>>
  ) => {
    setUploadQueue((prev) =>
      prev.map((item) => {
        if (item.localId === localId) {
          return { ...item, ...patch };
        }
        if (patch.isPrimary) {
          return { ...item, isPrimary: false };
        }
        return item;
      })
    );
  };

  const handleMoveQueuedItem = (index: number, direction: -1 | 1) => {
    const targetIdx = index + direction;
    if (targetIdx < 0 || targetIdx >= uploadQueue.length) return;
    setUploadQueue((prev) => {
      const next = [...prev];
      const [moved] = next.splice(index, 1);
      next.splice(targetIdx, 0, moved);
      return next;
    });
  };

  const handleRemoveQueuedItem = (localId: string) => {
    setUploadQueue((prev) => {
      const target = prev.find((item) => item.localId === localId);
      if (target) revokePreviewUrl(target.previewUrl);
      return prev.filter((item) => item.localId !== localId);
    });
  };

  const handleUploadQueue = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProduct || !canManageSelectedImages || uploadQueue.length === 0 || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    let uploadedCount = 0;
    try {
      const snapshot = [...uploadQueue];
      for (const item of snapshot) {
        const formData = new FormData();
        formData.append('image', item.file);
        formData.append('photo_type', item.photoType);
        formData.append('alt_text', item.altText);
        formData.append('is_primary', item.isPrimary ? 'true' : 'false');
        if (item.variantId) formData.append('variant_id', item.variantId);

        await apiClient.post(
          `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/`,
          formData
        );
        uploadedCount += 1;
        revokePreviewUrl(item.previewUrl);
        setUploadQueue((prev) => prev.filter((q) => q.localId !== item.localId));
      }
      if (uploadInputRef.current) uploadInputRef.current.value = '';
      await loadCatalog();
      setNotice(`Uploaded ${uploadedCount} product photo${uploadedCount === 1 ? '' : 's'}.`);
    } catch (err: any) {
      if (uploadedCount > 0) {
        await loadCatalog();
      }
      setError(extractErr(err, 'Unable to upload photo.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const openEditImageMetadata = (img: ProductImage) => {
    setReplacePreviewUrl((prev) => {
      revokePreviewUrl(prev);
      return null;
    });
    setReplaceFile(null);
    setReplaceTargetId(null);
    if (replaceInputRef.current) replaceInputRef.current.value = '';
    setEditingImageId(img.id);
    setEditImagePhotoType(img.photo_type || 'OTHER');
    setEditImageVariantId(img.variant || '');
    setEditImageAltText(img.alt_text || '');
  };

  const handleSaveImageMetadata = async (imageId: string) => {
    if (!selectedProduct || !canManageSelectedImages || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.patch(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/${imageId}/`,
        {
          photo_type: editImagePhotoType,
          variant_id: editImageVariantId || null,
          alt_text: editImageAltText,
        }
      );
      setEditingImageId(null);
      await loadCatalog();
      setNotice('Photo details updated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to update photo details.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const openReplaceImage = (imageId: string) => {
    setEditingImageId(null);
    setReplacePreviewUrl((prev) => {
      revokePreviewUrl(prev);
      return null;
    });
    setReplaceFile(null);
    setReplaceTargetId(imageId);
    if (replaceInputRef.current) replaceInputRef.current.value = '';
  };

  const handleSelectReplaceFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] || null;
    if (replaceInputRef.current) replaceInputRef.current.value = '';
    if (!file) return;
    setError(null);
    const validationErr = validateClientImageFile(file);
    if (validationErr) {
      setError(validationErr);
      return;
    }
    setReplacePreviewUrl((prev) => {
      revokePreviewUrl(prev);
      return registerPreviewUrl(file);
    });
    setReplaceFile(file);
  };

  const cancelReplaceImage = () => {
    setReplacePreviewUrl((prev) => {
      revokePreviewUrl(prev);
      return null;
    });
    setReplaceFile(null);
    setReplaceTargetId(null);
    if (replaceInputRef.current) replaceInputRef.current.value = '';
  };

  const handleConfirmReplaceImage = async (imageId: string) => {
    if (!selectedProduct || !canManageSelectedImages || !replaceFile || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      const formData = new FormData();
      formData.append('image', replaceFile);
      await apiClient.patch(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/${imageId}/`,
        formData
      );
      cancelReplaceImage();
      await loadCatalog();
      setNotice('Product photo replaced safely.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to replace product photo.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSetPrimaryImage = async (imageId: string) => {
    if (!selectedProduct || !canManageSelectedImages || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/${imageId}/set-primary/`,
        {}
      );
      await loadCatalog();
      setNotice('Primary product image updated.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to set primary image.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleMoveImage = async (images: ProductImage[], index: number, direction: -1 | 1) => {
    if (!selectedProduct || !canManageSelectedImages || isSubmitting) return;
    const targetIdx = index + direction;
    if (targetIdx < 0 || targetIdx >= images.length) return;
    const ordered = [...images];
    const [item] = ordered.splice(index, 1);
    ordered.splice(targetIdx, 0, item);

    setError(null);
    setIsSubmitting(true);
    try {
      await apiClient.post(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/reorder/`,
        { image_ids: ordered.map((img) => img.id) }
      );
      await loadCatalog();
    } catch (err: any) {
      setError(extractErr(err, 'Unable to reorder images.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeleteImage = async (imageId: string) => {
    if (!selectedProduct || !canManageSelectedImages || isSubmitting) return;
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await apiClient.delete(
        `/api/v1/shops/${shop.id}/products/${selectedProduct.id}/images/${imageId}/`
      );
      if (replaceTargetId === imageId) {
        cancelReplaceImage();
      }
      if (editingImageId === imageId) {
        setEditingImageId(null);
      }
      await loadCatalog();
      setNotice('Product image deleted.');
    } catch (err: any) {
      setError(extractErr(err, 'Unable to delete product image.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 text-sm px-4 py-3 rounded-lg">
          {error}
        </div>
      )}
      {notice && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-700 text-sm px-4 py-3 rounded-lg">
          {notice}
        </div>
      )}

      {/* Catalog Controls Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[260px]">
          <div className="relative flex-1 max-w-xs">
            <Search className="w-4 h-4 text-gray-400 absolute left-3 top-2.5" />
            <input
              type="text"
              placeholder="Search name, SKU, barcode..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500"
            />
          </div>
          {canManageCatalog && (
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
            >
              <option value="">All Statuses</option>
              <option value="DRAFT">Draft</option>
              <option value="ACTIVE">Active</option>
              <option value="ARCHIVED">Archived</option>
            </select>
          )}
          <select
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value)}
            className="px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
          >
            <option value="">All Categories</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} {!c.is_active ? '(Inactive)' : ''}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={loadCatalog}
            className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-sm border border-gray-300 rounded-lg hover:bg-gray-50"
          >
            <RefreshCw className={`w-4 h-4 ${isLoading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>

        {canManageCatalog && shopWritable && (
          <div className="flex items-center space-x-2">
            <button
              type="button"
              onClick={() => setShowNewCategory((v) => !v)}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-sm font-medium border border-gray-300 rounded-lg hover:bg-gray-50"
            >
              <FolderTree className="w-4 h-4" />
              <span>New Category</span>
            </button>
            <button
              type="button"
              onClick={() => {
                resetProductForm();
                setShowProductForm(true);
              }}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-sm font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
            >
              <Plus className="w-4 h-4" />
              <span>New Product</span>
            </button>
          </div>
        )}
      </div>

      {/* Category Creation & Strip */}
      {showNewCategory && canManageCatalog && shopWritable && (
        <form
          onSubmit={handleCreateCategory}
          className="bg-gray-50 border border-gray-200 rounded-lg p-4 flex flex-wrap items-end gap-3"
        >
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Category Name</label>
            <input
              type="text"
              required
              value={catName}
              onChange={(e) => setCatName(e.target.value)}
              placeholder="e.g., Men's Formal Shirts"
              className="px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Parent Category</label>
            <select
              value={catParentId}
              onChange={(e) => setCatParentId(e.target.value)}
              className="px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
            >
              <option value="">Top Level</option>
              {categories
                .filter((c) => c.is_active)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={isSubmitting}
            className="px-3 py-1.5 text-sm font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
          >
            Save Category
          </button>
        </form>
      )}

      {categories.length > 0 && canManageCatalog && (
        <div className="flex flex-wrap gap-2">
          {categories.map((cat) => (
            <span
              key={cat.id}
              className={`inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-full text-xs border ${
                cat.is_active
                  ? 'bg-white border-gray-200 text-gray-700'
                  : 'bg-gray-100 border-gray-200 text-gray-400 line-through'
              }`}
            >
              <Tag className="w-3 h-3" />
              <span>{cat.name}</span>
              {cat.is_active && shopWritable && (
                <button
                  type="button"
                  title="Deactivate Category"
                  onClick={() => handleDeactivateCategory(cat.id)}
                  className="text-gray-400 hover:text-red-600 ml-1"
                >
                  ×
                </button>
              )}
            </span>
          ))}
        </div>
      )}

      {/* Product Create / Edit Form */}
      {showProductForm && canManageCatalog && shopWritable && (
        <form
          onSubmit={handleSaveProduct}
          className="bg-gray-50 border border-gray-200 rounded-xl p-5 space-y-4"
        >
          <div className="flex items-center justify-between">
            <h4 className="font-semibold text-gray-900">
              {editingProductId ? 'Edit Product Details' : 'Create New Draft Product'}
            </h4>
            <button
              type="button"
              onClick={resetProductForm}
              className="text-xs text-gray-500 hover:text-gray-700"
            >
              Cancel
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Product Name *</label>
              <input
                type="text"
                required
                value={prodName}
                onChange={(e) => setProdName(e.target.value)}
                placeholder="Oxford Slim Shirt"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">
                Product Code {editingProductId ? '(Immutable)' : '(Optional auto)'}
              </label>
              <input
                type="text"
                disabled={Boolean(editingProductId)}
                value={prodCode}
                onChange={(e) => setProdCode(e.target.value)}
                placeholder="PRD-0001"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Category</label>
              <select
                value={prodCategoryId}
                onChange={(e) => setProdCategoryId(e.target.value)}
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              >
                <option value="">Uncategorized</option>
                {categories
                  .filter((c) => c.is_active)
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Brand</label>
              <input
                type="text"
                value={prodBrand}
                onChange={(e) => setProdBrand(e.target.value)}
                placeholder="RetailOne Basics"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Audience</label>
              <select
                value={prodAudience}
                onChange={(e) => setProdAudience(e.target.value as GenderAudience)}
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              >
                <option value="UNSPECIFIED">Unspecified</option>
                <option value="MEN">Men</option>
                <option value="WOMEN">Women</option>
                <option value="UNISEX">Unisex</option>
                <option value="KIDS">Kids</option>
                <option value="BOYS">Boys</option>
                <option value="GIRLS">Girls</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Base Price</label>
              <input
                type="number"
                step="0.01"
                min="0"
                value={prodBasePrice}
                onChange={(e) => setProdBasePrice(e.target.value)}
                placeholder="0.00"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Fabric</label>
              <input
                type="text"
                value={prodFabric}
                onChange={(e) => setProdFabric(e.target.value)}
                placeholder="100% Cotton"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Fit</label>
              <input
                type="text"
                value={prodFit}
                onChange={(e) => setProdFit(e.target.value)}
                placeholder="Slim Fit"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Season</label>
              <input
                type="text"
                value={prodSeason}
                onChange={(e) => setProdSeason(e.target.value)}
                placeholder="SS26"
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
          </div>

          <div className="flex items-start gap-2.5 bg-white border border-gray-200 rounded-lg p-3">
            <input
              id="prod-track-serials"
              type="checkbox"
              checked={prodTrackSerials}
              onChange={(e) => setProdTrackSerials(e.target.checked)}
              className="mt-0.5 rounded border-gray-300 text-brand-600 focus:ring-brand-500"
            />
            <label htmlFor="prod-track-serials" className="text-xs text-gray-700 cursor-pointer">
              <span className="font-medium text-gray-900 block">
                Track Individual Item Serial Numbers (ITEM-000001)
              </span>
              <span className="text-gray-500">
                Enable optional per-unit serial tracking across branch receipts, transfers, counter POS sales, and returns.
              </span>
            </label>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Description</label>
              <textarea
                rows={2}
                value={prodDescription}
                onChange={(e) => setProdDescription(e.target.value)}
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Care Instructions</label>
              <textarea
                rows={2}
                value={prodCare}
                onChange={(e) => setProdCare(e.target.value)}
                className="w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg bg-white"
              />
            </div>
          </div>

          <div className="flex items-center justify-end space-x-2">
            <button
              type="submit"
              disabled={isSubmitting}
              className="px-4 py-1.5 text-sm font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700"
            >
              {editingProductId ? 'Save Changes' : 'Create Draft Product'}
            </button>
          </div>
        </form>
      )}

      {/* Main Catalog Split View */}
      {isLoading && products.length === 0 ? (
        <div className="flex items-center justify-center py-12 text-gray-500 text-sm">
          <Loader2 className="w-5 h-5 animate-spin mr-2" />
          Loading catalog...
        </div>
      ) : products.length === 0 ? (
        <div className="text-center py-12 border border-dashed border-gray-300 rounded-xl">
          <Package className="w-8 h-8 text-gray-400 mx-auto mb-2" />
          <p className="text-sm font-medium text-gray-700">No catalog products found</p>
          <p className="text-xs text-gray-500 mt-1">
            {canManageCatalog
              ? 'Create a draft product above to define variants, SKUs, and photography.'
              : 'No active products are currently published in this shop catalog.'}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Product List */}
          <div className="lg:col-span-5 space-y-2.5 max-h-[680px] overflow-y-auto pr-1">
            {products.map((product) => {
              const primaryImg = product.images.find((i) => i.is_primary) || product.images[0];
              const isSelected = product.id === selectedProduct?.id;
              return (
                <button
                  key={product.id}
                  type="button"
                  onClick={() => setSelectedProductId(product.id)}
                  className={`w-full text-left p-3 rounded-xl border transition flex items-start space-x-3 ${
                    isSelected
                      ? 'border-brand-500 bg-brand-50/40 ring-1 ring-brand-500'
                      : 'border-gray-200 bg-white hover:border-gray-300'
                  }`}
                >
                  <div className="w-14 h-14 rounded-lg bg-gray-100 border border-gray-200 flex items-center justify-center overflow-hidden flex-shrink-0">
                    {primaryImg?.image_url ? (
                      <img
                        src={resolveImageUrl(primaryImg.image_url)}
                        alt={primaryImg.alt_text || product.name}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <Package className="w-5 h-5 text-gray-400" />
                    )}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-gray-900 truncate">{product.name}</p>
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                          PRODUCT_STATUS_BADGE[product.status] || ''
                        }`}
                      >
                        {product.status}
                      </span>
                    </div>
                    <p className="text-xs text-gray-500 mt-0.5">
                      {product.product_code}
                      {product.category_name ? ` · ${product.category_name}` : ''}
                    </p>
                    <div className="flex items-center justify-between text-xs text-gray-600 mt-1">
                      <span>{product.variants.length} variant(s)</span>
                      <span className="font-medium">
                        {product.base_price !== null ? `${product.base_price}` : 'Price unset'}
                      </span>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Selected Product Detail */}
          <div className="lg:col-span-7">
            {selectedProduct && (
              <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-gray-100 pb-4">
                  <div>
                    <div className="flex items-center space-x-2">
                      <h3 className="text-lg font-bold text-gray-900">{selectedProduct.name}</h3>
                      <span
                        className={`text-xs font-medium px-2 py-0.5 rounded-full border ${
                          PRODUCT_STATUS_BADGE[selectedProduct.status] || ''
                        }`}
                      >
                        {selectedProduct.status}
                      </span>
                      {selectedProduct.track_serial_numbers && (
                        <span className="text-[11px] font-medium px-2 py-0.5 rounded-full border bg-indigo-50 text-indigo-700 border-indigo-200">
                          Serialized
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-gray-500 mt-1">
                      Code: <span className="font-mono">{selectedProduct.product_code}</span> · Slug:{' '}
                      <span className="font-mono">{selectedProduct.slug}</span>
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        setCodePreviewTarget({
                          kind: 'QR',
                          shopId: shop.id,
                          productId: selectedProduct.id,
                          title: selectedProduct.name,
                          subtitle: `Product ${selectedProduct.product_code}`,
                          codeText: selectedProduct.product_code,
                          shopName: shop.name,
                        })
                      }
                      className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50"
                    >
                      <QrCode className="w-3.5 h-3.5" />
                      <span>Product QR</span>
                    </button>
                    {canManageCatalog && shopWritable && (
                      <>
                        {selectedProduct.status !== 'ARCHIVED' && (
                          <button
                            type="button"
                            onClick={() => openEditProduct(selectedProduct)}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium border border-gray-300 rounded-lg hover:bg-gray-50"
                          >
                            <Edit3 className="w-3.5 h-3.5" />
                            <span>Edit</span>
                          </button>
                        )}
                        {selectedProduct.status === 'DRAFT' && (
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => handleActivateProduct(selectedProduct.id)}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium bg-green-600 text-white rounded-lg hover:bg-green-700"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Activate</span>
                          </button>
                        )}
                        {selectedProduct.status !== 'ARCHIVED' && (
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => handleArchiveProduct(selectedProduct.id)}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium border border-red-200 text-red-700 rounded-lg hover:bg-red-50"
                          >
                            <Archive className="w-3.5 h-3.5" />
                            <span>Archive</span>
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </div>

                {/* Metadata Grid */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                  <div className="bg-gray-50 p-2.5 rounded-lg">
                    <span className="text-gray-500 block">Brand</span>
                    <span className="font-medium text-gray-900">{selectedProduct.brand || '—'}</span>
                  </div>
                  <div className="bg-gray-50 p-2.5 rounded-lg">
                    <span className="text-gray-500 block">Base Price</span>
                    <span className="font-medium text-gray-900">
                      {selectedProduct.base_price !== null ? selectedProduct.base_price : '—'}
                    </span>
                  </div>
                  <div className="bg-gray-50 p-2.5 rounded-lg">
                    <span className="text-gray-500 block">Audience / Fit</span>
                    <span className="font-medium text-gray-900">
                      {selectedProduct.gender_audience}
                      {selectedProduct.fit ? ` · ${selectedProduct.fit}` : ''}
                    </span>
                  </div>
                  <div className="bg-gray-50 p-2.5 rounded-lg">
                    <span className="text-gray-500 block">Fabric / Season</span>
                    <span className="font-medium text-gray-900">
                      {selectedProduct.fabric || '—'}
                      {selectedProduct.season ? ` · ${selectedProduct.season}` : ''}
                    </span>
                  </div>
                </div>

                {/* Variants & SKUs Section */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h4 className="text-sm font-semibold text-gray-900 flex items-center space-x-1.5">
                      <Barcode className="w-4 h-4 text-gray-500" />
                      <span>Variants &amp; Internal SKUs</span>
                    </h4>
                    {canManageCatalog && shopWritable && selectedProduct.status !== 'ARCHIVED' && (
                      <button
                        type="button"
                        onClick={() => setShowNewVariant((v) => !v)}
                        className="inline-flex items-center space-x-1 text-xs font-medium text-brand-600 hover:text-brand-700"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        <span>Add Variant</span>
                      </button>
                    )}
                  </div>

                  {showNewVariant && canManageCatalog && shopWritable && (
                    <form
                      onSubmit={handleCreateVariant}
                      className="bg-gray-50 border border-gray-200 rounded-lg p-3 grid grid-cols-2 sm:grid-cols-3 gap-2.5"
                    >
                      <input
                        type="text"
                        required
                        placeholder="Size (e.g., M, L, 32)"
                        value={varSize}
                        onChange={(e) => setVarSize(e.target.value)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      />
                      <input
                        type="text"
                        required
                        placeholder="Color (e.g., Navy)"
                        value={varColor}
                        onChange={(e) => setVarColor(e.target.value)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      />
                      <input
                        type="text"
                        placeholder="SKU (optional auto)"
                        value={varSku}
                        onChange={(e) => setVarSku(e.target.value)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      />
                      <select
                        value={varBarcodeType}
                        onChange={(e) => setVarBarcodeType(e.target.value as BarcodeType)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      >
                        <option value="INTERNAL_CODE128">Internal Code-128</option>
                        <option value="NONE">No Barcode</option>
                      </select>
                      <input
                        type="text"
                        disabled={varBarcodeType === 'NONE'}
                        placeholder="Internal Barcode (optional auto)"
                        value={varBarcode}
                        onChange={(e) => setVarBarcode(e.target.value)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white disabled:bg-gray-100"
                      />
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        placeholder="Price override (optional)"
                        value={varPriceOverride}
                        onChange={(e) => setVarPriceOverride(e.target.value)}
                        className="px-2.5 py-1.5 text-xs border border-gray-300 rounded-lg bg-white"
                      />
                      <div className="col-span-2 sm:col-span-3 flex justify-end space-x-2">
                        <button
                          type="button"
                          onClick={() => setShowNewVariant(false)}
                          className="px-2.5 py-1 text-xs text-gray-600"
                        >
                          Cancel
                        </button>
                        <button
                          type="submit"
                          disabled={isSubmitting}
                          className="px-3 py-1 text-xs font-medium bg-brand-600 text-white rounded-lg"
                        >
                          Save Variant
                        </button>
                      </div>
                    </form>
                  )}

                  {selectedProduct.variants.length === 0 ? (
                    <p className="text-xs text-gray-500">No variants added yet.</p>
                  ) : (
                    <div className="overflow-x-auto border border-gray-200 rounded-lg">
                      <table className="min-w-full text-xs">
                        <thead className="bg-gray-50 text-gray-600">
                          <tr>
                            <th className="text-left px-3 py-2 font-medium">SKU</th>
                            <th className="text-left px-3 py-2 font-medium">Size / Color</th>
                            <th className="text-left px-3 py-2 font-medium">Internal Barcode</th>
                            <th className="text-left px-3 py-2 font-medium">Price</th>
                            <th className="text-left px-3 py-2 font-medium">Status</th>
                            <th className="text-right px-3 py-2 font-medium">Codes &amp; Actions</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                          {selectedProduct.variants.map((v) => (
                            <tr key={v.id}>
                              <td className="px-3 py-2 font-mono text-gray-900">{v.sku}</td>
                              <td className="px-3 py-2 text-gray-700">
                                {v.size} / {v.color}
                              </td>
                              <td className="px-3 py-2 font-mono text-gray-600">
                                {v.internal_barcode || 'NONE'}
                              </td>
                              <td className="px-3 py-2 text-gray-700">
                                {v.price_override !== null
                                  ? `${v.price_override} (Override)`
                                  : selectedProduct.base_price ?? '—'}
                              </td>
                              <td className="px-3 py-2">
                                <span
                                  className={`px-1.5 py-0.5 rounded text-[11px] ${
                                    v.is_active
                                      ? 'bg-green-50 text-green-700'
                                      : 'bg-gray-100 text-gray-500'
                                  }`}
                                >
                                  {v.is_active ? 'Active' : 'Inactive'}
                                </span>
                              </td>
                                <td className="px-3 py-2 text-right">
                                  <div className="inline-flex items-center justify-end gap-2">
                                    {v.barcode_type === 'INTERNAL_CODE128' && v.internal_barcode && (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          setCodePreviewTarget({
                                            kind: 'BARCODE',
                                            shopId: shop.id,
                                            productId: selectedProduct.id,
                                            variantId: v.id,
                                            title: selectedProduct.name,
                                            subtitle: `SKU: ${v.sku} · ${v.size} / ${v.color}`,
                                            codeText: v.internal_barcode,
                                            shopName: shop.name,
                                          })
                                        }
                                        className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                        title="Preview / Print Code-128 Barcode"
                                      >
                                        <Barcode className="w-3.5 h-3.5" />
                                        <span>Barcode</span>
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setCodePreviewTarget({
                                          kind: 'QR',
                                          shopId: shop.id,
                                          productId: selectedProduct.id,
                                          variantId: v.id,
                                          title: selectedProduct.name,
                                          subtitle: `SKU: ${v.sku} · ${v.size} / ${v.color}`,
                                          codeText: v.sku,
                                          shopName: shop.name,
                                        })
                                      }
                                      className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                      title="Preview / Verify Dynamic QR Tag"
                                    >
                                      <QrCode className="w-3.5 h-3.5" />
                                      <span>QR</span>
                                    </button>
                                    {canManageCatalog && shopWritable && (
                                      <button
                                        type="button"
                                        onClick={() => handleToggleVariantActive(v)}
                                        className="text-xs text-brand-600 hover:underline"
                                      >
                                        {v.is_active ? 'Deactivate' : 'Activate'}
                                      </button>
                                    )}
                                  </div>
                                </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {/* Product Serial Numbers Section */}
                {selectedProduct.track_serial_numbers && (
                  <div className="space-y-3 border-t border-gray-100 pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h4 className="text-sm font-semibold text-gray-900 flex items-center space-x-1.5">
                        <Hash className="w-4 h-4 text-indigo-600" />
                        <span>Tracked Item Serial Numbers ({productSerials.length})</span>
                      </h4>
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          value={serialStatusFilter}
                          onChange={(e) => setSerialStatusFilter(e.target.value as SerialStatus | '')}
                          className="px-2 py-1 text-xs border border-gray-300 rounded-lg bg-white"
                        >
                          <option value="">All Statuses</option>
                          <option value="IN_STOCK">IN_STOCK</option>
                          <option value="RESERVED">RESERVED</option>
                          <option value="SOLD">SOLD</option>
                          <option value="IN_TRANSIT">IN_TRANSIT</option>
                          <option value="RETURNED">RETURNED</option>
                          <option value="DAMAGED">DAMAGED</option>
                        </select>
                        <select
                          value={serialVariantFilter}
                          onChange={(e) => setSerialVariantFilter(e.target.value)}
                          className="px-2 py-1 text-xs border border-gray-300 rounded-lg bg-white"
                        >
                          <option value="">All SKUs</option>
                          {selectedProduct.variants.map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.sku}
                            </option>
                          ))}
                        </select>
                        <input
                          type="text"
                          value={serialSearch}
                          onChange={(e) => setSerialSearch(e.target.value)}
                          placeholder="Search serial..."
                          className="px-2 py-1 text-xs border border-gray-300 rounded-lg bg-white w-32"
                        />
                        <button
                          type="button"
                          onClick={loadProductSerials}
                          className="px-2 py-1 text-xs border border-gray-300 rounded-lg hover:bg-gray-50"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${serialsLoading ? 'animate-spin' : ''}`} />
                        </button>
                      </div>
                    </div>

                    {serialsLoading && productSerials.length === 0 ? (
                      <div className="text-xs text-gray-500 py-3">Loading serial numbers...</div>
                    ) : productSerials.length === 0 ? (
                      <div className="text-xs text-gray-500 bg-gray-50 border border-gray-200 rounded-lg p-3">
                        No serial numbers registered for this filter yet. Receive stock or register serials in the Inventory tab.
                      </div>
                    ) : (
                      <div className="overflow-x-auto border border-gray-200 rounded-lg max-h-64 overflow-y-auto">
                        <table className="min-w-full text-xs">
                          <thead className="bg-gray-50 text-gray-600 sticky top-0">
                            <tr>
                              <th className="text-left px-3 py-2 font-medium">Serial #</th>
                              <th className="text-left px-3 py-2 font-medium">SKU</th>
                              <th className="text-left px-3 py-2 font-medium">Branch</th>
                              <th className="text-left px-3 py-2 font-medium">Status</th>
                              <th className="text-left px-3 py-2 font-medium">Notes</th>
                              <th className="text-right px-3 py-2 font-medium">Codes</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-gray-100">
                            {productSerials.map((ser) => (
                              <tr key={ser.id}>
                                <td className="px-3 py-2 font-mono font-semibold text-gray-900">
                                  {ser.serial_number}
                                </td>
                                <td className="px-3 py-2 font-mono text-gray-700">
                                  {ser.variant_sku || '—'}
                                </td>
                                <td className="px-3 py-2 text-gray-600">
                                  {ser.branch_code || (ser.status === 'IN_TRANSIT' ? 'IN TRANSIT' : '—')}
                                </td>
                                <td className="px-3 py-2">
                                  <span className="px-1.5 py-0.5 rounded text-[11px] bg-gray-100 text-gray-800 font-medium">
                                    {ser.status}
                                  </span>
                                </td>
                                <td className="px-3 py-2 text-gray-600">
                                  {editingSerialId === ser.id ? (
                                    <div className="flex items-center gap-1">
                                      <input
                                        type="text"
                                        value={editingSerialNotes}
                                        onChange={(e) => setEditingSerialNotes(e.target.value)}
                                        className="px-1.5 py-0.5 text-xs border border-gray-300 rounded w-32"
                                      />
                                      <button
                                        type="button"
                                        disabled={isSubmitting}
                                        onClick={() => handleSaveSerialNotes(ser.id)}
                                        className="text-xs text-brand-600 hover:underline"
                                      >
                                        Save
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => setEditingSerialId(null)}
                                        className="text-xs text-gray-500 hover:underline"
                                      >
                                        Cancel
                                      </button>
                                    </div>
                                  ) : (
                                    <div className="flex items-center gap-1.5">
                                      <span className="truncate max-w-[140px]" title={ser.notes}>
                                        {ser.notes || '—'}
                                      </span>
                                      {canManageCatalog && shopWritable && (
                                        <button
                                          type="button"
                                          onClick={() => {
                                            setEditingSerialId(ser.id);
                                            setEditingSerialNotes(ser.notes || '');
                                          }}
                                          className="text-gray-400 hover:text-brand-600"
                                          title="Edit Serial Notes"
                                        >
                                          <Edit3 className="w-3 h-3" />
                                        </button>
                                      )}
                                    </div>
                                  )}
                                </td>
                                <td className="px-3 py-2 text-right">
                                  <div className="inline-flex items-center justify-end gap-2">
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setCodePreviewTarget({
                                          kind: 'BARCODE',
                                          shopId: shop.id,
                                          productId: selectedProduct.id,
                                          variantId: ser.variant || undefined,
                                          serialId: ser.id,
                                          title: selectedProduct.name,
                                          subtitle: `Serial ${ser.serial_number}${ser.variant_sku ? ` · ${ser.variant_sku}` : ''}`,
                                          codeText: ser.serial_number,
                                          shopName: shop.name,
                                        })
                                      }
                                      className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                      title="Preview / Print Serial Code-128 Barcode"
                                    >
                                      <Barcode className="w-3.5 h-3.5" />
                                      <span>Barcode</span>
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setCodePreviewTarget({
                                          kind: 'QR',
                                          shopId: shop.id,
                                          productId: selectedProduct.id,
                                          variantId: ser.variant || undefined,
                                          serialId: ser.id,
                                          title: selectedProduct.name,
                                          subtitle: `Serial ${ser.serial_number}${ser.variant_sku ? ` · ${ser.variant_sku}` : ''}`,
                                          codeText: ser.serial_number,
                                          shopName: shop.name,
                                        })
                                      }
                                      className="inline-flex items-center gap-1 text-xs text-gray-700 hover:text-brand-700 hover:underline"
                                      title="Preview / Verify Serial Dynamic QR Tag"
                                    >
                                      <QrCode className="w-3.5 h-3.5" />
                                      <span>QR</span>
                                    </button>
                                  </div>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}

                {/* Product Images Section */}
                <div className="space-y-3 border-t border-gray-100 pt-4">
                  <div className="flex items-center justify-between">
                    <h4 className="text-sm font-semibold text-gray-900 flex items-center space-x-1.5">
                      <ImagePlus className="w-4 h-4 text-gray-500" />
                      <span>Product Images ({selectedProduct.images.length}/10)</span>
                    </h4>
                    {!canManageCatalog && canManageImages && (
                      <span className="text-[11px] bg-blue-50 text-blue-700 px-2 py-0.5 rounded-full">
                        Image Management Only
                      </span>
                    )}
                  </div>

                  {selectedProduct.images.length > 0 ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                      {selectedProduct.images.map((img, idx) => {
                        const linkedVariant = img.variant
                          ? selectedProduct.variants.find((v) => v.id === img.variant)
                          : null;
                        const isEditingMeta = editingImageId === img.id;
                        const isReplacing = replaceTargetId === img.id;
                        return (
                          <div
                            key={img.id}
                            className="border border-gray-200 rounded-lg overflow-hidden bg-gray-50 flex flex-col"
                          >
                            <div className="relative h-32 bg-white">
                              {img.image_url && (
                                <img
                                  src={resolveImageUrl(img.image_url)}
                                  alt={img.alt_text || selectedProduct.name}
                                  className="w-full h-full object-cover"
                                />
                              )}
                              {img.is_primary && (
                                <span className="absolute top-1.5 left-1.5 bg-amber-500 text-white text-[10px] font-semibold px-1.5 py-0.5 rounded">
                                  Primary
                                </span>
                              )}
                              <span className="absolute top-1.5 right-1.5 bg-gray-900/75 text-white text-[10px] font-medium px-1.5 py-0.5 rounded">
                                {PHOTO_TYPE_LABELS[img.photo_type || 'OTHER']}
                              </span>
                            </div>

                            <div className="p-2.5 text-[11px] text-gray-600 space-y-2 flex-1 flex flex-col justify-between">
                              <div className="space-y-1">
                                <p className="truncate font-medium text-gray-800">
                                  {img.alt_text || img.original_filename || 'Product photo'}
                                </p>
                                <div className="flex flex-wrap items-center gap-1">
                                  <span className="px-1.5 py-0.5 rounded bg-white border border-gray-200 text-gray-600">
                                    {linkedVariant
                                      ? `${linkedVariant.size} / ${linkedVariant.color} (${linkedVariant.sku})`
                                      : 'All Variants'}
                                  </span>
                                </div>
                                <p className="text-gray-400">
                                  {img.width}×{img.height} · {Math.round(img.file_size_bytes / 1024)} KB
                                </p>
                              </div>

                              {isEditingMeta && canManageSelectedImages && (
                                <div className="bg-white border border-gray-200 rounded p-2 space-y-1.5">
                                  <select
                                    value={editImagePhotoType}
                                    onChange={(e) => setEditImagePhotoType(e.target.value as ProductPhotoType)}
                                    className="w-full px-2 py-1 text-[11px] border border-gray-300 rounded bg-white"
                                  >
                                    {PHOTO_TYPE_OPTIONS.map((opt) => (
                                      <option key={opt.value} value={opt.value}>
                                        Angle: {opt.label}
                                      </option>
                                    ))}
                                  </select>
                                  <select
                                    value={editImageVariantId}
                                    onChange={(e) => setEditImageVariantId(e.target.value)}
                                    className="w-full px-2 py-1 text-[11px] border border-gray-300 rounded bg-white"
                                  >
                                    <option value="">All Variants / Main Product</option>
                                    {selectedProduct.variants.map((v) => (
                                      <option key={v.id} value={v.id}>
                                        {v.sku} ({v.size} / {v.color})
                                      </option>
                                    ))}
                                  </select>
                                  <input
                                    type="text"
                                    placeholder="Alt text"
                                    value={editImageAltText}
                                    onChange={(e) => setEditImageAltText(e.target.value)}
                                    className="w-full px-2 py-1 text-[11px] border border-gray-300 rounded bg-white"
                                  />
                                  <div className="flex justify-end gap-1">
                                    <button
                                      type="button"
                                      onClick={() => setEditingImageId(null)}
                                      className="px-2 py-0.5 text-[11px] text-gray-600 hover:bg-gray-100 rounded"
                                    >
                                      Cancel
                                    </button>
                                    <button
                                      type="button"
                                      disabled={isSubmitting}
                                      onClick={() => handleSaveImageMetadata(img.id)}
                                      className="px-2 py-0.5 text-[11px] font-medium bg-brand-600 text-white rounded hover:bg-brand-700"
                                    >
                                      Save
                                    </button>
                                  </div>
                                </div>
                              )}

                              {isReplacing && canManageSelectedImages && (
                                <div className="bg-white border border-blue-200 rounded p-2 space-y-1.5">
                                  <input
                                    ref={replaceInputRef}
                                    type="file"
                                    accept="image/jpeg,image/png,image/webp"
                                    onChange={handleSelectReplaceFile}
                                    className="w-full text-[11px] text-gray-700"
                                  />
                                  {replacePreviewUrl && replaceFile && (
                                    <div className="space-y-1">
                                      <img
                                        src={replacePreviewUrl}
                                        alt="Replacement preview"
                                        className="w-full h-20 object-cover rounded border border-gray-200"
                                      />
                                      <p className="truncate text-[10px] text-gray-500">
                                        {replaceFile.name} ({Math.round(replaceFile.size / 1024)} KB)
                                      </p>
                                    </div>
                                  )}
                                  <div className="flex justify-end gap-1">
                                    <button
                                      type="button"
                                      onClick={cancelReplaceImage}
                                      className="px-2 py-0.5 text-[11px] text-gray-600 hover:bg-gray-100 rounded"
                                    >
                                      Cancel
                                    </button>
                                    <button
                                      type="button"
                                      disabled={isSubmitting || !replaceFile}
                                      onClick={() => handleConfirmReplaceImage(img.id)}
                                      className="px-2 py-0.5 text-[11px] font-medium bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50"
                                    >
                                      Replace File
                                    </button>
                                  </div>
                                </div>
                              )}

                              {canManageSelectedImages && (
                                <div className="flex items-center justify-between pt-1.5 border-t border-gray-200">
                                  <div className="flex items-center space-x-1">
                                    <button
                                      type="button"
                                      disabled={idx === 0 || isSubmitting}
                                      onClick={() => handleMoveImage(selectedProduct.images, idx, -1)}
                                      className="p-1 rounded hover:bg-gray-200 disabled:opacity-30"
                                      title="Move Earlier"
                                    >
                                      <ArrowLeft className="w-3 h-3" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={idx === selectedProduct.images.length - 1 || isSubmitting}
                                      onClick={() => handleMoveImage(selectedProduct.images, idx, 1)}
                                      className="p-1 rounded hover:bg-gray-200 disabled:opacity-30"
                                      title="Move Later"
                                    >
                                      <ArrowRight className="w-3 h-3" />
                                    </button>
                                  </div>
                                  <div className="flex items-center space-x-1">
                                    {!img.is_primary && (
                                      <button
                                        type="button"
                                        disabled={isSubmitting}
                                        onClick={() => handleSetPrimaryImage(img.id)}
                                        className="p-1 text-amber-600 hover:bg-amber-50 rounded"
                                        title="Set Primary"
                                      >
                                        <Star className="w-3.5 h-3.5" />
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      disabled={isSubmitting}
                                      onClick={() => openEditImageMetadata(img)}
                                      className="p-1 text-gray-600 hover:bg-gray-200 rounded"
                                      title="Edit Photo Metadata"
                                    >
                                      <Edit3 className="w-3.5 h-3.5" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={isSubmitting}
                                      onClick={() => openReplaceImage(img.id)}
                                      className="p-1 text-blue-600 hover:bg-blue-50 rounded"
                                      title="Replace Photo File"
                                    >
                                      <Upload className="w-3.5 h-3.5" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={isSubmitting}
                                      onClick={() => handleDeleteImage(img.id)}
                                      className="p-1 text-red-600 hover:bg-red-50 rounded"
                                      title="Delete Image"
                                    >
                                      <Trash2 className="w-3.5 h-3.5" />
                                    </button>
                                  </div>
                                </div>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="text-xs text-gray-500">No images uploaded for this product.</p>
                  )}

                  {canManageSelectedImages && selectedProduct.images.length < MAX_IMAGES_PER_PRODUCT && (
                    <form
                      onSubmit={handleUploadQueue}
                      className="bg-gray-50 border border-gray-200 rounded-lg p-3.5 space-y-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <label className="block text-xs font-semibold text-gray-700">
                            Add Product Photos (Front, Back, Side, Detail)
                          </label>
                          <p className="text-[11px] text-gray-500">
                            Select one or multiple JPEG, PNG, or WEBP files (max 5 MB each, up to 10 total).
                          </p>
                        </div>
                        <input
                          ref={uploadInputRef}
                          type="file"
                          multiple
                          accept="image/jpeg,image/png,image/webp"
                          onChange={handleSelectUploadFiles}
                          disabled={uploadQueue.length + selectedProduct.images.length >= MAX_IMAGES_PER_PRODUCT}
                          className="text-xs text-gray-700 file:mr-3 file:py-1 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-brand-50 file:text-brand-700 hover:file:bg-brand-100"
                        />
                      </div>

                      {uploadQueue.length > 0 && (
                        <div className="space-y-3">
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            {uploadQueue.map((item, qIdx) => (
                              <div
                                key={item.localId}
                                className="bg-white border border-gray-200 rounded-lg p-2.5 flex gap-2.5"
                              >
                                <div className="relative w-20 h-20 rounded bg-gray-100 border border-gray-200 overflow-hidden shrink-0">
                                  <img
                                    src={item.previewUrl}
                                    alt={item.altText || item.file.name}
                                    className="w-full h-full object-cover"
                                  />
                                  <button
                                    type="button"
                                    onClick={() => handleRemoveQueuedItem(item.localId)}
                                    title="Remove from queue"
                                    className="absolute top-1 right-1 p-0.5 rounded-full bg-gray-900/75 text-white hover:bg-red-600"
                                  >
                                    <X className="w-3 h-3" />
                                  </button>
                                </div>
                                <div className="flex-1 min-w-0 space-y-1.5 text-[11px]">
                                  <div className="flex items-center justify-between gap-1">
                                    <span className="truncate font-medium text-gray-800">{item.file.name}</span>
                                    <span className="text-gray-400 shrink-0">
                                      {Math.round(item.file.size / 1024)} KB
                                    </span>
                                  </div>
                                  <div className="grid grid-cols-2 gap-1.5">
                                    <select
                                      value={item.photoType}
                                      onChange={(e) =>
                                        handleUpdateQueuedItem(item.localId, {
                                          photoType: e.target.value as ProductPhotoType,
                                        })
                                      }
                                      className="px-1.5 py-1 border border-gray-300 rounded bg-white text-[11px]"
                                    >
                                      {PHOTO_TYPE_OPTIONS.map((opt) => (
                                        <option key={opt.value} value={opt.value}>
                                          {opt.label}
                                        </option>
                                      ))}
                                    </select>
                                    <select
                                      value={item.variantId}
                                      onChange={(e) =>
                                        handleUpdateQueuedItem(item.localId, {
                                          variantId: e.target.value,
                                        })
                                      }
                                      className="px-1.5 py-1 border border-gray-300 rounded bg-white text-[11px]"
                                    >
                                      <option value="">All Variants</option>
                                      {selectedProduct.variants.map((v) => (
                                        <option key={v.id} value={v.id}>
                                          {v.sku} ({v.size}/{v.color})
                                        </option>
                                      ))}
                                    </select>
                                  </div>
                                  <input
                                    type="text"
                                    placeholder="Alt text (optional)"
                                    value={item.altText}
                                    onChange={(e) =>
                                      handleUpdateQueuedItem(item.localId, { altText: e.target.value })
                                    }
                                    className="w-full px-1.5 py-1 border border-gray-300 rounded bg-white text-[11px]"
                                  />
                                  <div className="flex items-center justify-between pt-0.5">
                                    <label className="inline-flex items-center gap-1 text-gray-700 cursor-pointer">
                                      <input
                                        type="checkbox"
                                        checked={item.isPrimary}
                                        onChange={(e) =>
                                          handleUpdateQueuedItem(item.localId, {
                                            isPrimary: e.target.checked,
                                          })
                                        }
                                      />
                                      <span>Primary cover</span>
                                    </label>
                                    <div className="flex items-center gap-1">
                                      <button
                                        type="button"
                                        disabled={qIdx === 0}
                                        onClick={() => handleMoveQueuedItem(qIdx, -1)}
                                        className="p-0.5 rounded hover:bg-gray-100 disabled:opacity-30"
                                        title="Move Earlier in Queue"
                                      >
                                        <ArrowLeft className="w-3 h-3" />
                                      </button>
                                      <button
                                        type="button"
                                        disabled={qIdx === uploadQueue.length - 1}
                                        onClick={() => handleMoveQueuedItem(qIdx, 1)}
                                        className="p-0.5 rounded hover:bg-gray-100 disabled:opacity-30"
                                        title="Move Later in Queue"
                                      >
                                        <ArrowRight className="w-3 h-3" />
                                      </button>
                                    </div>
                                  </div>
                                </div>
                              </div>
                            ))}
                          </div>

                          <div className="flex items-center justify-end gap-2">
                            <button
                              type="button"
                              disabled={isSubmitting}
                              onClick={clearPendingImageState}
                              className="px-3 py-1 text-xs text-gray-600 border border-gray-300 rounded-lg hover:bg-white"
                            >
                              Clear Queue
                            </button>
                            <button
                              type="submit"
                              disabled={isSubmitting || uploadQueue.length === 0}
                              className="px-3 py-1.5 text-xs font-medium bg-brand-600 text-white rounded-lg hover:bg-brand-700 disabled:opacity-50"
                            >
                              {isSubmitting
                                ? 'Uploading...'
                                : `Upload ${uploadQueue.length} Photo${uploadQueue.length === 1 ? '' : 's'}`}
                            </button>
                          </div>
                        </div>
                      )}
                    </form>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      <CodePreviewModal
        target={codePreviewTarget}
        onClose={() => setCodePreviewTarget(null)}
      />
    </div>
  );
};
