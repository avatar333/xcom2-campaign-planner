# Defect Log

## Severity policy

| Severity | Definition | Release effect |
|---|---|---|
| P0 | Data loss, corruption, critical security failure or unrecoverable migration failure | Blocks v1.0 |
| P1 | Core workflow broken with no reasonable workaround | Blocks v1.0 |
| P2 | Important but non-blocking defect with an available workaround | May defer with owner and UAT coverage |
| P3 | Cosmetic or minor usability defect | May defer |

## Open defects

| ID | Severity | Area | Summary | Evidence / workaround | Phase 12B priority |
|---|---|---|---|---|---|
| None confirmed by Phase 12B automated UAT | — | — | No P0/P1 defect discovered by automated module, integration, migration or browser UAT checks | Complete human UAT before release approval | — |

## Deferred limitations (not defects)

| Area | Classification | Detail |
|---|---|---|
| Catalog data | Missing data | Some verified costs, durations, ownership models and facility-upgrade compatibility values are absent; UI/services show Unknown rather than inventing mechanics. |
| Inventory | Deferred feature | Stock reservations are not implemented. |
| LWOTC | Deferred feature | Infiltration, haven management, regional strength/vigilance and liberation state are not tracked. |
| Strategy | Performance improvement | Large synthetic campaign measurements show ~4.8 s untraced evaluation/dashboard with roughly 1.7k queries. No writes occur; batching/profiling is a future performance task. |
| Strategy | Deferred feature | Curated advice rule architecture is validated, but no community rule is shipped without verified provenance and scope. |
| UI | Cosmetic | Legacy dead placeholder templates remain unrendered (`catalog/placeholder.html`, `planning/placeholder.html`). |

## Closure rule

Do not mark a defect resolved without a regression test or UAT result demonstrating the affected workflow.
