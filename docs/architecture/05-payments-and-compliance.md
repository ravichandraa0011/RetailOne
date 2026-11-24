# ADR 05: Payments Architecture, Compliance & Auditability

## Status
Pending Regulatory & Legal Review

## Context & Objectives
RetailOne operates as an integrated retail SaaS platform, multi-vendor clothing marketplace, and mall ecosystem. Managing customer payments, vendor disbursements, refunds, commissions, and taxation requires a robust, secure, and fully auditable financial architecture.

## Architectural Requirements & Guardrails

1. **No Homemade Escrow or Unregulated Wallet Infrastructure:**
   - RetailOne will not store customer funds in custom wallets or operate proprietary escrow pools.
   - All funds processing, holding, and fund movement must rely on licensed, compliant financial and payment infrastructure.

2. **Regulatory & Partner Review Pending:**
   - Specific payment aggregator/gateway partners have **not** been selected at this stage.
   - Provider selection, merchant-of-record models, transaction routing, marketplace split mechanics, settlement schedules, and refund handling are explicitly **pending formal Indian legal, banking, and regulatory review** (including RBI Master Directions on Payment Aggregators and Payment Gateways).

3. **Immutable Financial Auditability & Double-Entry Ledger:**
   - Every financial transaction—order charge, platform fee, merchant payout, customer refund, chargeback, or dispute—must be recorded in an immutable, double-entry audit ledger.
   - Ledger records must retain full idempotency keys, timestamps, and settlement references to guarantee end-to-end reconciliation.

4. **Tax Compliance & Invoicing Standards:**
   - System architecture must accommodate Indian Goods and Services Tax (GST) invoicing standards.
   - Must support HSN (Harmonized System of Nomenclature) classification for apparel/textile goods, proper calculation of CGST, SGST, and IGST, and records for applicable Tax Collected at Source (TCS) on marketplace transactions.

5. **Security & Data Isolation:**
   - No payment credentials (such as credit card numbers or banking PINs) may ever touch or be persisted on RetailOne application servers or databases (strict PCI-DSS adherence via tokenization/redirects).
   - Shop and vendor financial reports must remain strictly isolated within their respective tenant boundaries.
