# Campaign strategy service — Phase 11A

## Facts, conclusions and advice

`app.services.strategy` creates an on-demand, read-only campaign snapshot and recommendation candidates. Catalog relationships, campaign state and recorded inventory are facts; readiness and shortages are derived conclusions; profile weights are user preferences, not game mechanics. The service performs no automatic gameplay actions. No community recommendations are bundled and no external service is queried. The curated-rule extension contract requires a stable rule ID, version, applicable ruleset and content sources, observable conditions, suggested action, rationale, source reference/date and evidence classification; unsupported rules must be omitted. Future subjective advice must remain distinguishable from verified facts. LWOTC mission, haven, infiltration and regional data are not currently tracked and are not invented.

## Snapshot and categories

`context(campaign)` gathers active plans, research browse state, Engineering work and evaluated costs, Avenger grid, soldier planned assignments, selected shared builds, actual allocations, recorded inventory balances, ruleset, difficulty, sources and preferences. `recommend(campaign)` derives research, Engineering, Avenger and build-stock candidates. Action keys include category, action semantics and target ID; equivalent actions aggregate their goals. Unknown inventory is not zero and manufacturing history is not possession. Missing content and unknown costs are explicit; no stock is reserved.

## Ranking and feedback

Scores are relative ordering aids, not predictions: `4 × highest bounded declared priority + 2 × min(goal count, 5) + 2 if ready + profile/preference adjustment`. Ties use stable action keys. Profiles are Balanced, Research, Equipment, Infrastructure, Resources and Custom; bounded campaign preference weights modify ranking only. Dismissed or deferred candidates are suppressed only while their material fingerprint (campaign, action, goals, priorities, status, blockers, sources and evidence) is unchanged. Acknowledgements and reasons are retained; changed conditions make advice reappear.

## What-if and limits

`what_if_research(campaign, object_id)` evaluates modeled direct requirement expressions for active plan targets and Engineering orders using a hypothetical completed-research ID. It returns before/after states and remaining explanations without writing campaign data. It does not simulate mission mechanics or infer unknown stock; transitive consequences are not automatically completed or claimed. OR alternatives are exposed rather than treated as all mandatory.

## Persistence

Migration `f11a582ca001` adds only campaign preferences and feedback. Derived recommendations are never stored as authoritative state. Downgrade intentionally requires backup restoration. No Phase 11B UI is included.
