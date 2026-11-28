export type ProductStatus = 'DRAFT' | 'ACTIVE' | 'ARCHIVED';

export type GenderAudience =
  | 'MEN'
  | 'WOMEN'
  | 'UNISEX'
  | 'KIDS'
  | 'BOYS'
  | 'GIRLS'
  | 'UNSPECIFIED';

export type BarcodeType = 'INTERNAL_CODE128' | 'NONE';

export type ProductPhotoType = 'FRONT' | 'BACK' | 'SIDE' | 'DETAIL' | 'OTHER';

export type SerialStatus =
  | 'IN_STOCK'
  | 'RESERVED'
  | 'SOLD'
  | 'IN_TRANSIT'
  | 'RETURNED'
  | 'DAMAGED';

export interface ItemSerialEvent {
  id: string;
  shop: string;
  serial_item: string;
  from_status: string;
  to_status: string;
  from_branch: string | null;
  from_branch_code: string | null;
  branch: string | null;
  branch_code: string | null;
  reference_type: string;
  reference_id: string | null;
  reference_code: string;
  reason: string;
  notes: string;
  actor: string | null;
  actor_email: string | null;
  created_at: string;
}

export interface ItemSerialNumber {
  id: string;
  shop: string;
  product: string;
  product_code: string;
  product_name: string;
  variant: string | null;
  variant_sku: string | null;
  branch: string | null;
  branch_code: string | null;
  branch_name: string | null;
  serial_number: string;
  status: SerialStatus;
  reference_type: string;
  reference_id: string | null;
  reference_code: string;
  notes: string;
  created_by: string | null;
  updated_by: string | null;
  status_changed_at: string;
  created_at: string;
  updated_at: string;
  events?: ItemSerialEvent[];
}

export interface ProductCategory {
  id: string;
  shop: string;
  parent: string | null;
  name: string;
  slug: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProductVariant {
  id: string;
  shop: string;
  product: string;
  sku: string;
  internal_barcode: string;
  barcode_type: BarcodeType;
  size: string;
  color: string;
  price_override: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProductImage {
  id: string;
  product: string;
  variant: string | null;
  image_url: string | null;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  width: number;
  height: number;
  alt_text: string;
  photo_type: ProductPhotoType;
  display_order: number;
  is_primary: boolean;
  created_at: string;
  updated_at: string;
}

export interface Product {
  id: string;
  shop: string;
  category: string | null;
  category_name: string | null;
  product_code: string;
  name: string;
  slug: string;
  brand: string;
  description: string;
  gender_audience: GenderAudience;
  fabric: string;
  fit: string;
  season: string;
  care_instructions: string;
  base_price: string | null;
  status: ProductStatus;
  track_serial_numbers: boolean;
  variants: ProductVariant[];
  images: ProductImage[];
  created_at: string;
  updated_at: string;
}

export interface CatalogQRResolution {
  entity_type: 'PRODUCT' | 'VARIANT' | 'SERIAL';
  is_public_verification: boolean;
  qr_url: string;
  shop: {
    id: string;
    code: string;
    name: string;
    currency: string;
    status: string;
  };
  product: {
    id: string;
    product_code: string;
    name: string;
    slug: string;
    brand: string;
    status: ProductStatus;
    category_name: string | null;
    gender_audience: GenderAudience;
    track_serial_numbers?: boolean;
    base_price: string | null;
  };
  variant: {
    id: string;
    sku: string;
    internal_barcode: string;
    barcode_type: BarcodeType;
    size: string;
    color: string;
    price_override: string | null;
    effective_price: string | null;
    is_active: boolean;
  } | null;
  serial?: {
    id: string;
    serial_number: string;
    status: SerialStatus;
    branch_id: string | null;
    branch_code: string | null;
    branch_name: string | null;
    variant_id: string | null;
    product_id: string;
  } | null;
}
