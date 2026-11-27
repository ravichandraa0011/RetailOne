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
  variants: ProductVariant[];
  images: ProductImage[];
  created_at: string;
  updated_at: string;
}
