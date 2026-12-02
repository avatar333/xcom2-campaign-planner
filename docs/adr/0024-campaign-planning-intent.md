# ADR-0024: Separate campaign planning intent from readiness

## Status

Accepted.

## Context

Campaign objectives can refer to catalog objects, shared templates, soldiers, or manual tasks. A user's intent is not evidence of completed research, a built facility, available resources, or owned equipment.

## Decision

Persist campaign-owned plans and objective intent separately from readiness. Resolve catalog prerequisites using the existing effective catalog and requirement graph on every evaluation. Missing source references remain visible. Resource, inventory and engineering information not tracked by the application remains unknown rather than satisfied. Build targets reference global templates without copying or changing campaign selections. Foreign-key restrictions protect referenced templates and soldiers.

The user controls ordering and may explicitly apply a suggested order. OR branches remain alternatives. Planning is factual and does not use the future strategy recommendation interface.

## Migration

Revision `c82a1008f237` extends the existing plan tables and retains legacy self-dependencies and declared completed state. Reversing the revision requires restoring a backup because manual, build and soldier targets cannot be represented in the earlier schema.
