# Django Migration Coordination Policy

## 1. App-Owned Migrations
- Each domain application maintains its own `migrations/` folder within its app directory (`backend/apps/<app_name>/migrations/`).
- App migrations are strictly committed and tracked in version control.

## 2. Cross-App Dependency Sequencing
- When Model B in App B references Model A in App A (e.g., `orders.Order` referencing `shops.Shop`):
  1. App A's initial migration creating Model A must be generated and committed first.
  2. App B's migration must explicitly list App A's migration in its `dependencies = [...]` array.
- Autonomous agents are **not** permitted to generate or alter migrations for apps outside their assigned ownership.

## 3. Safe Schema Evolution
- Reversible migrations are mandatory.
- In production, column additions on large tables must be nullable or supply safe database defaults to prevent table locking.
