# UI / UX Specification — XCOM 2 Campaign Planner

Status: Draft v1. Dark-mode only (`NFR-9`). Desktop-first, reasonably responsive. XCOM-inspired but not a copy of the game's UI. All business logic server-side; JS is progressive enhancement only (`ARCHITECTURE.md` §2, `ADR-0011`).

## 1. Visual language

- **Palette** (CSS custom properties in `static/css/theme.css`, all overridable for a future second theme per `NFR-9`): near-black charcoal backgrounds (`--bg-0: #0b0e11`, `--bg-1: #12161b`, `--bg-2: #1a2027`), desaturated steel-blue panels (`--panel: #1e2630`), amber/gold accent for primary actions and "ready" states (`--accent: #d99a2b`), cold cyan for informational/selected states (`--info: #3fb6c9`), muted red for blocked/danger (`--danger: #c04b4b`), olive/green for completed/owned (`--success: #6c9a3f`). Typography: a condensed, slightly military/industrial sans (e.g. system UI fallback stack with a bundled open-licensed display face for headings only — no copyrighted game font).
- **Iconography**: flat, geometric line icons per object-type category (own SVGs, not extracted from the game — `ADR-0008`). Every object type has one fallback glyph; every object's card/detail shows an image when one exists, else the type glyph — never a blank box (`FR-CAT-4`, `DOMAIN_MODEL.md` §8).
- **Texture**: subtle angular/hex-panel background accents on empty states and headers, chamfered (not fully rounded) card corners, thin 1px high-contrast borders — evokes XCOM's Avenger-bridge UI without tracing it.
- **Motion**: minimal — short (150ms) fade/slide for drawers and modals, no decorative animation that blocks interaction.

## 2. Layout shell

```
┌─────────────┬──────────────────────────────────────────────┐
│             │  Top bar: Campaign switcher ▾   [Search]   ⚙ │
│  Left Nav   ├──────────────────────────────────────────────┤
│ (persistent)│                                                │
│             │                Main content area               │
│  Dashboard  │           (route-specific, scrollable)         │
│  Catalog    │                                                │
│  Plans      │                                                │
│  Soldiers   │                                                │
│  Events     │                                                │
│  Content    │                                                │
│  Packs      │                                                │
│  ─────────  │                                                │
│  Settings   │                                                │
└─────────────┴──────────────────────────────────────────────┘
```

- **Left nav** (persistent, collapsible to icon-only rail on narrower viewports, requirement: "persistent left-hand navigation"): Dashboard, Catalog, Plans, Soldiers, Events, Content Packs, Settings. Active campaign context is implicit in every nav link once a campaign is selected; "Content Packs" and global catalog browsing (no campaign filter) remain reachable without one.
- **Top bar**: campaign switcher dropdown (shows current campaign name + difficulty/profile badge; "+ New Campaign" entry; list of other campaigns with quick-switch); global search (objects by name, campaign-scoped by default, toggle to search the whole catalog); settings gear (asset library, strategy profiles, backups).
- **Breakpoints**: desktop-first design target ≥1280px; nav collapses to icon rail <1024px; card grids reflow from 4/3/2 columns down to 1 column <640px; no dedicated mobile navigation pattern in v1 (non-goal, `PRODUCT_SPEC.md` §9).

## 3. Screens

### 3.1 Dashboard (`/campaigns/<id>`)
- Header: campaign name, profile/difficulty/iron-man badges.
- **Content Sources** section: a table of the campaign's *actual persisted* source associations -- source **name** (linking to the source), kind, precedence, and enabled/disabled -- in explicit precedence order, with a "n enabled of m attached" summary and a **Manage sources** link; an empty campaign shows "No content sources configured". The list is read through `app.services.campaign_sources.list_campaign_sources`, the same helper the Campaigns -> Sources screen uses, and is never derived from the campaign's game profile (the profile only seeds the associations at creation; users may add, remove, disable or reorder them afterwards).
- **Progression** section (`data-testid="progression"`): four cards, each linking to the campaign's own screen -- **Research** (completed / in progress / planned / available of total), **Avenger** (facilities built / constructing / planned), **Soldiers** (roster count) and **Builds** (build-library count). Counts come from `app.services.campaign_overview.progression_summary`, a read-only aggregate over the existing research, Avenger, soldier and build services; viewing the dashboard never writes.
- Content-source kinds are displayed through one shared label map (`app.models.catalog.CONTENT_SOURCE_KIND_LABELS`, template filter `source_kind`): `Base game`, `DLC`, `Total conversion`, `Workshop mod`, `Custom`. Templates must not title-case the raw `kind` value; stored values stay `base`, `dlc`, etc.
- "Immediate priorities" panel: top N `ready` plan items by priority (`FR-PLN-4`), with strategy-profile badges where a recommendation boosted them.
- "Blocked" panel: plan items currently blocked, each with a one-line "missing: X, Y" summary, click → opens the requirement-tree drawer (§3.5).
- Recent events timeline (last 10 `campaign_events`), "View all" → Events screen.

### 3.2 Catalog browser (`/catalog`, global and campaign-filtered — Phase 3 implemented without the campaign-id path segment; see note below)
- Left filter rail (within content area, distinct from the persistent app nav): object type checklist, source checklist (only campaign-enabled sources shown by default, toggle "show all sources"), tag multi-select, text search box, availability filter (locked/available/in-progress/completed/owned).
- Card grid, one card per object: image/icon (always present) + name (requirement: "Object selections should display both image/icon and name whenever an image exists" — applied to every card/list/select everywhere in the app, not just here), type badge, tier badge if set, availability badge (colour-coded per §1 palette), source chip.
- Card click → **drawer** (right-side slide-in, not full navigation) with: full description, attributes table (rendered generically from `catalog_attribute_definitions.display_hint`), images gallery, "Requires" and "Unlocks" relationship lists (clickable, chain to further drawers), campaign-state quick-edit (status dropdown, quantity stepper, notes), provenance footer (source, template key, builtin vs. user-authored badge).
- "+ Add custom object" button → modal form (type picker, name, description, attribute form driven by the chosen type's definitions, image upload, initial relationships) creating a row in the campaign's (or a chosen) user source (`FR-CAT-7`).

**Phase 3 implementation note**: the catalog lives at a single, non-campaign-scoped route `/catalog` (not `/campaigns/<id>/catalog`) — the active campaign (if any, from the session-based context established in Phase 2) implicitly filters the source list, rather than the campaign id being part of the URL. This was a deliberate simplification: it lets the global catalog-admin view ("no active campaign") and the campaign-filtered view share one route/template instead of two, and matches how every other Phase 2 screen already reads the active campaign from session context rather than the URL. Object detail is a **full page** (`/catalog/objects/<id>`), not a slide-in drawer — the drawer pattern (URL-reflected via `?drawer=`, deep-linkable, `UI_UX_SPEC.md` §4) is deferred; a full page is simpler to get right first (correct data, correct relationship CRUD, correct image upload) and the route shape (`catalog.detail`) does not preclude later wrapping it in a drawer-on-top-of-the-grid presentation without changing the URL. Availability badges/campaign-state quick-edit are not on catalog cards yet; campaign status is shown on the Research screens (§3.11) and a catalog object's detail page links to **Show Unlock Path** for the active campaign. Quick-edit on catalog cards remains future work.

### 3.3 Object detail drawer (reusable component)
Used from Catalog, Plans, Soldiers wherever an object reference is clickable. Contents as in §3.2's drawer description; includes a collapsible **requirement tree** (`FR-PLN-2`): recursive AND/OR grouped list, satisfied nodes shown muted/checked, unsatisfied nodes highlighted in `--danger`, each node itself expandable to its own requirements.

**Phase 3 implementation note**: the requirement-tree view does not exist yet (it needs the future requirements resolver, `ARCHITECTURE.md` §6); the Phase 3 object detail page shows the raw relationship graph (outbound/inbound lists with remove actions) and an Alpine-driven image+name object picker for adding new relationships, in place of the not-yet-built drawer/tree.

### 3.10 Avenger Facility Planner (`/campaigns/<id>/avenger/`, Phase 5, `ADR-0020`)
Signature "command interface" page, reached from the left nav's **Avenger** entry (enabled when a campaign is active).

- **Console**: dark technical panel with cyan corner brackets and a faint scan-line texture; a CSS Grid of **3 columns × 4 rows** (never an HTML table; `role="grid"`, each tile a link with an accessible name). Tiles are 16:10, remain usable at laptop widths, and the side panel stacks below under 1100px.
- **Tile anatomy**: coordinate (top-left), room-state chip, status badge (top-right), blocked warning glyph, artwork filling the tile (facility image if the catalog object has one, else a tinted per-type glyph whose hue is derived from the catalog object), name + build-state/power overlay at the bottom.
- **Status treatments** (colour *and* text, `NFR-6`): unconfigured = dashed grey + hatch + "EMPTY (unconfigured)"; planned = dashed border + dimmed art; planned-blocked = amber dashed border + ⚠; constructing = amber border + animated build bar; built = solid tinted border + glow; uncleared hazard room = diagonal hazard hatching. Hover lifts the tile with a cyan glow; selection pulses; `prefers-reduced-motion` disables animation.
- **Unconfigured campaign**: banner "Layout not configured yet" with a primary *Configure Starting Avenger* action; all 12 tiles show the EMPTY placeholder.
- **Configure Starting Avenger** (`?mode=configure`): the same grid becomes a draft editor. Selecting a cell shows the room-state card gallery (image/glyph + name + effect, populated from the catalog); choosing one sets the cell and auto-advances to the next so the player can click through all 12. Buttons: **Save Layout** (atomic POST), **Cancel** (confirms if the draft is dirty), **Reset to EMPTY** (draft only). A counter shows "n / 12 cells set".
- **Cell modal** (htmx fragment, `Esc`/backdrop dismissible, also a no-JS full page via `?cell=R2C3`): sections **Cell** (coordinate, room state + change control), **Current** (facility + build state if constructing/built), **Plan** (planned facility, status, blockers with per-blocker "Mark … complete" actions, build-state buttons, Clear facility) and **Available facilities** — a card gallery (art, name, purpose, power, cost, build time, prerequisite state, Unique/Can-duplicate tag; unique facilities already placed are disabled with the reason). Selecting a card enables **Save facility** with a *Save as* Planned/Constructing/Built choice. A *Details* link under each card loads the secondary detail panel (description, cost, power, build time, staffing, upgrades, prerequisites).
- **Summary panel**: counts, power (catalog figures + explicit "not tracked" caveat), unresolved prerequisites list linking to the owning cell.
- **Errors** (duplicate unique facility, invalid facility) re-render the modal with the message; the plan is untouched.

### 3.11 Research & Dependencies (`/campaigns/<id>/research/`, Phase 6, `ADR-0021`)
Reached from the left nav's **Research** entry. Three views over one data model.

- **Browser + queue** (`/research/`): a state strip (Completed / In progress / Planned / Available / Locked counts, each a filter link); a filter bar (search, category, state, source/ruleset, project type); a card grid. Each card: artwork/glyph + name, type, category, source, **state pill**, a **Requires** list (single items; "Any one of … OR …" for alternatives; non-blocking resources marked "not tracked as a blocker"), a **Unlocks** chip row (image + name), and actions (Plan / Mark complete / Undo completion / **Show Unlock Path**). The **Research queue** panel sits beside it: numbered items with a drag handle, ↑/↓ buttons, Start / Complete / Remove. Reordering works three ways — mouse drag, ↑/↓ buttons (no JS needed), and **Alt+↑/↓** on a focused item (announced through an `aria-live` region); the new order is POSTed in full and persisted. Items that cannot start at their position show an amber **"Blocked before position n:"** list (the player's order is never changed for them); a footer offers **Suggest a valid order**, which shows the proposed order and an **Apply this order** button — nothing moves until it is pressed — plus any blockers no queued project can fix.
- **Detail** (`/research/<id>`): large art, status, category/source; **REQUIRES** (projects, facilities, items/corpses/resources with amounts, alternatives) and **UNLOCKS** (research, weapons, armour, items, facilities, Proving Ground projects, technologies; "one of several ways" / "also needs …" annotations), outstanding blockers, completion timestamp and order, and Show Unlock Path.
- **Unlock path** (`/research/path/<id>`; chosen from `/research/path/`, which lists every supported object type, or from the Catalog detail and Avenger facility screens): an interactive **dependency graph** (Cytoscape + dagre; orientation auto-chosen to keep nodes legible; Fit, orientation toggle, Hide completed; selecting a node highlights what it needs/feeds and offers "Open details"; double-click opens the object) beside a **text plan**: summary counts, *Needed on every route* (dependency order, with "can be done now"/"waits on earlier steps" and a Plan button), *Alternative routes* (each OR with all options; routes' route-specific steps collapsed), *Already satisfied*. Nodes show image/glyph, name, type and campaign status; **ANY ONE OF** diamond gates join alternative branches; arrows point requirement → dependent; resource inputs are dotted. Status uses **border style + text marker + colour** (✓ solid green, ◆ solid cyan, ○ dashed blue, ▶ double amber, ✕ dotted red, ★ target glow). A circular dependency in modded data shows a red warning and red dashed edges; everything else still renders.
- No recommendations are shown; the layout leaves no section for them until a strategy provider exists.

### Strategy & Campaign Advisor (`/strategy/`)
Select a campaign to see ranked factual recommendations and explicit blockers, unknowns, sources and user preferences. Recommendation dialogs expose evidence, alternatives, module links, feedback and explicit Add to Plan. Settings alter campaign ranking without changing game facts; comparison shows two to five candidates, and research what-if is labeled simulation-only.

### Inventory (`/campaigns/<id>/inventory/`)
Campaign-scoped Overview, Equipment, Resources, Soldier Equipment, Transaction History and Reconciliation views show known/unknown stock, source availability, actual allocations and auditable ledger actions. Build details show effective-catalog stock without reserving it; soldier planning distinguishes planned assignments from actual allocations. Equipment and resource catalogs are derived from object types and explicit inventory metadata; any previously tracked object remains visible. Item dialogs initialize balances or record acquisitions, consumption and corrections; actual equipment is separate from planned builds. Historical Engineering outcomes require an explicit review decision.

### Engineering (`/campaigns/<id>/engineering/`)
The campaign Engineering area has Overview, Manufacturing, Proving Ground, Facilities & Upgrades and Work Queue tabs. Avenger facility details show the linked upgrade work and its progress. Cards show progress separately from source/readiness warnings and known costs; resource availability is unverified. The facilities tab lists built cells and catalog-confirmed upgrades. The selector filters by object type and previews source, prerequisites, cost completeness and catalog readiness. Dialogs create orders, change progress and priority, record actual results and show the existing requirements graph. Planning, shared build and Avenger screens link to Engineering; completion does not create an inventory balance.

### 3.4 Plans (`/planning/`)
The selected campaign has multiple plans with editable intent, priorities and up/down ordering. The add-objective dialog supports catalog objects, shared templates, soldiers and manual tasks; missing sources remain selectable. Objective cards display derived readiness separately from user progress and offer the existing research graph in a requirements dialog. The optional ordering preview is applied only on confirmation.

The selector includes text search and an image preview. The planning requirements drawer reuses the research graph renderer and includes missing-source nodes, including requirements authored by a missing target's own source.

### 3.5 Requirement tree drawer
Shared component (§3.3) also reachable standalone from Dashboard's "Blocked" panel — same drawer, different entry point.

### 3.6 Soldiers (`/campaigns/<id>/soldiers`)
- Roster grid: soldier portrait (asset or class-default glyph) + name, class badge, rank, status chip.
- Soldier detail drawer: current loadout (slots with item image+name, empty-slot placeholder), planned loadout (toggle "current/planned" view), class-can-equip warnings (non-blocking, amber) if a planned item fails `class_can_equip` (`FR-PLN-6`).
- "+ Add soldier" modal: name, class picker (image+name card list), portrait upload.

### 3.7 Events (`/campaigns/<id>/events`)
Simple reverse-chronological timeline list, filterable by event type; "+ Log event" modal (type, linked object optional, summary, in-game label free text).

### 3.8 Content Packs (`/content`)
- Not campaign-scoped (global). Card list of imported `content_sources`: name, kind badge, version, workshop-id link if present, enabled-campaigns count.
- "Import pack" action (points at a `content/packs/<slug>` directory or an uploaded archive in a later phase) → runs dry-run validation, shows a diagnostics report (new/updated/retired counts, errors) in a modal before confirming the real import (`FR-SRC-7`).
- Per-source detail drawer: dependencies (`requires`/`extends`/`conflicts`), object-type/relationship-type contributions, object count by type.

### 3.9 Campaign creation / settings (`/campaigns/new`, `/campaigns/<id>/settings`)
- New campaign modal/page: name, **game profile** picker (cards: "WotC Vanilla", "LWotC", "Custom" — selecting a profile pre-checks its default sources), difficulty, iron-man toggle, notes.
- Settings page: enabled content sources with drag-reorderable precedence list (`campaign_content_sources.precedence`), strategy profiles toggles (visually distinct section, labelled "Community Strategy (opinions, not game rules)" per `ADR-0009`), duplicate/archive/delete campaign actions (delete requires a typed-name confirmation modal — destructive action safeguard).

### 3.12 Soldiers (`/campaigns/<id>/soldiers/`) and Build Library (`/campaigns/<id>/builds/`, Phase 7, `ADR-0022`)

- **Roster** (`/soldiers/`): a card grid, one per soldier -- portrait (or a generic silhouette glyph), display name (`Name "Callsign" Surname`), class + rank, a row of key-stat pills (Health/Aim/Will/Mobility, shown only once set), and a compact Weapon/Armour equipment row (build thumbnail + availability). Status (wounded/dead/retired) is shown by badge and a left border treatment, never colour alone. "+ New Soldier" opens the creation form.
- **Soldier form** (new/edit): name (required), surname, callsign, status, portrait upload, a **class picker gallery** (image + name cards, populated only from the campaign's effective catalog -- an LWotC campaign sees LWotC's classes automatically; the highlight follows the player's click, driven by the `soldierForm` Alpine component whose only state is a server-validated integer in `data-class-id`), a rank dropdown (same ruleset-awareness), notes. Optional fields that are empty show as empty, never as the text "None"; after a validation error the form shows what the user submitted.
- **Soldier detail**: large portrait header with class/rank/status; a **Stats** panel -- one field per tracked stat, each tagged *default* (unconfirmed catalog value), *confirmed* (user re-affirmed the default) or *edited* (user's own value), with the class default and the delta shown alongside; saving the form confirms every submitted value. An **Equipment** panel shows the Weapon and Armour build currently assigned (image + name + availability chip) with a dropdown to assign/change/clear it; a build that is not yet unlocked shows "PLANNED / NOT YET AVAILABLE" and a **Show Unlock Path** link straight into the Research graph (Phase 6).
- **Build Template Library** (`/build-templates/`) is global, including with no active campaign. It shows templates, base and component art, source badges and campaign usage. Filters cover text, type, source, campaign association and source availability. Missing content is named but does not prevent adding a template for planning. **Current Campaign Builds** (`/campaigns/<id>/builds/`) shows only selections and links back to the global library. Removal does not delete the template; assigned selections cannot be removed until unassigned.
- **Build editor** (4-step wizard, one page, driven by the shared `buildEditor` Alpine component -- `static/js/build_editor.js` -- which Create and Edit both use; its initial state `{step, baseId, attachments:[{slotType,index,objectId}]}` is supplied as JSON in a script block, `ADR-0015` amendment; each step reachable once a base is chosen; Edit opens on Components with the saved selections highlighted and any saved manual override pre-ticked): **1. Choose base** -- image + name cards filtered to the build type's catalog type(s), each showing its own campaign status (locked/available/...) so the player can plan with equipment they do not have yet. Each card is a *submit button* (`name=rebase_to`, `formnovalidate`) that posts the whole draft back: the server recomputes the real slots for the chosen base, keeps everything already typed or picked (name, purpose, notes, components), keeps the components whose slot still exists on the new base, and removes the others with an on-page notice naming them. Manual compatibility overrides are *not* carried across a base change (an override accepted for one base says nothing about another). Nothing is stored until Save Build, in Create and in Edit alike (Edit also honours a `?base_object_id=` deep link). **2. Slots** -- the typed slots this base has, from catalog data, with an explicit note when a slot count was not confirmed by the catalog (offered anyway, never blocking). **3. Components** -- per slot, a gallery of every eligible catalog component with a compatibility badge (&#10003; Compatible / ? Unverified / &#10005; Not compatible); choosing an incompatible one reveals an "Allow anyway (manual compatibility override)" checkbox, which must be ticked to proceed. **4. Name & Purpose** -- name (required, unique per campaign/type), purpose/role, notes, Save.
- **Build detail**: base + component art, availability/validation banner and summary, with current campaign's assigned soldiers. Editing warns that all campaigns see changes; duplication creates an independent global template. Global deletion is refused while selections or soldier assignments remain.

## 4. Interaction patterns

## 4. Interaction patterns

- **Modals**: short, single-purpose forms and destructive confirmations (create campaign, add soldier, delete campaign, import-pack confirmation). Always keyboard-dismissible (`Esc`), focus-trapped (`NFR-6`).
- **Drawers**: anything that benefits from "glance without losing your place" — object detail, requirement tree, soldier detail, quick-edit of campaign state from a card. Slide in from the right, same focus-trap/`Esc` rules, URL-reflected via query param (`?drawer=object:123`) so drawers are deep-linkable/shareable and survive refresh.
- **Object pickers** (used in plan items, soldier loadouts, relationship authoring): consistent searchable card-list component, always image+name, reused everywhere an object reference is chosen — one Jinja macro / one JS module, not reimplemented per screen.
- **Badges**: availability and status always rendered with both colour and a text label (never colour-only) for accessibility (`NFR-6`).
- **Empty states**: every list/grid has a designed empty state (icon + short copy + primary action), not a blank area — matters a lot here since a brand-new campaign starts with zero state everywhere.

## 5. Accessibility (`NFR-6`)

- All interactive elements reachable by keyboard (`Tab`/`Shift+Tab`), visible focus ring using `--info` outline.
- Modals/drawers trap focus and restore it to the triggering element on close.
- Colour contrast meets WCAG AA against the dark backgrounds (verified against the palette in §1 during implementation, documented in a contrast-check note under `static/css/theme.css`).
- Every image `<img>`/icon has `alt` text derived from the object's `name` (or type name for fallback glyphs).
- Status conveyed by icon/text + colour, never colour alone (§4).

## 6. Responsiveness

- Desktop-first (per constraint). Target primary resolution ≥1280×800.
- Card grids use CSS grid with `auto-fill`/`minmax` so column count degrades gracefully; nav collapses to an icon rail below 1024px; drawers become full-width sheets below 768px; no bespoke mobile nav/gestures in v1.

## 7. Component inventory (for implementation planning)

| Component | Used in |
|---|---|
| `ObjectCard` (image/icon + name + type badge + availability badge) | Catalog grid, object pickers, soldier roster, plan items |
| `ObjectDetailDrawer` | Catalog, Plans, Soldiers |
| `RequirementTree` | Object detail drawer, Dashboard blocked panel |
| `CampaignSwitcher` | Top bar |
| `SourcePrecedenceList` (drag-reorderable) | Campaign settings |
| `AttributeForm` (schema-driven from `catalog_attribute_definitions`) | Add/edit custom object modal |
| `StatusBadge` / `AvailabilityBadge` | everywhere object/plan-item status appears |
| `ConfirmDestructiveModal` (typed-name confirm) | Delete campaign/source |
| `Timeline` | Events, Dashboard recent events |

These map 1:1 to Jinja macros under `templates/_components/` plus a thin JS module per interactive one (`static/js/components/`), per `ARCHITECTURE.md` §2.
