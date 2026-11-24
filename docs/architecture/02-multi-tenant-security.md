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
