from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from app.extensions import db
from app.models import (
    CampaignBuild,
    CampaignStrategyPreferences,
    CatalogObject,
    ContentSource,
    StrategyFeedback,
)
from app.services import (
    avenger,
    builds,
    campaign_sources,
    engineering,
    inventory,
    planning,
    research,
    soldiers,
)
from app.services.dependency_index import DependencyIndex

PROFILES = {
    "balanced": {},
    "research": {"research": 2},
    "equipment": {"inventory": 2, "engineering": 2},
    "infrastructure": {"avenger": 2},
    "resources": {"inventory": 2, "engineering": 1},
    "custom": {},
}
WEIGHTS = ("research", "equipment", "infrastructure", "resources", "plans")


class StrategyError(ValueError):
    pass


@dataclass(frozen=True)
class Evidence:
    category: str
    description: str
    source: str


@dataclass(frozen=True)
class Candidate:
    campaign_id: int
    action_key: str
    category: str
    target_id: int
    label: str
    readiness: str
    goals: tuple[str, ...]
    facts: tuple[Evidence, ...]
    alternatives: tuple[str, ...]
    unknowns: tuple[str, ...]
    blockers: tuple[str, ...]
    sources: tuple[str, ...]
    expected_effect: str
    score: int
    ranking: tuple[str, ...]
    fingerprint: str
    feedback: str | None = None
    feedback_reason: str | None = None


@dataclass(frozen=True)
class StrategyContext:
    campaign_id: int
    campaign_name: str
    ruleset: str | None
    difficulty: str
    sources: tuple[str, ...]
    profile: str
    weights: tuple[tuple[str, int], ...]
    inventory_balances: tuple
    plans: tuple
    research: object
    engineering: tuple
    grid: object
    soldiers: tuple
    selected_builds: tuple
    allocations: tuple


def _preferences(campaign):
    row = db.session.get(CampaignStrategyPreferences, campaign.id)
    if row is None:
        return "balanced", {key: 0 for key in WEIGHTS}
    return row.profile, {key: getattr(row, key + "_weight") for key in WEIGHTS}


def save_preferences(campaign, *, profile="balanced", **weights):
    if profile not in PROFILES or set(weights) - set(WEIGHTS):
        raise StrategyError("Invalid strategy profile or preference.")
    clean = {key: weights.get(key, 0) for key in WEIGHTS}
    if any(not isinstance(value, int) or isinstance(value, bool) or not -3 <= value <= 3 for value in clean.values()):
        raise StrategyError("Preference weights must be integers from -3 to 3.")
    row = db.session.get(CampaignStrategyPreferences, campaign.id)
    if row is None:
        row = CampaignStrategyPreferences(campaign_id=campaign.id)
        db.session.add(row)
    row.profile = profile
    for key, value in clean.items():
        setattr(row, key + "_weight", value)
    db.session.commit()
    return row


def context(campaign):
    with db.session.no_autoflush:
        return _context(campaign)


def _context(campaign):
    profile, weights = _preferences(campaign)
    plan_views = tuple((plan, tuple(items)) for plan, items in planning.plan_views(campaign) if plan.status == "active")
    inventory_ids = {row.catalog_object_id for row in inventory.transaction_history(campaign)}
    inventory_balances = tuple((object_id, inventory.balance(campaign, object_id)) for object_id in sorted(inventory_ids))
    return StrategyContext(
        campaign.id, campaign.name, campaign.game_profile_slug, campaign.difficulty,
        tuple(view.name for view in campaign_sources.list_campaign_sources(campaign.id) if view.enabled),
        profile, tuple(sorted(weights.items())), inventory_balances, plan_views, research.browse_research(campaign),
        tuple((order, engineering.evaluate_order(campaign, order)) for order in engineering.list_orders(campaign)),
        avenger.get_grid_view(campaign), tuple(soldiers.list_soldier_views(campaign)),
        tuple(builds.list_builds(campaign)), tuple(inventory.list_allocations(campaign)),
    )


def _fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def recommend(campaign, *, include_dismissed=False):
    with db.session.no_autoflush:
        return _recommend(campaign, include_dismissed=include_dismissed)


def _recommend(campaign, *, include_dismissed=False):
    snapshot = context(campaign)
    index = DependencyIndex(campaign, include_missing_requirements=True)
    preferences = dict(snapshot.weights)
    profile = PROFILES.get(snapshot.profile, {})
    aggregated = {}

    def add(category, action, target_id, label, readiness, goal, priority, blockers=(), unknowns=(), source=None, effect=None, evidence=None):
        key = f"{category}:{action}:{target_id}"
        entry = aggregated.setdefault(key, {"category": category, "target_id": target_id, "label": label,
            "readiness": readiness, "goals": set(), "priority": 0, "blockers": set(), "unknowns": set(),
            "sources": set(), "effects": set(), "evidence": set(), "alternatives": set()})
        severity = {"satisfied": 0, "ready": 1, "actionable": 1, "unknown": 2, "blocked": 3, "missing_content": 4}
        if severity.get(readiness, 2) > severity.get(entry["readiness"], 2):
            entry["readiness"] = readiness
        if goal:
            entry["goals"].add(goal)
        entry["priority"] = max(entry["priority"], priority)
        entry["blockers"].update(blockers)
        entry["unknowns"].update(unknowns)
        if source:
            entry["sources"].add(source)
        if effect:
            entry["effects"].add(effect)
        if evidence:
            entry["evidence"].add(evidence)

    def linked_goals_for_object(object_id):
        winner = index.winner_of(object_id)
        linked = []
        for plan, evaluations in snapshot.plans:
            for evaluation in evaluations:
                if evaluation.item.intent_state in ("completed", "cancelled"):
                    continue
                if any(target == object_id or (winner is not None and index.winner_of(target) == winner)
                       for target in evaluation.object_ids):
                    priority = max(0, min(3, evaluation.item.priority)) + max(0, planning.PRIORITIES.get(plan.priority, 1) - 1)
                    linked.append((f"{plan.name}: {evaluation.label}", priority))
        return linked

    for plan, evaluations in snapshot.plans:
        for evaluation in evaluations:
            item = evaluation.item
            if item.intent_state in ("completed", "cancelled") or evaluation.readiness == "satisfied":
                continue
            goal = f"{plan.name}: {evaluation.label}"
            priority = max(0, min(3, item.priority)) + max(0, planning.PRIORITIES.get(plan.priority, 1) - 1)
            alternatives_by_target = {}
            for object_id in evaluation.object_ids:
                obj = db.session.get(CatalogObject, object_id)
                if obj is None:
                    continue
                winner = index.winner_of(obj.id)
                if winner is not None:
                    _, graph = planning.requirement_graph(campaign, winner)
                    graph_names = {node.object_id: node.name for node in graph.nodes if node.object_id is not None}
                    alternatives_by_target[winner] = [' or '.join(graph_names.get(member, f'Object #{member}') for member in group.member_ids)
                                                      for group in graph.analysis.alternatives]
                    mandatory = set(graph.analysis.mandatory_steps)
                    for node in graph.nodes:
                        if node.object_id is None or node.object_id == winner or node.object_id not in mandatory:
                            continue
                        slug = index.type_slug(node.object_id)
                        if slug not in ("research_project", "autopsy_project", "technology", "facility"):
                            continue
                        state, reasons, _ = planning._object_evaluation(index, node.object_id)
                        if state != "ready":
                            continue
                        category = "avenger" if slug == "facility" else "research"
                        node_obj = db.session.get(CatalogObject, node.object_id)
                        node_source = db.session.get(ContentSource, node_obj.source_id) if node_obj else None
                        add(category, "pursue", node.object_id, f"Pursue {node.name}", state, goal, priority,
                            source=node_source.name if node_source else None, effect="Advances the linked objective's requirements.",
                            evidence="Mandatory catalog prerequisite and campaign progress")
            if item.target_type == "catalog" and evaluation.object_ids:
                obj = db.session.get(CatalogObject, evaluation.object_ids[0])
                if obj:
                    resolved_id = index.winner_of(obj.id) or obj.id
                    effective_obj = db.session.get(CatalogObject, resolved_id) or obj
                    slug = index.type_slug(resolved_id)
                    category = "avenger" if slug == "facility" else "research" if slug in ("research_project", "autopsy_project", "technology") else "engineering"
                    source = db.session.get(ContentSource, effective_obj.source_id)
                    add(category, "pursue", resolved_id, f"Pursue {effective_obj.name}", evaluation.readiness, goal, priority,
                        blockers=evaluation.blockers, unknowns=tuple(evaluation.blockers) if evaluation.readiness == "unknown" else (),
                        source=source.name if source else None, effect="Advances the selected campaign objective.",
                        evidence="Campaign planning objective and effective catalog")
                    if index.winner_of(obj.id) is not None:
                        aggregated[f"{category}:pursue:{resolved_id}"]["alternatives"].update(filter(None, alternatives_by_target.get(resolved_id, ())))
            if item.build_template_id:
                template = db.session.get(CampaignBuild, item.build_template_id)
                if template:
                    counts = {}
                    for object_id in [template.base_object_id, *(slot.attached_object_id for slot in template.slots)]:
                        winner = index.winner_of(object_id) or object_id
                        counts[winner] = counts.get(winner, 0) + 1
                    for object_id, needed in counts.items():
                        obj = db.session.get(CatalogObject, object_id)
                        if obj is None:
                            continue
                        balance = inventory.balance(campaign, object_id)
                        if balance.known and balance.available >= Decimal(needed) and not balance.missing_content:
                            continue
                        if balance.missing_content:
                            readiness, detail = "missing_content", "The required content source is unavailable."
                        elif balance.ownership_model == 'squad_wide':
                            readiness, detail = 'unknown', 'This component is a squad-wide entitlement, not individual inventory.'
                        elif not balance.known:
                            readiness, detail = "unknown", "Inventory is not tracked; ownership is unknown."
                        else:
                            readiness, detail = "blocked", f"Requires {needed}; {balance.available} available and {balance.allocated} allocated."
                        source = db.session.get(ContentSource, obj.source_id)
                        add("inventory", "obtain", obj.id, f"Review {obj.name} stock", readiness, goal, priority,
                            blockers=(detail,) if readiness == "blocked" else (), unknowns=(detail,) if readiness == "unknown" else (),
                            source=source.name if source else None, effect="May supply the planned build; no stock is reserved.",
                            evidence="Build template components and campaign inventory ledger")
    represented_builds = {evaluation.item.build_template_id for plan, evaluations in snapshot.plans for evaluation in evaluations
                          if evaluation.item.build_template_id and evaluation.item.intent_state not in ('completed', 'cancelled')}
    for soldier in snapshot.soldiers:
        for assignment in soldier.assignments:
            if assignment.build is None or assignment.build.id in represented_builds:
                continue
            template = db.session.get(CampaignBuild, assignment.build.id)
            if template is None:
                continue
            required = {}
            for object_id in [template.base_object_id, *(slot.attached_object_id for slot in template.slots)]:
                resolved = index.winner_of(object_id) or object_id
                required[resolved] = required.get(resolved, 0) + 1
            for object_id, needed in required.items():
                obj = db.session.get(CatalogObject, object_id)
                if obj is None:
                    continue
                balance = inventory.balance(campaign, object_id)
                if balance.known and balance.available >= Decimal(needed) and not balance.missing_content:
                    continue
                state = 'missing_content' if balance.missing_content else 'unknown' if not balance.known or balance.ownership_model == 'squad_wide' else 'blocked'
                message = 'The required content source is unavailable.' if state == 'missing_content' else 'A squad-wide entitlement is not individual inventory.' if balance.ownership_model == 'squad_wide' else 'Inventory is not tracked; ownership is unknown.' if state == 'unknown' else f'Requires {needed}; {balance.available} available and {balance.allocated} allocated.'
                source = db.session.get(ContentSource, obj.source_id)
                add('inventory', 'obtain', obj.id, f'Review {obj.name} stock', state,
                    f'{soldier.display_name}: {template.name}', 0,
                    blockers=(message,) if state in ('blocked', 'missing_content') else (),
                    unknowns=(message,) if state == 'unknown' else (), source=source.name if source else None,
                    effect='May supply the planned soldier build; no stock is reserved.',
                    evidence='Soldier planned build and campaign inventory ledger')
    for card in snapshot.research.cards:
        if card.ref.status != 'available':
            continue
        status, blockers, _ = planning._object_evaluation(index, card.ref.object_id)
        add('research', 'pursue', card.ref.object_id, f'Pursue {card.ref.name}', status, None, 0,
            blockers=blockers if status in ('blocked', 'missing_content') else (),
            unknowns=blockers if status == 'unknown' else (), source=card.ref.source_name,
            effect='Available research can be considered; no strategic importance is assumed.',
            evidence='Campaign research status and effective catalog')
    for cell in snapshot.grid.cells:
        if cell.facility is None or cell.build_state != 'planned':
            continue
        target = cell.facility.object_id
        state, reasons, _ = planning._object_evaluation(index, target)
        room_reasons = (cell.room_blocker,) if cell.room_blocker else ()
        if room_reasons:
            state = 'blocked'
        elif state == 'ready':
            state = 'unknown'
        add('avenger', f'construct-{cell.coordinate}', target, f'Review {cell.facility.name} at {cell.coordinate}', state,
            f'Avenger: {cell.coordinate}', 1, blockers=tuple(reasons) + room_reasons,
            unknowns=('Resource costs and availability require verification.',),
            effect='Advances the planned facility; construction is not started automatically.',
            evidence='Campaign Avenger grid and catalog prerequisites')
    for order, view in snapshot.engineering:
        if view.progress in ("completed", "cancelled"):
            continue
        obj = db.session.get(CatalogObject, order.target_object_id)
        if obj is None:
            continue
        source = db.session.get(ContentSource, obj.source_id)
        goals = linked_goals_for_object(obj.id) or [(None, max(0, min(3, order.priority)))]
        for goal, priority in goals:
            add("engineering", "work", order.id, f"Review {obj.name} engineering work", view.readiness, goal,
                max(priority, max(0, min(3, order.priority))), blockers=view.blockers, unknowns=view.unknown,
                source=source.name if source else None, effect="Advances the recorded work order, not proof of ownership.",
                evidence="Campaign engineering work order and evaluated requirements")
    feedback = {row.action_key: row for row in StrategyFeedback.query.filter_by(campaign_id=campaign.id).all()}
    result = []
    for key, entry in aggregated.items():
        goals = tuple(sorted(entry["goals"]))
        readiness = entry["readiness"]
        weight_key = {"research": "research", "avenger": "infrastructure", "engineering": "equipment", "inventory": "equipment"}[entry["category"]]
        weight = preferences[weight_key] + profile.get(entry["category"], 0)
        if goals:
            weight += preferences["plans"]
        if entry["category"] in ("engineering", "inventory"):
            weight += preferences["resources"]
        score = entry["priority"] * 4 + min(len(goals), 5) * 2 + (2 if readiness in ("ready", "actionable") else 0) + weight
        ranking = (f"Highest declared priority contribution: {entry['priority'] * 4}",
                   f"Linked goals contribution: {min(len(goals), 5) * 2}",
                   f"Readiness contribution: {2 if readiness in ('ready', 'actionable') else 0}",
                   f"Profile and preference contribution: {weight}")
        fingerprint = _fingerprint({"campaign_id": campaign.id, "key": key, "goals": goals, "priority": entry["priority"], "readiness": readiness,
                                    "blockers": sorted(entry["blockers"]), "unknowns": sorted(entry["unknowns"]),
                                    "sources": sorted(entry["sources"]), "alternatives": sorted(entry["alternatives"]),
                                    "ruleset": snapshot.ruleset, "enabled_sources": snapshot.sources,
                                    "evidence": sorted(entry["evidence"]), "effects": sorted(entry["effects"])})
        row = feedback.get(key)
        disposition = row.disposition if row and row.fingerprint == fingerprint else None
        if disposition in ("dismissed", "deferred") and not include_dismissed:
            continue
        result.append(Candidate(campaign.id, key, entry["category"], entry["target_id"], entry["label"], readiness, goals,
            tuple(Evidence("fact", text, "campaign and catalog") for text in sorted(entry["evidence"])),
            tuple(sorted(entry["alternatives"])), tuple(sorted(entry["unknowns"])), tuple(sorted(entry["blockers"])), tuple(sorted(entry["sources"])),
            " ".join(sorted(entry["effects"])), score, ranking, fingerprint, disposition, row.reason if disposition else None))
    return tuple(sorted(result, key=lambda item: (-item.score, item.action_key)))


def set_feedback(campaign, candidate, disposition, reason=None):
    if disposition not in ("dismissed", "acknowledged", "deferred"):
        raise StrategyError("Invalid feedback disposition.")
    if candidate.campaign_id != campaign.id:
        raise StrategyError("Recommendation belongs to another campaign.")
    current = next((item for item in recommend(campaign, include_dismissed=True) if item.action_key == candidate.action_key), None)
    if current is None or current.fingerprint != candidate.fingerprint:
        raise StrategyError("Recommendation is stale or belongs to another campaign.")
    row = StrategyFeedback.query.filter_by(campaign_id=campaign.id, action_key=current.action_key).first()
    if row is None:
        row = StrategyFeedback(campaign_id=campaign.id, action_key=current.action_key)
        db.session.add(row)
    row.fingerprint, row.disposition, row.reason = current.fingerprint, disposition, (reason or "").strip() or None
    db.session.commit()
    return row


def what_if_research(campaign, object_id):
    with db.session.no_autoflush:
        return _what_if_research(campaign, object_id)


def _what_if_research(campaign, object_id):
    index = DependencyIndex(campaign, include_missing_requirements=True)
    winner = index.winner_of(object_id)
    if winner is None or index.type_slug(winner) not in ("research_project", "autopsy_project", "technology"):
        raise StrategyError("Choose research available in this campaign.")
    facts = index.facts()
    before = {key for key, fact in facts.items() if fact.recorded == "completed" or fact.override_satisfied}
    after = before | {winner}
    changes = []
    affected_orders = []
    for plan, evaluations in planning.plan_views(campaign):
        if plan.status != "active":
            continue
        for evaluation in evaluations:
            if evaluation.item.intent_state in ('completed', 'cancelled'):
                continue
            for target in evaluation.object_ids:
                target_winner = index.winner_of(target)
                if target_winner is None:
                    continue
                roots = index.roots_for(target_winner)
                prior = inventory.evaluate_requirements_for_inventory(campaign, roots, satisfied_ids=before)
                simulated = inventory.evaluate_requirements_for_inventory(campaign, roots, satisfied_ids=after)
                if prior.state != simulated.state or prior.descriptions != simulated.descriptions:
                    changes.append((plan.name, evaluation.label, prior.state, simulated.state, simulated.descriptions))
    for order in engineering.list_orders(campaign):
        if order.progress in ('completed', 'cancelled'):
            continue
        target_winner = index.winner_of(order.target_object_id)
        if target_winner is None:
            continue
        roots = index.roots_for(target_winner)
        attrs = index.effective[target_winner].get('attributes') or {}
        prior = inventory.evaluate_requirements_for_inventory(campaign, roots, quantity=order.quantity_requested,
                    cost_basis=attrs.get('cost_basis'), satisfied_ids=before)
        simulated = inventory.evaluate_requirements_for_inventory(campaign, roots, quantity=order.quantity_requested,
                    cost_basis=attrs.get('cost_basis'), satisfied_ids=after)
        if prior.state != simulated.state or prior.descriptions != simulated.descriptions:
            affected_orders.append((order.id, prior.state, simulated.state, simulated.descriptions))
    return {"object_id": winner, "changes": tuple(changes), "engineering_changes": tuple(affected_orders),
            "limitations": ("Simulation checks currently modeled direct requirement expressions; it does not mutate state or simulate untracked mechanics.",)}
