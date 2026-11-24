# ADR 03: Product Catalog & Identification Specification

## Status
Accepted

## Product Identity Hierarchy
1. **Internal Immutable Identity:**
   - Every product has a globally unique primary key (`UUIDv4`).
2. **Human-Readable Product Code:**
   - System-assigned or merchant-defined code (e.g., `PRD-2026-0042`) for invoicing, display, and search.
3. **Variant Identifiers (SKUs):**
   - Garments vary by size (XS, S, M, L, XL, etc.), color, and fit.
   - Each variant possesses a unique `sku` field scoped to the shop or organization.
4. **Physical Item Serial Numbers (Optional):**
   - While everyday apparel is tracked by bulk stock quantity, luxury clothing, designer wear, and high-value accessories can enable individual physical-item tracking (`ItemSerialNumber`).
   - Tracks the specific physical garment through lifecycle states: `in_stock`, `reserved`, `sold`, `returned`, `damaged`.

## Barcodes and QR Codes
1. **Internal Barcodes:**
   - Standard **Code-128** internal barcodes are supported for store operations, POS scanners, and inventory tagging.
2. **GS1 EAN/UPC Compliance:**
   - Arbitrary, synthetic EAN-13 or UPC-A barcodes must **not** be generated automatically without verified GS1 prefix allocations, preventing collisions with legitimate commercial goods.
3. **QR Codes:**
   - Dynamic QR codes generated for products linking to public product verification, size guides, or contactless digital receipts.
