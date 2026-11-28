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

## Production Security Controls Implemented (Phases 3–16D + Hardening)

1. **HttpOnly Cookie Refresh & CSRF Protection:**
   - Access JWTs live in memory; refresh tokens are issued exclusively inside an `HttpOnly` cookie scoped to `Path=/api/v1/auth/` with `ROTATE_REFRESH_TOKENS=True`, `BLACKLIST_AFTER_ROTATION=True`, CSRF double-submit validation (`X-CSRFToken`), inactive-user cookie clearing on refresh, and cookie invalidation/clearing on password change.
   - URL organization context (`pk` / `organization_id`) is cross-checked against `X-Organization-ID` headers (`403 Forbidden` on mismatch).
2. **PostgreSQL Row-Locking & Concurrency Verification:**
   - Multi-step concurrency races (last active org/shop owner demotion & removal, branch deactivation vs primary promotion, concurrent SKU/barcode/serial sequences, mall lease exclusivity, POS/marketplace oversell prevention, and payment/refund idempotency) execute inside `transaction.atomic()` with `select_for_update()` and are continuously verified via `TransactionTestCase` PostgreSQL concurrency suites.
3. **Production Deployment Posture:**
   - TLS/HSTS, `SECURE_PROXY_SSL_HEADER`, fail-fast secret/host/database checks, WhiteNoise static handling, and Nginx reverse proxy headers are defined in `backend/config/settings/production.py`, `docker/nginx/default.conf`, and `docs/operations/deployment-and-backup.md`.

