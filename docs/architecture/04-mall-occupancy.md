# ADR 04: Mall Occupancy & Branch Architecture

## Status
Accepted

## Principles
1. **Decoupled Identity:**
   - A `Shop` is an independent merchant identity owned by an `Organization`.
   - A `Shop` can operate multiple physical `Branches` across different locations.
2. **Mall Occupancy Modeling:**
   - Physical shopping malls are managed under the `malls` domain app.
   - Mall physical units, zones, and floors are modeled separately.
   - The relationship between a shop branch and a mall is established via a distinct `MallOccupancy` / `MallLease` contract entity. A single shop branch can occupy one or multiple units within a mall.
3. **Mall Owner Access Barriers:**
   - Mall administrators have access to mall-level directories, visitor footfall telemetry, and aggregated lease compliance metrics.
   - **Strict Restriction:** Mall administrators possess **zero** permissions to inspect or modify participating shops' private product catalogs, cost prices, profit margins, retail prices, POS transactions, or stock levels.
