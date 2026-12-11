# ADR-0027: Derive campaign advice from factual services

## Status

Proposed; Phase 11A is in progress.

## Decision

Strategy evaluation is read-only and on demand. It consumes the existing effective catalog, dependency/Planning graph, Engineering, Inventory, Avenger and Soldier services. Advice, derived readiness, verified facts and campaign preferences remain distinct. No external provider is required and no game state is modified.

Campaign profiles and bounded weights influence a deterministic relative score; they do not change prerequisites. Equivalent action keys aggregate goals. Feedback is campaign-scoped and suppressed only for an unchanged material fingerprint. The what-if service evaluates modeled direct requirements against hypothetical research completion without committing it. No speculative community rules or unsupported LWOTC mission facts are supplied.

Revision `f11a582ca001` adds preferences and feedback; derived recommendations are not persisted. Downgrade requires backup restoration.
