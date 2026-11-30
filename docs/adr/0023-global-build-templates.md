# ADR-0023: Global build templates and campaign selections

## Status

Accepted; amends ADR-0022.

## Decision

Build definitions and typed slots are global. Campaigns select templates through a unique many-to-many association; soldier assignments continue to reference the live template and must be selected in the soldier's campaign. Deleting a campaign removes its associations, not templates. Removing a selection is refused while a soldier uses it; global deletion is refused while any selection or assignment exists.

Edits modify the shared definition for every campaign. Explicit duplication creates a new template and copies its slot definitions but not the original campaign selections; when initiated with an active campaign, only that campaign selects the duplicate.

Source requirements are derived from the referenced base and attached catalog objects. For campaign availability, the dependency index resolves each referenced object through the effective catalog's override and replacement chains; a winning replacement can satisfy an otherwise disabled original source. Missing sources, unavailable objects and broken references remain visible and never prevent selection. Research unlock progression remains distinct from source availability.

## Migration

Revision `b19f063dd220` creates new global tables, copies each legacy build and slot preserving IDs and timestamps, creates one selection for each original campaign, and copies soldier assignments before removing the old tables. Identically named builds remain distinct. Downgrade is intentionally refused because shared and unassociated templates cannot be represented safely in the old schema; restore a backup instead.
