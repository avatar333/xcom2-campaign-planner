# User Acceptance Test Plan

## Execution record

| Field | Value |
|---|---|
| Release candidate | v1.0 stabilisation candidate |
| Prepared | 2026-12-16 |
| Automated baseline | 757 pytest tests; 3 Node JavaScript tests |
| Database migration | `f11a582ca001` |
| Test environments | Local SQLite; Vanilla/WOTC, LWOTC and a campaign with an attached workshop-mod source |

## Result values

Record **Pass**, **Fail** or **Not Tested** in the Actual result column. A failure must reference `docs/DEFECT_LOG.md` and include an observed severity.

| ID | Module / preconditions | Steps | Expected result | Actual result | Status | Notes / severity |
|---|---|---|---|---|---|---|
| UAT-CMP-01 | Two campaigns, different rulesets | Create, edit, select, archive and delete a non-critical campaign | Current context changes only for the selected campaign; deletion does not alter the other campaign | | Not Tested | |
| UAT-CMP-02 | Active campaign | Switch campaigns after visiting every campaign-scoped module | Dashboard, research, Avenger, soldiers, builds, planning, Engineering, Inventory and Strategy show only selected-campaign data | | Not Tested | P1 if data leaks |
| UAT-SRC-01 | WOTC campaign | Add, reorder, disable and re-enable a content source | Effective catalog changes by source precedence; historical campaign records remain | | Not Tested | |
| UAT-SRC-02 | Modded campaign with a recorded item/work/build | Disable the mod source, inspect Inventory, Engineering, Planning, Builds and Strategy, then re-enable | Records remain visible with Missing Content; no source is enabled automatically; usability returns after enable | | Not Tested | |
| UAT-CAT-01 | Catalog with uploaded/custom content | Browse, filter and open catalog object and source details | Object name, image, type and source are consistent; missing assets fall back safely | | Not Tested | |
| UAT-RSH-01 | WOTC campaign with research graph | Queue, start, complete and reopen research; inspect path graph | State transitions are campaign-scoped; AND/OR prerequisites and graph statuses agree | | Not Tested | |
| UAT-RSH-02 | Target with a missing mod prerequisite | Disable prerequisite source and inspect path | Missing source is explicit; no false actionable path appears | | Not Tested | |
| UAT-AVG-01 | Configured 3×4 Avenger | Set room state, plan, construct and mark a facility built | Grid remains authoritative; prerequisite and room blockers are explained | | Not Tested | |
| UAT-AVG-02 | Built facility with compatible upgrade | Create Engineering upgrade, complete it, revisit facility detail | Same grid cell/facility is linked; completed upgrade appears without a second grid | | Not Tested | |
| UAT-SOL-01 | Soldier and actual inventory equipment | Create/edit a soldier; assign planned build; allocate actual equipment; return it | Planned build remains distinct from actual allocation; available stock changes only for actual allocation | | Not Tested | |
| UAT-BLD-01 | Global template, Campaign A and B | Create template in A, add it to B, edit it, duplicate it | Original is shared and changes in both campaigns; duplicate is independent; no silent copies | | Not Tested | |
| UAT-BLD-02 | Template with owned/missing components | Inspect global and current campaign build detail | Inventory availability, shortfall, missing-source and untracked states are clear; viewing does not reserve stock | | Not Tested | |
| UAT-PLN-01 | Active campaign with multiple plans | Create/edit/delete plans; add catalog, build, soldier and manual objectives; reorder | Plan and objective CRUD is CSRF-protected, ordered and campaign-scoped | | Not Tested | |
| UAT-PLN-02 | Objectives with prerequisites and inventory requirement | Change research, facility, source and inventory values, then reload Planning | Readiness/blockers recalculate; Unknown is never displayed as zero or satisfied | | Not Tested | |
| UAT-ENG-01 | Manufacturable object | Create work, set quantity/priority, start, complete, record actual output | Work order persists; actual outcome is explicit; no assumed inventory or random output is created | | Not Tested | |
| UAT-ENG-02 | Proving Ground project with actual expenditure | Record expenditure and completion, inspect Inventory/Reconciliation | Confirmed event posts once or requests review; estimated/unknown costs are not deducted | | Not Tested | |
| UAT-INV-01 | Untracked item | Set starting quantity zero, acquire, consume, correct and inspect history | Unknown becomes known zero only after initialization; immutable ledger history/reversals are visible | | Not Tested | |
| UAT-INV-02 | Historical Engineering event | Inspect Reconciliation; apply, retry, skip/clarify another event | Event identity persists; repeat apply does not double-post; skip/clarify is auditable | | Not Tested | |
| UAT-STR-01 | Active plans plus research/Engineering/inventory facts | Open Strategy, inspect recommendation and detail drawer | Recommendations show factual evidence, source, readiness, goal links, unknowns and alternatives | | Not Tested | |
| UAT-STR-02 | At least two recommendations | Compare two candidates, change profile/custom weights, dismiss/defer/restore, reload | Relative order can change only from preference factors; facts remain unchanged; feedback is campaign-scoped | | Not Tested | |
| UAT-STR-03 | Research candidate | Run What If, inspect changes, close, revisit campaign state | Simulation is labelled read-only and does not change research, Planning, Engineering, Inventory or Avenger data | | Not Tested | |
| UAT-STR-04 | LWOTC campaign | Inspect Strategy with no haven/infiltration data | Only tracked facts are used; no fabricated haven, infiltration or region advice appears | | Not Tested | |
| UAT-SEC-01 | Browser session with CSRF enabled | Repeat representative POST actions without token | Request is rejected; no state changes | | Not Tested | P1 if a mutation succeeds |
| UAT-REL-01 | Existing migrated database and backup | Start from backup copy, upgrade, inspect records and integrity | Migrations preserve records; integrity/FK checks pass; backup remains untouched | | Not Tested | P0 if loss/corruption |

## Cross-cutting UAT checklist

- Test both a standard WOTC campaign and an LWOTC campaign.
- Include a source-disabled mod record in Inventory, Planning, Engineering and Strategy checks.
- Switch campaigns after every state-changing scenario.
- Reload after every completed workflow.
- Record browser, application and database versions for any failure.
- File P0/P1 items in `docs/DEFECT_LOG.md` before release approval.
