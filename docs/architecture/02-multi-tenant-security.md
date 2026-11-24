# ADR 02: Multi-Tenant Security & Tenant Isolation

## Status
Accepted

## Principles & Guardrails
1. **Never Trust JWT Claims Alone:**
   - JWT tokens authenticate the user identity (`user_id`).
   - Claims indicating `organization_id`, `shop_id`, or `role` must be validated against the active database records on each request.
   - If a user's membership has been revoked, suspended, or altered, requests must be immediately denied regardless of the token expiration timestamp.

2. **Server-Side Authorization & Membership Validation:**
   - Use custom DRF permission classes (`IsActiveMemberOfShop`, `IsOrganizationAdmin`, `HasShopPermission`).
   - Permissions are checked against the specific tenant context resolved for the request.

3. **QuerySet Scoping in All Queries:**
   - Every database query accessing tenant-sensitive resources (products, inventory, sales, customers, purchase orders) must be explicitly filtered by the active `shop_id` or `organization_id`.
   - Never rely on client-supplied ID parameters without verifying that the referenced object belongs to the authenticated user's active tenant.

4. **Automated Cross-Tenant Access Testing:**
   - The test suite must include dedicated cross-tenant test cases verifying that:
     - User A (Shop A) cannot read, modify, or delete resources belonging to Shop B.
     - Maliciously tampering with route parameters (e.g. `GET /api/shops/B/orders/`) returns HTTP 403 or HTTP 404.

---

## Known Architecture Limitations & Production Hardening Requirements (Phase 3)

The following known limitations are documented and must not be considered fully resolved:

1. **Frontend Token Storage & JavaScript Accessibility:**
   - JWT access and refresh tokens are currently stored in in-memory Zustand state and remain accessible to JavaScript.
   - Secure HttpOnly refresh-token cookies with CSRF protection must be evaluated and implemented before production deployment.

2. **Last-Owner Concurrency Verification:**
   - PostgreSQL row locking (`select_for_update()`) is implemented for last-owner protection.
   - A dedicated concurrent-request integration test remains to be verified under load.

