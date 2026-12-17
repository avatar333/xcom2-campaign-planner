# Release Readiness

## Baseline snapshot

| Check | Result | Evidence |
|---|---|---|
| Python tests | Pass — 757 tests | Phase 12A baseline run, 2026-12-16 |
| JavaScript tests | Pass — 3 tests | `node --test tests/js/*.test.js` |
| Ruff | 2 pre-existing findings | `F811` in `app/routes/soldiers.py`; `C408` in `app/services/content_import.py`; no newly introduced finding |
| Database revision | `f11a582ca001` | `flask db current` |
| SQLite integrity | Pass | `PRAGMA integrity_check` → `ok` |
| SQLite foreign keys | Pass | `PRAGMA foreign_key_check` → no rows |
| Browser automation | Pass for prior feature verification | Headless Chrome verified Strategy dashboard/details/settings/what-if/Add to Plan and Inventory workflows in earlier phase checks |

## Database and recovery readiness

- Active development database: `instance/app.sqlite3` (resolved to the workspace instance path).
- Current migration revision: `f11a582ca001`.
- Historical backups are present and must not be deleted:
  - `instance/app.sqlite3.before-build-templates-20261130-093956.bak`
  - `instance/app.sqlite3.before-phase8-20261201-123642.bak`
  - `instance/app.sqlite3.before-9a-20261203-064840.bak`
  - `instance/app.sqlite3.before-10a-20261204-092339.bak`
  - `instance/app.sqlite3.before-11a-20261211-084213.bak`
- Restore readiness: copy a verified backup to an isolated path, run `flask db upgrade`, then run integrity and foreign-key checks before replacing any active database.

## Release blockers

| Status | Blocker | Owner / next action |
|---|---|---|
| Open | Comprehensive human UAT has not yet been executed | Execute `docs/UAT_TEST_PLAN.md`; record actual outcomes and file defects |
| Open | P0/P1 release decision awaits UAT | Triage results using `docs/DEFECT_LOG.md` |

## Audit scope

Phase 12A reviewed campaign management; catalog/content sources; Research; Avenger; soldiers; shared build templates; Planning; Engineering; Inventory; and Strategy using route registration, automated regressions, source/placeholder scans, database integrity and previous headless-browser coverage. The live route map contains no module-level `SOON` navigation. The only stale phase wording is in dead, unrendered `catalog/placeholder.html` and `planning/placeholder.html`, classified P3.

## Known non-blocking limitations

See `docs/DEFECT_LOG.md` for the complete classification. Main items are incomplete catalog data, no inventory reservations, unsupported LWOTC haven/infiltration state, and large-campaign Strategy batching opportunities.

## Documentation status

- Product, domain, architecture, schema, UI/UX, Engineering, Inventory and Strategy documents exist.
- ADRs 0023–0027 document shared templates, Planning, Engineering, Inventory and Strategy decisions.
- UAT preparation: ready.

## Browser compatibility

The application is locally tested in headless Chrome. UAT should additionally verify the supported desktop browser/version used by the release audience.

## Phase 12B priorities

1. Execute the high-risk UAT rows: campaign isolation, CSRF, migration/recovery and source-disable workflows.
2. Execute the full UAT matrix across WOTC, LWOTC and modded campaigns.
3. Triage any P0/P1 blocker before v1.0 approval; assign P2/P3 items or document their deferral.
4. Re-run the full automated baseline after every stabilization fix.
