# ADR-0025: Campaign engineering work and recorded outcomes

## Status

Accepted.

## Decision

Engineering work orders are campaign-scoped and reference global catalog objects rather than copying definitions. Progress is user-recorded and readiness is derived. Completed Proving Ground and facility-upgrade work can satisfy campaign prerequisites through `DependencyIndex`; manufactured items do not imply present ownership.

Facility construction coordinates reference the existing Avenger grid. Its cell state is authoritative; engineering updates the cell through the Avenger service in the same transaction. Excavation records the explicitly selected cleared room state. Upgrade applicability must be confirmed by catalog metadata. Disabling a source preserves work records.

Recorded expenditures and actual outcomes are facts supplied by the player, not a resource wallet. `completion_records` exposes immutable value objects for future inventory integration. Unknown costs and quantities are not interpreted as zero. No random outcome is chosen automatically.

Migration `d39a091a1200` adds work orders, outcomes and expenditures without rewriting campaign or catalog records. Downgrade requires restoring a backup.
