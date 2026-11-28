# RetailOne Operations — Production Deployment, Backup & Security Compliance Runbook

## 1. Production Architecture Overview

- **Reverse Proxy / Static Frontend (`nginx`)**: Serves the production React bundle (`/usr/share/nginx/html`), staticfiles (`/var/www/static`), uploaded catalog media (`/var/www/media`), and proxies `/api/` and `/admin/` to Gunicorn (`backend:8000`). Terminate TLS (HTTPS) in front of Nginx via your ingress/ALB or Certbot TLS server block.
- **Django Application (`backend`)**: Gunicorn serving `config.wsgi:application` with `DJANGO_SETTINGS_MODULE=config.settings.production`, WhiteNoise static fallback, `CONN_HEALTH_CHECKS=True`, Redis cache (`REDIS_URL`), and strict multi-tenant organization/shop/branch/mall boundaries.
- **PostgreSQL (`postgres`)**: Primary relational & financial ACID store (`READ COMMITTED` + explicit `select_for_update()` locking).
- **Redis & Celery (`redis`, `celery-worker`)**: Cache backend and Celery broker infrastructure (note: currently provisioned for asynchronous workloads and readiness; transactional domain services execute synchronously inside DB transactions unless explicitly offloaded).

## 2. Required Production Environment Variables

Configure `.env` (never commit secrets to Git):

- `DJANGO_SETTINGS_MODULE=config.settings.production`
- `DJANGO_SECRET_KEY=<high-entropy random key >= 50 chars>`
- `DJANGO_DEBUG=False`
- `DJANGO_ALLOWED_HOSTS=app.yourdomain.com,api.yourdomain.com`
- `CORS_ALLOWED_ORIGINS=https://app.yourdomain.com`
- `CSRF_TRUSTED_ORIGINS=https://app.yourdomain.com`
- `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_SSLMODE` (set `require` for managed cloud PostgreSQL)
- `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`
- `AUTH_REFRESH_COOKIE_SECURE=True`, `AUTH_REFRESH_COOKIE_SAMESITE=Lax`
- `CATALOG_PUBLIC_BASE_URL=https://app.yourdomain.com`

## 3. Production Startup & Verification

```bash
# Validate Compose syntax
docker compose -f docker-compose.prod.yml config --quiet

# Build & start production stack (after populating .env)
docker compose -f docker-compose.prod.yml up -d --build

# Verify Django production security checks inside container
docker compose -f docker-compose.prod.yml exec backend \
  python manage.py check --deploy --settings=config.settings.production

# Verify application & database health (add ?check_cache=1 to verify Redis too)
curl -fsS http://127.0.0.1/api/health/
```

## 4. PostgreSQL Backup & Restore

```bash
# Logical backup (custom compressed dump)
docker compose -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "retailone_$(date +%Y%m%d_%H%M%S).dump"

# Media volume backup
tar -czf "retailone_media_$(date +%Y%m%d_%H%M%S).tar.gz" -C /var/lib/docker/volumes/retailone_media_prod_data/_data .

# Restore into clean DB
docker compose -f docker-compose.prod.yml exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists < backup.dump
```

## 5. Documented Deferred Compliance & Integration Boundaries (ADR 05)

Per `docs/architecture/05-payments-gst-and-compliance-boundaries.md`, the following remain **intentionally disabled / deferred** pending legal, RBI Payment Aggregator, and GST compliance sign-off:

1. **Live Razorpay Route Payouts & Transfers**: `SANDBOX_MOCK` executes local double-entry allocations/refunds/settlements; selecting `RAZORPAY_ROUTE` cleanly returns HTTP `400` validation errors without charging cards, moving escrow, or stranding refund state.
2. **Statutory GST / HSN / CGST / SGST / IGST / TCS Invoicing**: All POS receipts, sales return receipts, and marketplace allocations force `tax_configured=False`, `tax_amount=0.00`, and `tcs_amount=0.00` with explicit non-taxable disclaimers.
3. **Automated SaaS Subscription Billing**: Platform subscription plans enforce shop/branch/mall quotas cleanly without automated recurring card/mandate charging.
4. **SMTP Email Dispatch**: Organization invitations and notification alerts operate through authenticated in-app membership/notification workflows (`SMTP` mailer deferred).
