# Engineering specification

## Scope and authoritative state

Engineering work orders are campaign-scoped references to catalog objects. `engineering_work_orders` stores user intent and progress; `engineering_outcomes` and `engineering_expenditures` contain player-reported facts. Confirmed outcomes and actual expenditures are posted through the Inventory service; Engineering does not maintain an independent balance. The Avenger grid owns facility placement and construction state. Construction work links to the actual grid cell and uses the Avenger service to update it atomically. Upgrade work references both the cell and its facility; replacement invalidates the upgrade's current applicability. Excavation records the selected catalog-defined cleared state.

## Work and readiness

Work may be planned, in progress, completed or cancelled. Completed/cancelled work cannot be reopened. Quantity cannot be negative, exceed the requested quantity, or decrease; completion records the requested amount unless explicitly specified. Readiness is calculated on demand using the effective catalog and shared prerequisite graph. Planned facilities do not satisfy facility requirements; built facilities do. Missing sources and untracked resources are displayed instead of being silently enabled or treated as owned. A room blocking construction is reported as a blocker. User-reported completion can be recorded despite blockers because it describes the actual game, not a simulated transaction.

Catalog attributes `production_scope`, `repeatable`, `production_mode`, `duration`, `cost_basis`, `output_mode`, `cost_known` and `facility_template_keys` are used only when present. No ruleset-specific costs or durations are invented. Costs associated with an OR group remain alternatives; multi-unit totals are calculated only where per-unit semantics are stated. Facility upgrades require catalog-confirmed compatibility. Catalog `produced_by` relationships supply possible outputs; actual outputs are recorded explicitly, with no random result chosen by the application.

Completed Proving Ground projects and currently applicable upgrades contribute campaign facts to `DependencyIndex`, so Phase 8 evaluates them on the next request. Manufacturing completion does not establish present ownership. Shared build templates remain global and are never copied by Engineering.

## Phase 10 integration contracts

Phase 10 must provide campaign-isolated availability and balance queries, cost affordability evaluation with unknown and alternative outcomes, material consumption and optional reservations, and equipment quantity and receipt operations. These interfaces must distinguish known balance from unavailable or untracked data and must define transactional/idempotency semantics for consuming or reserving stock.

`inventory.engineering_events(campaign)` exposes stable outcome/expenditure identities, campaign, work order, object, quantity, event type and timestamp. New confirmed events post through Inventory in the same transaction; historical events remain pending review. Client request keys allow safe retries. `engineering.completion_records(campaign)` remains a summary, not the idempotency contract. Proving Ground output acquisition must use reported actual outcomes, never choose a random possible output. Confirmed Engineering receipts and actual expenditures now post to Inventory; stock reservations are **not** implemented; prior completion records do not imply that items are still owned or that material was automatically consumed.

## Migration and recovery

Alembic revision `d39a091a1200` creates the three Engineering tables after Phase 8 revision `c82a1008f237`; it leaves existing campaign, plan and catalog data untouched. Downgrade intentionally raises an error rather than discard work; restore a verified database backup to recover the earlier schema. The development backup used for the Phase 9A migration is `instance/app.sqlite3.before-9a-20261203-064840.bak`.
