# Implementation Plan — XCOM 2 Campaign Planner

Status: Draft v3 (revised during Phase 3 implementation — see "Plan revision" notes below). Phased delivery; each phase ends with a working, tested increment. No phase begins coding ahead of the docs it depends on.

## Plan revision note (Phase 2)

The original v1 plan numbered phases as: 0 spec, 1 schema/migrations skeleton, 2 catalog importer + read-only browse, 3 campaigns + isolation, 4 user content authoring, 5 planning, 6 soldiers/events/strategy, 7 hardening.

The Phase 2 implementation brief explicitly scoped "Phase 2" to cover: full schema + migrations, the application factory/config/service-repository skeleton, complete campaign CRUD with isolation tests, the UI shell (nav + dark theme + reusable primitives), and the *foundational* content-source schema/seed (not the importer or catalog UI). This combines v1's Phase 1 and Phase 3 (plus the non-importer slice of Phase 2) into one delivered increment, because campaign management and the UI shell are more valuable to land together early than schema-alone. Phases are renumbered below to match what was actually requested and delivered, so the plan stays an accurate map of real progress rather than a historical artifact. No scope is lost — the catalog importer and campaign-scoped catalog browsing simply move to Phase 3.

## Plan revision note (Phase 3)

The Phase 3 implementation brief scoped "Phase 3" to the full **catalog and content-source architecture**: content-source CRUD, campaign-source association/filtering, object-type-driven catalog object CRUD (including manual mod/custom objects — originally planned as a separate "Phase 4"), image upload/validation, the generic relationship system with a UI editor, a catalog browse/search/filter screen, and a first import/export interchange format with validation and conflict detection — explicitly **excluding** the curated `content/packs/` importer (`ARCHITECTURE.md` §5) and the campaign progression/planning/recommendation engine. This combines v1/v2's Phase 3 (catalog importer + browsing) and Phase 4 (user content authoring) into one delivered increment, minus the curated-pack-importer half of the old Phase 3 (which needs real curated data to be worth building and is deferred). Phases are renumbered again below; no scope is lost — the curated importer becomes its own future phase, and planning/soldiers/events/strategy keep their phase numbers shifted accordingly.

## 1. Phase 1 — Specification (complete)

Deliverables: `PRODUCT_SPEC.md`, `DOMAIN_MODEL.md`, `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `UI_UX_SPEC.md`, `DATA_SOURCING.md`, `adr/*`, this plan. No application code, migrations or seed packs were created in Phase 1.

## 2. Phase 2 — Foundation: schema, campaigns, UI shell (complete)

Goal: a running Flask app, full documented schema applied via migrations, complete campaign CRUD with proven isolation, the persistent-nav dark UI shell, and the minimum content-source foundation — with Catalog/Planning as polished placeholders.

- `app/` package: application factory (`create_app`), environment-separated config (`Development`/`Testing`/`Production`), `extensions.py` (SQLAlchemy, Migrate, CSRF), `app/models/*` (every table in `DATABASE_SCHEMA.md` as a SQLAlchemy model — see `ADR-0014`), `app/repositories/*` (campaign_id-mandatory query helpers, `ADR-0010`), `app/services/*` (campaign lifecycle, content-source seeding).
- Alembic migration history under `migrations/` producing the exact schema in `DATABASE_SCHEMA.md` §1-5 (catalog, assets, campaign, strategy, minus `schema_migrations` which Alembic replaces — `ADR-0014`).
- `flask seed-dev` CLI command seeding the four foundational `content_sources` (`xcom2-base`, `wotc`, `lwotc`, `user-local`) and the builtin `catalog_object_types`/`catalog_relationship_types` rows (`DATABASE_SCHEMA.md` §9) — no XCOM game objects.
- Campaign CRUD: list, create (modal, with game-profile picker seeding `campaign_content_sources`), detail/dashboard, edit, delete (confirmation), fully isolated per `ADR-0010`.
- UI shell: persistent left nav (Dashboard, Campaigns, Catalog\*, Planning\*, with structural room for Research/Engineering/Avenger/Soldiers/Loadouts/Inventory/Strategy — \*placeholder screens), campaign switcher making the active campaign visually obvious, dark XCOM-inspired theme (`UI_UX_SPEC.md` §1) implemented as hand-written CSS custom properties, reusable primitives (card, badge, object tile, modal, form controls, table/list, empty state, alert/toast, section header).
- HTMX + Alpine.js, vendored locally, for modal workflows and the campaign switcher (`ADR-0015`).
- Tests: app-factory smoke test, migration/schema test, campaign CRUD (service + route), validation, campaign isolation (the canonical two-campaign test from `ADR-0010`), route smoke tests for every nav destination.

**Definition of done**: `flask db upgrade` on an empty SQLite file produces the full documented schema; `flask seed-dev` populates foundational reference data only; campaign CRUD works end-to-end through the UI and is covered by automated tests; two independent campaigns demonstrably do not affect each other or the catalog; Catalog/Planning render polished "coming in Phase 3" states reachable from the nav; full test suite passes.

## 3. Phase 3 — Catalog and content-source architecture (complete)

Goal: a fully data-driven catalog system — content sources, object types, catalog objects, images, relationships — manageable end-to-end through the UI, with a campaign able to filter the catalog by its enabled sources, and a safe import/export path for catalog data. No campaign progression/state tracking, no curated XCOM/LWotC data, no planning engine.

- `app/repositories/{content_sources,object_types,catalog_objects,catalog_relationships,assets,campaign_sources}.py` and `app/services/{content_sources,catalog_objects,catalog_relationships,campaign_sources,effective_catalog,asset_service,catalog_import}.py` implementing FR-SRC-1/3/4/5/6/7/8, FR-CAT-1..8, FR-AST-1/2/3/5/6, FR-CMP-2/3.
- `app/domain/{attributes,effective_catalog}.py`: pure, DB-free attribute validation (`ADR-0012`) and source-precedence/override-merge resolution (`ADR-0013`) — `app/domain/requirements.py`/`plans.py` remain future work (planning phase).
- `app/assets/storage.py`: Pillow-based image validation/re-encoding/content-addressed storage (`ADR-0016`), wired to upload routes with size/format/content-sniffing validation (`FR-AST-2`, `ARCHITECTURE.md` §9).
- `app/importer/{document,validator}.py` + `app/services/catalog_import.py`: a lean, versioned JSON interchange format (`ADR-0017`) for catalog export/import, always dry-run-validated with a conflict report before commit, never silently overwriting existing records.
- Routes: `routes/content_sources.py` (admin CRUD), `routes/catalog.py` (browse/search/filter/paginate, object CRUD incl. manual mod/custom objects, image upload, relationship add/remove, object picker JSON endpoint, export/import), `routes/campaigns.py` gained source-association endpoints (add/remove/enable/disable).
- Templates: image-forward catalog grid + compact list view with a type/source filter rail (`UI_UX_SPEC.md` §3.2 realized), object detail page (image, attributes, provenance, inbound/outbound relationships, overlay action), relationship add modal with an Alpine-driven image+name object picker, campaign source-management page, import/export UI with a validation-report-before-commit flow.
- Campaign-scoped catalog filtering: `catalog.index` restricts results to the active campaign's *enabled* sources via `app/services/effective_catalog.py:effective_source_ids`, satisfying the acceptance criterion "switch campaigns and see catalog content filtered by applicable content sources" without yet needing the full override-merge view (no two sources currently define the same object, since no curated data exists — the override/patch *mechanism* is proven via `create_overlay`, exercised in tests, ready for when curated data introduces real overrides).
- Tests: content-source CRUD, campaign-source association + `conflicts` enforcement, catalog-object CRUD, custom/arbitrary object types, mod/custom objects end-to-end, duplicate-identity rules `(source_id, template_key)`/`(source_id, slug)`, relationship CRUD + self/duplicate/cycle validation, campaign catalog filtering, image upload validation (valid/invalid/oversized/polyglot), import dry-run validation + conflict detection, export/import round trip (idempotent, no duplication), campaign isolation re-proven against real catalog objects.

**Definition of done**: all 10 acceptance-criteria steps in the Phase 3 brief work end-to-end (verified both by the automated suite and a manual walkthrough during implementation); full test suite passes; SDD updated with `ADR-0016`/`ADR-0017` and the `ADR-0004` cycle-policy addendum.

## 4. Phase 4 — Curated content-pack importer

Goal: import the `content/packs/<slug>/` curated pack format (`ARCHITECTURE.md` §5) — the format reserved but not yet built — once real base/WotC/LWotC data is ready to be authored (`DATA_SOURCING.md`). Produces `app/importer/{schema,loader}.py` and `app/services/content_import.py` (distinct from Phase 3's `catalog_import.py`, `ADR-0017`), `requires`/`extends`/`conflicts` pack-dependency resolution, and the `default_asset_id` per-type fallback glyphs (`FR-AST-5` upgrade). Also closes the two Phase 3 gaps noted in `PRODUCT_SPEC.md`: FR-AST-4 ("fetch from URL") and drag-and-drop source-precedence reordering.

**Status: done.** Delivered: `app/importer/pack_schema.py` (pack loader, `PackDocument` dataclasses, checksum), `app/importer/pack_validator.py` (dry-run diagnostics), `app/services/content_import.py` (transactional importer: object/relationship/compound-prerequisite-group/stat-profile/asset-manifest upsert, retire-vs-orphan on removal, checksum idempotency, `effective_catalog_version` bump on every import so already-created campaigns see re-imported changes), `app/repositories/prerequisite_groups.py` + `soldier_stat_profiles.py`, `flask content {list,validate,import,import-all,diff,reset-catalog}` (`app/cli.py`), ADR-0018 (compound AND/OR prerequisite groups) and ADR-0019 (content-source revision pinning), the DB migration adding `catalog_prerequisite_groups`/`_members`, `catalog_soldier_stat_profiles`, and provenance/asset-manifest columns, and `docs/DATA_INGESTION.md` (the full ingestion/validation/refresh reference). Three real curated packs ship under `content/packs/`: `xcom2-base` (91 objects), `wotc` (6 objects), `lwotc` (12 objects, including a genuine `PlasmaRifle_LWOTC` override of the base Plasma Rifle and a compound OR-group prerequisite), authored from UFOpaedia/SDK research and the real pinned LWotC GitHub repository (`v1.1.0`). Catalog UI filters extended with tier, class-compatibility and attribute-value (research category) filter rails (`app/repositories/catalog_objects.py:search`, `app/templates/catalog/index.html`). FR-AST-4 ("fetch from URL") implemented end-to-end with an SSRF guard (`app/services/asset_service.py:fetch_image_for_object`); drag-and-drop source-precedence reordering implemented in `app/templates/campaigns/sources.html` (Alpine.js, posts to the pre-existing `reorder_sources` route). Per-type fallback glyphs implemented for every seeded object type. A real production bug was found and fixed while building the Phase 4 acceptance test: the effective-catalog cache was a bare module-level dict rather than scoped to the Flask app instance, and `content_import.py` never bumped `effective_catalog_version` after a pack re-import — both fixed, both covered by regression tests.

**Definition of done**: Success criterion #1 from `PRODUCT_SPEC.md` §7 (two campaigns, different sources, independent state) passes against *real* imported catalog objects with at least one genuine cross-source override exercised by the effective-catalog resolver. **Met** — see `tests/test_phase4_acceptance.py` (imports the real `content/packs/` data, creates a WotC-standard and an LWotC campaign, asserts the WotC campaign resolves the base `PlasmaRifle` while the LWotC campaign resolves `PlasmaRifle_LWOTC` with its merged patch fields, and asserts fully independent `campaign_object_state` between two campaigns).

## 5. Phase 5 — Avenger Facility Planner

Goal: the campaign-specific **Avenger Facility Planner** (`FR-PLN-7`, promoted from a future `F` item to `M`; `FR-AVG-1…10`): each campaign records its real starting room layout (3 columns × 4 rows, stable coordinates `R1C1`…`R4C3`), plans facilities and tracks construction, with room state, facility assignment and build state kept as three independent fields (`ADR-0020`). Everything displayed is read from the effective catalog — facilities, room states, costs, duplicate rules, prerequisites — never hard-coded. No "what to build next" recommendations (deliberately deferred; the model is shaped so Phase 7 can answer them).

**Status: done.** Delivered: `campaign_avenger_cells` (migration `447c666ac239`), `app/domain/avenger_grid.py` + `app/domain/requirements.py` (pure), `app/repositories/avenger_cells.py`, `app/services/avenger.py`, `app/routes/avenger.py`, `templates/avenger/*`, `static/css/avenger.css`, `static/js/avenger.js`, live "Avenger" nav entry, pack data additions (`blocks_construction`/`is_default_empty` room-state attributes; `wotc` patch override removing the vanilla Advanced Warfare Center), `ADR-0020`. Because the planner needs to read research progress to show blockers, it reads/writes `campaign_object_state` for the "Mark prerequisite complete" action; the full state-tracking screens remain Phase 6.

**Definition of done**: a user can open a campaign, see the 3×4 EMPTY grid, configure their real starting layout, plan/construct/build catalog facilities in cells, see blocked prerequisites without losing the plan, switch campaigns to a completely separate grid, and reload with all data retained — covered by `tests/test_avenger_*.py`.

## 6. Phase 6 — Research & Dependency Planner

Goal: campaign-specific research tracking and dependency planning, generated entirely from catalog relationships and prerequisite expressions (`ADR-0021`; `FR-RSH-1…8`): per-campaign research state with completion timestamp/order, an ordered, persisted, reorderable research queue with warn-don't-block validation and an explicit "suggest a valid order", a research browser (filters/search), REQUIRES/UNLOCKS views, and **Show Unlock Path** for any catalog object with an interactive dependency graph, correct AND/OR/nested semantics, alternatives shown but never ranked, campaign status decoration, path analysis and defensive cycle handling. This phase delivers the research slice of "campaign state tracking"; quantity/inventory state and the generic event log remain later work. It also leaves an explicit, empty `RecommendationProvider` seam (facts vs strategy, `ADR-0009`).

**Status: done.** Delivered: migration `41940602ac87` (`campaign_research_queue`; `completed_at`/`completion_sequence` on `campaign_object_state`); pure `app/domain/dependency_graph.py` and an extended `app/domain/requirements.py`; `app/services/dependency_index.py` (shared by the Avenger planner, which now uses the same prerequisite definition), `campaign_progress.py`, `research.py`; `app/routes/research.py`; `templates/research/*`, `static/css/research.css`, `static/js/research_queue.js` (drag-and-drop + `Alt+Arrow` + no-JS buttons) and `research_graph.js` (Cytoscape.js + dagre, vendored MIT); live **Research** nav entry; "Show Unlock Path" links from catalog and Avenger screens; pack data addition (Proving Ground projects require the Proving Ground facility); `ADR-0021`.

**Definition of done**: the user can track completed research, build/reorder/validate a queue, see direct requirements and unlocks, open the complete unlock path for a weapon/armour/facility/item/research/Proving Ground project/technology as a graph with alternatives and per-node campaign status, switch campaigns and see independent progression, and keep everything across restarts — covered by `tests/test_dependency_graph.py`, `test_research_*.py`.

## 7. Phase 7 — Soldiers, unit stats, weapon builds & armour builds

Goal: campaign-specific soldier roster (ruleset-aware class list and default stat profiles, editable actual stats with retained defaults), reusable typed-slot Weapon/Armour builds over catalog objects (including mod/custom objects, compatibility validation with a recorded manual override), build assignment to soldiers, and "Show Unlock Path" integration for equipment not yet unlocked (reusing Phase 6's `get_unlock_path`).

**Status: done.** Delivered: migration `827415332929` (`campaign_soldier_stats`, `campaign_builds`, `campaign_build_slots`, `campaign_soldier_builds`; `campaign_soldiers.surname`/`callsign`/`rank_object_id`); pure `app/domain/builds.py` (compatibility rules, computed summary); `app/services/soldiers.py` and `builds.py` (shared `BuildContext`/`DependencyIndex`, so Research/Avenger/Soldiers agree on one notion of campaign status); `app/routes/soldiers.py` (`soldiers_bp` + `builds_bp`); `templates/soldiers/*`, `builds/*`, `static/css/soldiers.css`; live **Soldiers** and **Build Library** nav entries; new catalog type `soldier_rank` and build-related attributes (`build_slots`, `compatible_weapon_categories`, `exclusive_group`, `allows_duplicates_in_build`) added to packs, with vanilla/LWotC ranks and Advanced/Superior weapon-upgrade tiers authored from verified sources (`docs/DATA_SOURCING.md`) — most real compatibility facts were not verifiable, so shipped upgrades are deliberately flagged "unverified" rather than guessed; the mechanism itself is proven by synthetic test packs that do supply the data. `ADR-0022`.

**Definition of done**: the 14-point acceptance list of the Phase 7 brief — covered by `tests/test_builds_domain.py`, `test_soldiers_service.py`, `test_builds_service.py`, `test_soldiers_routes.py`.

## 8. Phase 8 — Campaign Planning Engine

**Status: implemented for the campaign-planning brief.** Campaign-scoped plan and objective CRUD, explicit intent, on-demand readiness, shared build/soldier references, requirement graphs and optional ordering use `ADR-0024`. Events and strategy recommendations are outside this brief; engineering and inventory remain later phases.

Goal: plans/plan items with blocked/ready derivation reusing the Phase 6 evaluator and graph, without inventing strategic recommendations or assuming untracked inventory.

**Definition of done**: Success criterion #3 passes and all FR-* marked **M** are implemented and tested.

## 9. Phase 9 — Engineering

**Phase 9A/9B:** Backend work orders, outcomes, prerequisites, Avenger coordination, Engineering dashboard and Planning/Avenger/build links are implemented. **Phase 9C:** integration audit, migration/integrity checks and automated/browser verification completed; Phase 10 contracts are documented in `ENGINEERING_SPEC.md`. No inventory ledger is included. The earlier platform-hardening goal remains separately scheduled.

Goal: ruleset-aware Engineering work planning and completion, followed by an Engineering interface.

**Definition of done**: all 5 success criteria in `PRODUCT_SPEC.md` §7 pass as automated tests; NFR checklist signed off.

## Phase 10A — Inventory backend

Phase 10A/10B provide the campaign ledger, explicit starting balances, actual soldier allocations, Engineering event reconciliation, inventory-aware requirements and Inventory UI (`ADR-0026`, `INVENTORY_SPEC.md`). Phase 10C integration verification is complete. Reservations are not implemented. Phase 11 factual input interfaces are documented in `STRATEGY_INTEGRATION_CONTRACT.md`.

## Phase 11A — Strategy backend

Deterministic campaign-scoped recommendations, profile weights, feedback, validated source-scoped advice rules, the Strategy dashboard and a read-only limited research what-if service are implemented (`STRATEGY_SPEC.md`, `ADR-0027`). Phase 11C verification includes an isolated synthetic performance workload and headless browser checks for comparison, feedback, profile persistence, missing sources, unknown stock and campaign switching; measurements are documented in `STRATEGY_SPEC.md`. Unsupported mission/region mechanics are not included.

## 12. Phase 12A — Stabilisation audit and UAT preparation

**Status: complete.** Automated and database baselines were recorded; `UAT_TEST_PLAN.md`, `DEFECT_LOG.md` and `RELEASE_READINESS.md` establish manual acceptance execution and release-gate conventions. Phase 12B prioritises UAT execution and P0/P1 triage. No new product feature was introduced.

## 10. Phase ordering rationale

Foundation (schema+campaigns+shell) before the catalog architecture keeps the highest-risk structural guarantee — campaign isolation — proven early and in front of a real UI, before any game-content complexity (content sources, relationships, precedence) is layered on top. The catalog/content-source architecture (Phase 3) comes before the curated importer (Phase 4) because the manual-authoring path (content sources, object CRUD, relationships, images, import/export) is what proves the schema and UI are genuinely data-driven — if a user can build an equivalent of curated content by hand through the UI alone, a future importer is just another producer of the same rows, not a new code path. The Avenger Facility Planner (Phase 5) comes right after the curated data exists, because it is the first screen that exercises real catalog facilities, ruleset overrides, prerequisites and per-campaign isolation end to end and needs only a thin slice of state tracking. Research & dependency planning (Phase 6) before soldiers/builds (Phase 7) and general planning (Phase 8) because plans need object state to derive blocked/ready against. Each phase's "Definition of done" stays independently testable so a new session can verify prior phases are genuinely complete before continuing.

## 11. Out of scope for all phases above (tracked as future `F`-priority items)

Save-file parsing, local game-install extraction (`FR-SRC-9`), online Workshop browsing, light theme, mobile navigation — see `PRODUCT_SPEC.md` §9 and the `F`-priority rows in §4.
