from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from app.extensions import db
from app.models import (
    CampaignAvengerCell,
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
class CuratedAdviceRule:
    rule_id: str
    version: str
    rulesets: tuple[str, ...]
    required_sources: tuple[str, ...]
    condition: str
    subject_template_key: str
    subject_source_slug: str
    action: str
    rationale: str
    provenance: str
    evidence_category: str
    reference_date: str | None = None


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
    goal_ids: tuple[tuple[int, int], ...]
    facts: tuple[Evidence, ...]
    prerequisite_evidence: tuple[Evidence, ...]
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
    advice: tuple[Evidence, ...] = ()


@dataclass(frozen=True)
class StrategyContext:
    campaign_id: int
    campaign_name: str
    ruleset: str | None
    difficulty: str
    sources: tuple[str, ...]
    source_slugs: tuple[str, ...]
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
    inventory_index = DependencyIndex(campaign, include_missing_requirements=True)
    inventory_balances = tuple((object_id, inventory.balance(campaign, object_id, index=inventory_index)) for object_id in sorted(inventory_ids))
    balance_cache = dict(inventory_balances)
    engineering_readiness_cache = {}
    engineering_outputs_cache = {}
    enabled_sources = tuple(view for view in campaign_sources.list_campaign_sources(campaign.id) if view.enabled)
    return StrategyContext(
        campaign.id, campaign.name, campaign.game_profile_slug, campaign.difficulty,
        tuple(view.name for view in enabled_sources), tuple(view.slug for view in enabled_sources),
        profile, tuple(sorted(weights.items())), inventory_balances, plan_views, research.browse_research(campaign),
        tuple((order, engineering.evaluate_order(campaign, order, index=inventory_index, balances=balance_cache, readiness_cache=engineering_readiness_cache, outputs_cache=engineering_outputs_cache)) for order in engineering.list_orders(campaign)),
        avenger.get_grid_view(campaign), tuple(soldiers.list_soldier_views(campaign)),
        tuple(builds.list_builds(campaign)), tuple(inventory.list_allocations(campaign)),
    )


def _alternatives(campaign, index, graph, *, reachable=None, balances=None):
    from app.domain.requirements import RequirementGroup, RequirementLeaf

    facts = index.facts()
    satisfied = {key for key, fact in facts.items() if fact.recorded == 'completed' or fact.override_satisfied}
    result = []
    visited = set()

    def describe(node):
        if isinstance(node, RequirementLeaf):
            return node.name
        parts = [describe(member) for member in node.members]
        text = (' or ' if node.logic == 'OR' else ' and ').join(parts)
        return f'({text})' if len(parts) > 1 else text

    def visit(node):
        if not isinstance(node, RequirementGroup):
            return
        status = inventory.evaluate_requirements_for_inventory(campaign, [node], satisfied_ids=satisfied, index=index, balances=balances)
        if status.state == 'satisfied':
            return
        if node.logic == 'OR' and len(node.members) > 1:
            result.append(describe(node))
        for child in node.members:
            visit(child)

    reachable = (reachable if reachable is not None else _unmet_ancestors(campaign, index, graph.target_id, balances=balances)) | {graph.target_id}
    for graph_node in graph.nodes:
        if graph_node.object_id is None or graph_node.object_id in visited or graph_node.object_id not in reachable:
            continue
        visited.add(graph_node.object_id)
        if graph_node.object_id in satisfied:
            continue
        for root in index.roots_for(graph_node.object_id):
            visit(root)
    return tuple(dict.fromkeys(result))


def _unmet_ancestors(campaign, index, target_id, *, balances=None):
    from app.domain.requirements import RequirementGroup, RequirementLeaf

    facts = index.facts()
    satisfied = {key for key, fact in facts.items() if fact.recorded == 'completed' or fact.override_satisfied}
    reachable = set()
    visited = set()
    pending = [target_id]
    while pending:
        dependent = pending.pop()
        if dependent in visited or dependent in satisfied:
            continue
        visited.add(dependent)
        nodes = list(index.roots_for(dependent))
        while nodes:
            node = nodes.pop()
            state = inventory.evaluate_requirements_for_inventory(campaign, [node], satisfied_ids=satisfied, index=index, balances=balances)
            if state.state == 'satisfied':
                continue
            if isinstance(node, RequirementGroup):
                nodes.extend(node.members)
            elif isinstance(node, RequirementLeaf) and node.gating:
                winner = index.winner_of(node.object_id)
                if winner is not None:
                    reachable.add(winner)
                    pending.append(winner)
    return reachable


def _fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


CURATED_ADVICE_RULES: tuple[CuratedAdviceRule, ...] = ()


def evaluate_advice_rules(campaign, rules=None, *, snapshot=None, index=None):
    from collections import Counter
    from urllib.parse import urlparse

    if rules is None:
        rules = CURATED_ADVICE_RULES
    with db.session.no_autoflush:
        snapshot = snapshot or context(campaign)
        index = index or DependencyIndex(campaign, include_missing_requirements=True)
        if snapshot.campaign_id != campaign.id or index.campaign.id != campaign.id:
            raise StrategyError("Advice context belongs to a different campaign.")
        valid = []
        counts = Counter(rule.rule_id for rule in rules if isinstance(rule, CuratedAdviceRule) and isinstance(rule.rule_id, str))
        for rule in rules:
            if not isinstance(rule, CuratedAdviceRule) or not isinstance(rule.rule_id, str) or counts[rule.rule_id] != 1:
                continue
            strings = (rule.rule_id, rule.version, rule.subject_source_slug, rule.subject_template_key,
                       rule.action, rule.rationale, rule.provenance, rule.evidence_category, rule.condition)
            if (any(not isinstance(value, str) or not value.strip() for value in strings)
                    or not isinstance(rule.rulesets, tuple) or not rule.rulesets
                    or not isinstance(rule.required_sources, tuple) or not rule.required_sources
                    or any(not isinstance(value, str) or not value.strip() for value in rule.rulesets + rule.required_sources)
                    or rule.evidence_category not in ('community_opinion', 'curated_guidance')
                    or rule.condition not in ('available_research', 'active_objective')):
                continue
            try:
                reference = urlparse(rule.provenance)
                valid_reference = reference.scheme in ('http', 'https') and bool(reference.hostname) and reference.username is None and reference.password is None
            except ValueError:
                valid_reference = False
            if not valid_reference:
                continue
            if snapshot.ruleset not in rule.rulesets or not set(rule.required_sources) <= set(snapshot.source_slugs):
                continue
            if rule.subject_source_slug not in snapshot.source_slugs:
                continue
            source = ContentSource.query.filter_by(slug=rule.subject_source_slug).first()
            subject = CatalogObject.query.filter_by(source_id=source.id, template_key=rule.subject_template_key).first() if source else None
            if subject is None:
                continue
            winner = index.winner_of(subject.id)
            if winner is None:
                continue
            if rule.condition == 'available_research':
                if index.type_slug(winner) not in ('research_project', 'autopsy_project', 'technology'):
                    continue
                readiness, _, _ = planning._object_evaluation(index, winner)
                if readiness != 'ready':
                    continue
            else:
                matches = [evaluation for plan, evaluations in snapshot.plans for evaluation in evaluations
                           if evaluation.item.intent_state not in ('completed', 'cancelled')
                           and evaluation.readiness == 'ready'
                           and any(index.winner_of(target) == winner for target in evaluation.object_ids)]
                if not matches:
                    continue
            valid.append((rule, winner))
        return tuple(sorted(valid, key=lambda entry: (entry[0].rule_id, entry[0].version)))


def recommend(campaign, *, include_dismissed=False, snapshot=None):
    with db.session.no_autoflush:
        return _recommend(campaign, include_dismissed=include_dismissed, snapshot=snapshot)


def _recommend(campaign, *, include_dismissed=False, snapshot=None):
    snapshot = snapshot or context(campaign)
    if snapshot.campaign_id != campaign.id:
        raise StrategyError("Strategy snapshot belongs to a different campaign.")
    index = DependencyIndex(campaign, include_missing_requirements=True)
    preferences = dict(snapshot.weights)
    stock_cache = dict(snapshot.inventory_balances)
    profile = PROFILES.get(snapshot.profile, {})
    aggregated = {}
    graph_cache = {}
    readiness_cache = {}
    reachable_cache = {}
    alternative_cache = {}

    def graph_for(target):
        if target not in graph_cache:
            graph_cache[target] = planning.requirement_graph(campaign, target, index=index)[1]
        return graph_cache[target]

    def readiness_for(target):
        if target not in readiness_cache:
            readiness_cache[target] = planning._object_evaluation(index, target, balances=stock_cache)
        return readiness_cache[target]

    def add(category, action, target_id, label, readiness, goal, priority, blockers=(), unknowns=(), source=None, effect=None, evidence=None, goal_id=None):
        key = f"{category}:{action}:{target_id}"
        entry = aggregated.setdefault(key, {"category": category, "target_id": target_id, "label": label,
            "readiness": readiness, "goals": set(), "priority": 0, "blockers": set(), "unknowns": set(),
            "sources": set(), "effects": set(), "evidence": set(), "alternatives": set(), "goal_ids": set(), "advice": set()})
        severity = {"satisfied": 0, "ready": 1, "actionable": 1, "unknown": 2, "blocked": 3, "missing_content": 4}
        if severity.get(readiness, 2) > severity.get(entry["readiness"], 2):
            entry["readiness"] = readiness
        if goal:
            entry["goals"].add(goal)
        if goal_id is not None:
            entry["goal_ids"].add(goal_id)
        entry["priority"] = max(entry["priority"], priority)
        entry["blockers"].update(blockers)
        entry["unknowns"].update(unknowns)
        if source:
            entry["sources"].add(source)
        if effect:
            entry["effects"].add(effect)
        if evidence:
            entry["evidence"].add(evidence)

    def available_for_soldier(balance, object_id, soldier_id):
        if not balance.known:
            return None
        assigned = sum(allocation.quantity_micros for allocation in snapshot.allocations
                       if allocation.soldier_id == soldier_id
                       and (index.winner_of(allocation.catalog_object_id) or allocation.catalog_object_id) == object_id)
        return balance.available + Decimal(assigned) / inventory.SCALE

    def add_graph_evidence(action_key, graph, label):
        entry = aggregated.get(action_key)
        if entry is None:
            return
        nodes = {node.node_id: node for node in graph.nodes}
        target = f'o{graph.target_id}'
        pending = [target]
        visited = set()
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            node = nodes.get(current)
            if node is None or (current != target and node.kind == 'object'):
                continue
            for edge in graph.edges:
                if edge.target != current:
                    continue
                source_node = nodes.get(edge.source)
                if source_node is None:
                    continue
                if source_node.kind == 'gate':
                    pending.append(edge.source)
                else:
                    requirement = f'{source_node.name} (catalog #{source_node.object_id})'
                    if edge.amount is not None:
                        requirement += f' × {edge.amount:g}'
                    entry['evidence'].add(f'{label}: {edge.relationship or "prerequisite"} {requirement}')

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
                    linked.append((f"{plan.name}: {evaluation.label}", priority, (plan.id, evaluation.item.id)))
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
                    graph = graph_for(winner)
                    if winner not in reachable_cache:
                        reachable_cache[winner] = _unmet_ancestors(campaign, index, winner, balances=stock_cache)
                        alternative_cache[winner] = _alternatives(campaign, index, graph, reachable=reachable_cache[winner], balances=stock_cache)
                    alternatives_by_target[winner] = alternative_cache[winner]
                    reachable = reachable_cache[winner]
                    mandatory = set(graph.analysis.mandatory_steps) & reachable
                    optional = set(graph.analysis.optional_steps) & reachable
                    for node in graph.nodes:
                        if node.object_id is None or node.object_id == winner or node.object_id not in optional:
                            continue
                        slug = index.type_slug(node.object_id)
                        if slug not in ("research_project", "autopsy_project", "technology", "facility"):
                            continue
                        state, _, _ = readiness_for(node.object_id)
                        if state != 'ready':
                            continue
                        category = 'avenger' if slug == 'facility' else 'research'
                        node_obj = db.session.get(CatalogObject, node.object_id)
                        node_source = db.session.get(ContentSource, node_obj.source_id) if node_obj else None
                        add(category, 'pursue', node.object_id, f'Pursue {node.name}', state, goal, priority,
                            source=node_source.name if node_source else None,
                            effect='One alternative toward the linked objective; other paths may exist.',
                            evidence='Optional catalog prerequisite and campaign progress', goal_id=(plan.id, item.id))
                        add_graph_evidence(f'{category}:pursue:{node.object_id}', graph, f'Alternative for {goal}')
                    for node in graph.nodes:
                        if node.object_id is None or node.object_id == winner or node.object_id not in mandatory:
                            continue
                        slug = index.type_slug(node.object_id)
                        if slug not in ("research_project", "autopsy_project", "technology", "facility"):
                            continue
                        state, _, _ = readiness_for(node.object_id)
                        if state != "ready":
                            continue
                        category = "avenger" if slug == "facility" else "research"
                        node_obj = db.session.get(CatalogObject, node.object_id)
                        node_source = db.session.get(ContentSource, node_obj.source_id) if node_obj else None
                        add(category, "pursue", node.object_id, f"Pursue {node.name}", state, goal, priority,
                            source=node_source.name if node_source else None, effect="Advances the linked objective's requirements.",
                            evidence="Mandatory catalog prerequisite and campaign progress", goal_id=(plan.id, item.id))
                        add_graph_evidence(f'{category}:pursue:{node.object_id}', graph, f'Requirement for {goal}')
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
                        evidence="Campaign planning objective and effective catalog", goal_id=(plan.id, item.id))
                    if index.winner_of(obj.id) is not None:
                        action_key = f"{category}:pursue:{resolved_id}"
                        aggregated[action_key]["alternatives"].update(filter(None, alternatives_by_target.get(resolved_id, ())))
                        graph = graph_for(resolved_id)
                        add_graph_evidence(action_key, graph, f'Requirements for {goal}')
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
                        balance = inventory.balance(campaign, object_id, index=index)
                        available = available_for_soldier(balance, object_id, item.soldier_id)
                        if balance.known and available >= Decimal(needed) and not balance.missing_content:
                            continue
                        if balance.missing_content:
                            readiness, detail = "missing_content", "The required content source is unavailable."
                        elif balance.ownership_model == 'squad_wide':
                            readiness, detail = 'unknown', 'This component is a squad-wide entitlement, not individual inventory.'
                        elif not balance.known:
                            readiness, detail = "unknown", "Inventory is not tracked; ownership is unknown."
                        else:
                            readiness, detail = "blocked", f"Requires {needed}; {available} available for this objective and {balance.allocated} allocated overall."
                        source = db.session.get(ContentSource, obj.source_id)
                        add("inventory", "obtain", obj.id, f"Review {obj.name} stock", readiness, goal, priority,
                            blockers=(detail,) if readiness in ("blocked", "missing_content") else (), unknowns=(detail,) if readiness == "unknown" else (),
                            source=source.name if source else None, effect="May supply the planned build; no stock is reserved.",
                            evidence="Build template components and campaign inventory ledger", goal_id=(plan.id, item.id))
    for soldier in snapshot.soldiers:
        for assignment in soldier.assignments:
            if assignment.build is None:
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
                balance = inventory.balance(campaign, object_id, index=index)
                available = available_for_soldier(balance, object_id, soldier.id)
                if balance.known and available >= Decimal(needed) and not balance.missing_content:
                    continue
                state = 'missing_content' if balance.missing_content else 'unknown' if not balance.known or balance.ownership_model == 'squad_wide' else 'blocked'
                message = 'The required content source is unavailable.' if state == 'missing_content' else 'A squad-wide entitlement is not individual inventory.' if balance.ownership_model == 'squad_wide' else 'Inventory is not tracked; ownership is unknown.' if state == 'unknown' else f'Requires {needed}; {available} available for this soldier and {balance.allocated} allocated overall.'
                source = db.session.get(ContentSource, obj.source_id)
                add('inventory', 'obtain', obj.id, f'Review {obj.name} stock', state,
                    f'{soldier.display_name}: {template.name}', 0,
                    blockers=(message,) if state in ('blocked', 'missing_content') else (),
                    unknowns=(message,) if state == 'unknown' else (), source=source.name if source else None,
                    effect='May supply the planned soldier build; no stock is reserved.',
                    evidence='Soldier planned build and campaign inventory ledger')
    for card in snapshot.research.cards:
        if card.ref.status != 'available' or card.ref.type_slug not in ('research_project', 'autopsy_project', 'technology'):
            continue
        status, blockers, _ = readiness_for(card.ref.object_id)
        add('research', 'pursue', card.ref.object_id, f'Pursue {card.ref.name}', status, None, 0,
            blockers=blockers if status in ('blocked', 'missing_content') else (),
            unknowns=blockers if status == 'unknown' else (), source=card.ref.source_name,
            effect='Available research can be considered; no strategic importance is assumed.',
            evidence='Campaign research status and effective catalog')
    for cell in snapshot.grid.cells:
        if cell.facility is None or cell.build_state != 'planned':
            continue
        target = cell.facility.object_id
        state, reasons, _ = readiness_for(target)
        room_reasons = (cell.room_blocker,) if cell.room_blocker else ()
        if not cell.facility.is_available:
            state = 'missing_content'
        elif room_reasons:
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
        linked = linked_goals_for_object(obj.id)
        resolved_id = index.winner_of(obj.id) or obj.id
        category = 'avenger' if order.work_type == 'facility_construction' else 'engineering'
        action_key = f'{category}:pursue:{resolved_id}'
        if order.work_type == 'facility_construction':
            cell = db.session.get(CampaignAvengerCell, order.cell_id) if order.cell_id else None
            facility_key = f'avenger:construct-{cell.coordinate}:{resolved_id}' if cell else None
            if facility_key in aggregated:
                action_key = facility_key
        if action_key not in aggregated:
            action_key = f'engineering:work:{order.id}'
            for goal, priority, goal_id in linked or [(None, max(0, min(3, order.priority)), None)]:
                add('engineering', 'work', order.id, f'Review {obj.name} engineering work', view.readiness, goal,
                    max(priority, max(0, min(3, order.priority))), blockers=view.blockers, unknowns=view.unknown,
                    source=source.name if source else None, effect='Advances the recorded work order, not proof of ownership.',
                    evidence='Campaign engineering work order and evaluated requirements', goal_id=goal_id)
        else:
            entry = aggregated[action_key]
            entry['blockers'].update(view.blockers)
            entry['unknowns'].update(view.unknown)
            severity = {'satisfied': 0, 'ready': 1, 'actionable': 1, 'unknown': 2, 'blocked': 3, 'missing_content': 4}
            if severity.get(view.readiness, 2) > severity.get(entry['readiness'], 2):
                entry['readiness'] = view.readiness
            if source:
                entry['sources'].add(source.name)
            for goal, priority, goal_id in linked:
                entry['goals'].add(goal)
                entry['goal_ids'].add(goal_id)
                entry['priority'] = max(entry['priority'], priority)
        aggregated[action_key]['evidence'].add(
            f'Work order #{order.id}: {order.quantity_requested} requested, {order.quantity_completed} completed, {view.progress}')
        for material in view.materials:
            aggregated[action_key]['evidence'].add(
                f'Material #{material.object_id}: {material.total if material.total is not None else "unknown"} {material.unit or "units"}'
                + (' (alternative)' if material.alternative else ''))
    for rule, target_id in evaluate_advice_rules(campaign, snapshot=snapshot, index=index):
        slug = index.type_slug(target_id)
        category = 'avenger' if slug == 'facility' else 'research' if slug in ('research_project', 'autopsy_project', 'technology') else 'engineering'
        key = f'{category}:pursue:{target_id}'
        if key not in aggregated or aggregated[key]['readiness'] not in ('ready', 'actionable'):
            continue
        aggregated[key]['advice'].add((rule.evidence_category, f'{rule.action}: {rule.rationale}', rule.provenance, rule.rule_id, rule.version))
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
        fingerprint = _fingerprint({"campaign_id": campaign.id, "key": key, "goals": goals, "goal_ids": sorted(entry["goal_ids"]), "priority": entry["priority"], "readiness": readiness,
                                    "blockers": sorted(entry["blockers"]), "unknowns": sorted(entry["unknowns"]),
                                    "sources": sorted(entry["sources"]), "alternatives": sorted(entry["alternatives"]),
                                    "ruleset": snapshot.ruleset, "enabled_sources": snapshot.sources,
                                    "evidence": sorted(entry["evidence"]), "effects": sorted(entry["effects"]),
                                    "advice": sorted(entry["advice"])})
        row = feedback.get(key)
        disposition = row.disposition if row and row.fingerprint == fingerprint else None
        if disposition in ("dismissed", "deferred") and not include_dismissed:
            continue
        result.append(Candidate(campaign.id, key, entry["category"], entry["target_id"], entry["label"], readiness, goals,
            tuple(sorted(entry["goal_ids"])), tuple(Evidence("fact", text, "campaign and catalog") for text in sorted(entry["evidence"])),
            tuple(Evidence('catalog_requirement', text, 'effective catalog and enabled sources') for text in sorted(entry['evidence']) if text.startswith(('Requirement for ', 'Requirements for ', 'Alternative for '))),
            tuple(sorted(entry["alternatives"])),  tuple(sorted(entry["unknowns"])), tuple(sorted(entry["blockers"])), tuple(sorted(entry["sources"])),
            " ".join(sorted(entry["effects"])), score, ranking, fingerprint, disposition, row.reason if disposition else None,
            tuple(Evidence(category, f'{rule_id} v{version}: {rationale}', provenance)
                  for category, rationale, provenance, rule_id, version in sorted(entry['advice']))))
    return tuple(sorted(result, key=lambda item: (-item.score, item.action_key)))


def restore_feedback(campaign, action_key):
    row = StrategyFeedback.query.filter_by(campaign_id=campaign.id, action_key=action_key).first()
    if row is None:
        raise StrategyError("Recommendation feedback not found for this campaign.")
    db.session.delete(row)
    db.session.commit()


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
