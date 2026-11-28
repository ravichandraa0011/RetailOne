# RetailOne

RetailOne is a cloud-based retail SaaS platform, multi-vendor clothing marketplace, and mall ecosystem engineered with a **Modular Monolith** architecture.

---

## 1. The Four Ecosystem Pillars

RetailOne enforces a strict business and data boundary across four core operational pillars:

1. **RetailOne Business SaaS (Standalone Shop OS):**
   - Autonomous POS, inventory management, purchasing, supplier directory, and multi-branch operations for independent apparel retailers and boutiques.
   - **Marketplace Autonomy:** Shops can use the Business SaaS purely as an internal system. Joining the Marketplace is strictly optional.

2. **RetailOne Marketplace:**
   - Multi-vendor clothing marketplace for consumers.
   - Handles multi-shop cart checkout, split sandbox payment allocations/refunds/settlements, vendor fulfillment, and returns.

3. **RetailOne Mall Ecosystem:**
   - Digital twin and operational directory for physical shopping malls and commercial retail centers.
   - Models physical units, floors, and store leases.
   - **Strict Access Restriction:** Mall owners/operators never receive permissions to alter a shop's catalog, retail pricing, or stock.

4. **RetailOne Platform:**
   - Central administration, SaaS subscription tiers, tenant health, audit trails, and global system compliance.

---

## 2. Technology Stack

- **Backend:** Python 3.11, Django 5.2, Django REST Framework
- **Database:** PostgreSQL 17 via Psycopg 3
- **Asynchronous Tasks & Caching:** Celery, Redis
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS
- **Containerization:** Docker & Docker Compose
- **Version Control:** Git & GitHub

---

## 3. Directory Layout

```plaintext
Retailone/
├── .github/          # CI/CD workflows and CODEOWNERS
├── backend/          # Django modular monolith backend
│   ├── apps/         # 16 domain applications
│   ├── config/       # Core Django and Celery settings
│   │   ├── settings/ # Base, local, and production settings
│   │   ├── asgi.py
│   │   ├── wsgi.py
│   │   ├── urls.py
│   │   ├── views.py  # Health check endpoint (/api/health/)
│   │   └── celery.py
│   ├── requirements/ # Dependency manifests
│   └── manage.py
├── frontend/         # React + TypeScript + Tailwind frontend
├── docker/           # Supplementary Docker and Nginx configurations
├── docs/             # Architecture decision records and development standards
└── docker-compose.yml # Orchestration for local development
```

---

## 4. Environment Variables

Configuration is driven through `.env` in the repository root. A template is provided in `.env.example`:

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `POSTGRES_DB` | PostgreSQL database name | `retailone_db` |
| `POSTGRES_USER` | PostgreSQL user | `retailone_user` |
| `POSTGRES_PASSWORD` | PostgreSQL password | (Preserved from local container) |
| `POSTGRES_HOST` | Database host | `localhost` (dev) / `db` (Docker) |
| `POSTGRES_PORT` | Database port | `5432` |
| `DJANGO_SECRET_KEY` | Cryptographic signing key | (Secure random string) |
| `DJANGO_DEBUG` | Debug toggle (`True`/`False`) | `True` (dev) / `False` (prod) |
| `DJANGO_SETTINGS_MODULE` | Active Django settings module | `config.settings.local` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hosts | `localhost,127.0.0.1,backend` |
| `REDIS_URL` | Redis cache URL | `redis://localhost:6379/0` |
| `CELERY_BROKER_URL` | Celery broker URL | `redis://localhost:6379/1` |
| `CORS_ALLOWED_ORIGINS` | Allowed frontend origins | `http://localhost:5173` |
| `ALLOW_SANDBOX_PAYMENT_SIMULATION` | Enables `SANDBOX_MOCK`-only payment simulation (`False` by default when `DEBUG=False`; enable only for controlled sandbox testing) | `False` |
| `RETAILONE_SANDBOX_KEY_SECRET` | Optional sandbox signing key for `SANDBOX_MOCK` callback verification | `replace_with_sandbox_key_secret` |
| `RETAILONE_SANDBOX_WEBHOOK_SECRET` | Optional sandbox secret for `SANDBOX_MOCK` webhook verification | `replace_with_sandbox_webhook_secret` |

---

## 5. Development Workflow

### Foundation Services
Start backing services (PostgreSQL 17, Redis, Frontend):
```bash
docker compose up -d
```

### Django Backend (Phase 2)
Run Django locally using the existing virtual environment:
```bash
cd backend
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py runserver
```

Or run via Docker Compose with the `phase2` profile:
```bash
docker compose --profile phase2 up -d
```

### Health Check Endpoint
Verify API and database connectivity:
```bash
curl http://localhost:8000/api/health/
```
Response:
```json
{
  "status": "healthy",
  "components": {
    "application": "healthy",
    "database": "connected"
  }
}
```

---

## 6. Authentication, Multi-Tenancy, Verification & Operations

### Key Auth & Multi-Tenancy Endpoints
- `POST /api/v1/auth/register/` — User registration with UUID primary key.
- `POST /api/v1/auth/login/` — Returns short-lived in-memory JWT access token plus rotated `HttpOnly` refresh cookie (`Path=/api/v1/auth/`) and CSRF double-submit token.
- `POST /api/v1/auth/refresh/` — Cookie-only refresh token rotation and session re-hydration on browser reload.
- `GET, PATCH /api/v1/auth/me/` — Current user profile and memberships; safe profile updates.
- `POST /api/v1/auth/password/change/` — Secure authenticated password change (invalidates & clears refresh cookie).
- `POST /api/v1/auth/logout/` — Refresh token blacklisting and cookie clearing.
- `GET, POST /api/v1/organizations/` — Tenant listing and creation (creator becomes atomic `OWNER`).
- `GET, PATCH, DELETE /api/v1/organizations/<id>/` — Tenant management with role enforcement and header/URL consistency checks.
- `GET, POST /api/v1/organizations/<id>/members/` — Member roster and onboarding.
- `PATCH, DELETE /api/v1/organizations/<id>/members/<member_id>/` — Role updates and removals with transactional PostgreSQL last-owner protection.

### Running Automated Tests
```bash
# Backend checks & tests
.\backend\.venv\Scripts\python.exe backend\manage.py check --settings=config.settings.local
.\backend\.venv\Scripts\python.exe backend\manage.py makemigrations --check --dry-run --settings=config.settings.local
.\backend\.venv\Scripts\python.exe backend\manage.py test tests --settings=config.settings.local --noinput -v 2

# Frontend checks & tests
cd frontend && npm run lint && npx tsc --noEmit && npm test && npm run build
```

### Production Deployment, Backups & Compliance Boundaries
- Production Docker/Nginx/PostgreSQL/Redis/Celery runbook: [docs/operations/deployment-and-backup.md](docs/operations/deployment-and-backup.md).
- Live payment gateway routing (`RAZORPAY_ROUTE`), statutory GST/TCS invoicing, automated SaaS billing, and SMTP email invitations remain intentionally disabled pending compliance sign-off per [docs/architecture/05-payments-gst-and-compliance-boundaries.md](docs/architecture/05-payments-gst-and-compliance-boundaries.md).

