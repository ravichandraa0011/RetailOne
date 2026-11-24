# Multi-Agent Collaboration Standards

## 1. Single Orchestrator Model
- One central Orchestrator manages the sequencing of tasks and validates inter-domain dependencies.
- Sub-agents are assigned strictly to isolated domain domains.

## 2. Explicit File Ownership
- Each domain app inside `backend/apps/<domain>/` is owned by one agent during its implementation phase.
- Agents must not edit files outside their assigned domain.
- Cross-domain modifications (e.g., `config/settings/base.py`, `config/urls.py`, `docker-compose.yml`) are restricted to the Orchestrator.

## 3. Communication via Interfaces
- Domains interact only via explicit service functions (`<domain>.services`) or Django signals.
- Direct database cross-joins or model imports from unrelated domains without using foreign keys are prohibited.

## 4. Verification Gate
- No agent branch or feature is merged without:
  1. Passing automated unit and cross-tenant tests.
  2. Syntactical and linting verification.
  3. Orchestrator code review.
