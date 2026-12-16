# Campaign strategy service — Phase 11A

## Facts, conclusions and advice

`app.services.strategy` creates an on-demand, read-only campaign snapshot and recommendation candidates. Catalog relationships, campaign state and recorded inventory are facts; readiness and shortages are derived conclusions; profile weights are user preferences, not game mechanics. The service performs no automatic gameplay actions. No community recommendations are bundled and no external service is queried. `CuratedAdviceRule` and `evaluate_advice_rules` validate stable unique rule IDs, version, applicable rulesets and required sources, explicit supported observable conditions, suggested action, rationale, HTTP(S) provenance and evidence classification. Invalid, duplicate, out-of-scope, missing-provenance, unavailable or blocked rules are omitted. Eligible subjective advice is separate from verified facts; it does not override factual readiness. The optional reference date is retained on the rule. LWOTC mission, haven, infiltration and regional data are not currently tracked and are not invented.

## Snapshot and categories

`context(campaign)` gathers active plans, research browse state, Engineering work and evaluated costs, Avenger grid, soldier planned assignments, selected shared builds, actual allocations, recorded inventory balances, ruleset, difficulty, sources and preferences. `recommend(campaign)` derives research, Engineering, Avenger and build-stock candidates, and exposes stable `(plan_id, objective_id)` goal references alongside labels. Action keys include category, action semantics and target ID; equivalent actions aggregate their goals and linked Engineering order evidence. Unknown inventory is not zero and manufacturing history is not possession. A soldier's actual allocation is available to that same soldier when evaluating their build, but is not free stock for other soldiers. Missing content and unknown costs are explicit; no stock is reserved.

## Ranking and feedback

Scores are relative ordering aids, not predictions: `4 × highest bounded declared priority + 2 × min(goal count, 5) + 2 if ready + profile/preference adjustment`. Ties use stable action keys. Profiles are Balanced, Research, Equipment, Infrastructure, Resources and Custom; bounded campaign preference weights modify ranking only. Dismissed or deferred candidates are suppressed only while their material fingerprint (campaign, action, goals, priorities, status, blockers, sources and evidence) is unchanged. Acknowledgements and reasons are retained; changed conditions make advice reappear.

## What-if and limits

`what_if_research(campaign, object_id)` evaluates modeled direct requirement expressions for active plan targets and Engineering orders using a hypothetical completed-research ID. It returns before/after states and remaining explanations without writing campaign data. It does not simulate mission mechanics or infer unknown stock; transitive consequences are not automatically completed or claimed. OR alternatives are exposed rather than treated as all mandatory.

## Performance and freshness

`tests/test_strategy_performance.py` provides a query-growth regression guard. These are single-run observations with tracing overhead, not a production SLA.

A larger file-backed scratch workload contained 423 catalog objects, 430 relationships, eight total sources (four synthetic mods), 30 plans, 210 objectives, 150 Engineering orders, 500 inventory transactions, 40 soldiers, 10 builds and a 260-node dependency chain with alternatives. With 30 mixed recorded research states, after request-local reuse and shared Engineering output/readiness caches, the final single-run measurements were 4.797 s / 1,675 queries for recommendations and 4.785 s / 1,709 queries for the dashboard without tracing; under `tracemalloc`, 22.246 s and 24.573 s respectively, with a 15.56 MiB traced peak and approximately 118 MiB process peak RSS. Both operations issued zero writes. This local stress observation is not a latency SLA; the approximately five-second untraced result indicates that further batching and profiling may benefit unusually large campaigns.

Evaluation reuses dependency indexes, balances and graph results only within a single call; no derived recommendations are cached across requests. Campaign changes are therefore read again on the next request. Callers supplying a prebuilt snapshot must use it only within the same read operation and campaign.

## Persistence

Migration `f11a582ca001` adds only campaign preferences and feedback. Derived recommendations are never stored as authoritative state. Downgrade intentionally requires backup restoration. Phase 11B can consume `context`, `recommend`, `save_preferences`, `set_feedback`, `evaluate_advice_rules` and `what_if_research`; candidates expose goals, stable goal IDs, readiness, facts, traceable direct-prerequisite evidence, blockers, unknowns, alternatives, sources, ranking, fingerprint and separately labelled advice. Phase 11B provides a campaign Strategy dashboard, recommendation detail dialogs, category filters, profile/weight settings, feedback controls, explicit plan-add flow, side-by-side comparison and research-only read-only what-if view. Missing sources and unknown values are displayed; comparison does not infer unmodeled costs.
