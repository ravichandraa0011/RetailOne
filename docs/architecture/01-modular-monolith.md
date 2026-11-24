# ADR 01: Modular Monolith Architecture

## Status
Accepted

## Context
RetailOne is an integrated retail SaaS, multi-vendor clothing marketplace, and mall ecosystem. Rather than adopting an early distributed microservices architecture, which would introduce premature operational overhead, network latency, distributed transaction complexities, and data synchronization hazards, the system is designed as a **Modular Monolith**.

## Decision
1. **Single Runtime Engine:** Deploy a unified Django backend process backed by PostgreSQL 17.
2. **Strict Domain Boundary Partitioning:** Organize backend business logic into 16 isolated Django applications located within `backend/apps/`.
3. **In-Process Service Interfaces:** Cross-domain operations must occur through defined service layer functions (`<domain>.services.*`) or domain event signals. Direct cross-app database mutations or circular imports are strictly prohibited.
4. **Asynchronous Task Offloading:** Heavy, blocking, or scheduled operations (such as high-res clothing image processing, thumbnail rendering, thermal receipt generation, and SMS/email notifications) are delegated to Celery workers using Redis as the message broker.
5. **Decoupled Frontend:** A unified React + TypeScript frontend partitioned into four distinct feature spaces corresponding to the ecosystem pillars.
