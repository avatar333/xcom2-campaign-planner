# ADR-0026: Campaign inventory ledger and Engineering reconciliation

## Status

Accepted.

## Decision

Campaign inventory is an append-only ledger of fixed-precision integer millionths. A missing initialization means unknown, not zero. A confirmed initial balance establishes known stock; later transactions update its derived total. Units must match and fractional units require a catalog declaration. Soldier allocations represent actual equipped quantities, reduce available stock and do not change owned totals. Unknown ownership semantics are not treated as individual equipment; squad-wide unlocks are not stock. Reservations are not implemented.

SQLite writes acquire `BEGIN IMMEDIATE` before validating balances. Operations require a fresh write transaction and roll back on error. Engineering outcome and expenditure row IDs supply stable event keys; uniqueness constraints prevent duplicate postings and reversals. Client request keys provide retry-safe creation. Pre-inventory Engineering events migrate to pending review and are never automatically posted. Actual expenditure requires known sufficient stock; receipts may be recorded against an unknown baseline without fabricating an initial balance. Such receipts may be reversed before initialization, bounded by recorded receipt deltas. Squad-wide entitlement outcomes remain in clarification rather than creating individual stock. Corrections append reversals.

Planning and Engineering use the existing requirement tree with inventory-aware three-valued evaluation: missing content, unknown and shortage remain distinct, and AND/OR alternatives are preserved. Catalog availability, research completion, manufacturing completion and present ownership are distinct facts.

## Migration

Revision `e10a9c026b11` follows `d39a091a1200`. It does not overwrite old Engineering data or post historical events. Downgrading is intentionally rejected because ledger history cannot be represented safely in the prior schema; restore a backup instead.
