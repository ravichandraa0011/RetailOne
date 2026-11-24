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
   - Handles customer cart checkout, split payouts, vendor orders, fulfillment, and reviews.

3. **RetailOne Mall Ecosystem:**
   - Digital twin and operational directory for physical shopping malls and commercial retail centers.
   - Models physical units, floors, and store leases.
   - **Strict Access Restriction:** Mall owners/operators never receive permissions to alter a shop's catalog, retail pricing, or stock.

4. **RetailOne Platform:**
   - Central administration, SaaS subscription tiers, tenant health, audit trails, and global system compliance.

---

## 2. Technology Stack

- **Backend:** Python 3.11, Django, Django REST Framework
- **Database:** PostgreSQL 17
- **Asynchronous Tasks & Caching:** Celery, Redis
- **Frontend:** React, TypeScript, Vite, Tailwind CSS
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
│   └── requirements/ # Dependency manifests
├── frontend/         # React + TypeScript + Tailwind frontend
├── docker/           # Supplementary Docker and Nginx configurations
├── docs/             # Architecture decision records and development standards
└── docker-compose.yml # Orchestration for local development
```

---

## 4. Development Workflow

### Prerequisites
- Docker Engine & Docker Compose
- Python 3.11+
- Node.js 20+

### Database
RetailOne uses PostgreSQL 17 running in Docker:
```bash
docker compose up -d db
```
The database credentials and configurations are loaded securely from `.env`.
