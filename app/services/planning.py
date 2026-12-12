from dataclasses import dataclass, replace

from app.domain.dependency_graph import ObjectFacts, build_dependency_graph
from app.domain.requirements import (
    RequirementGroup,
    RequirementLeaf,
    iter_leaves,
)
from app.extensions import db
from app.models import (
    CampaignBuild,
    CampaignPlan,
    CampaignPlanItem,
    CampaignSoldier,
    CampaignSoldierBuild,
    CatalogObject,
    ContentSource,
)
from app.services import builds
from app.services.dependency_index import DependencyIndex

PRIORITIES = {"low": 0, "normal": 1, "high": 2, "critical": 3}
INTENT_STATES = ("planned", "in_progress", "completed", "cancelled")
PLAN_STATES = ("active", "completed", "cancelled")


class PlanningError(ValueError):
    pass


def _text(value):
    return (value or "").strip() or None


def save_plan(campaign, plan=None, *, name, description=None, priority="normal", status="active", target_date=None, notes=None):
    name = _text(name)
    if not name or len(name) > 200:
        raise PlanningError("Enter a plan name of at most 200 characters.")
    if priority not in PRIORITIES or status not in PLAN_STATES:
        raise PlanningError("Invalid plan priority or status.")
    if plan is None:
        plan = CampaignPlan(campaign_id=campaign.id, name=name)
        db.session.add(plan)
    elif plan.campaign_id != campaign.id:
        raise PlanningError("That plan belongs to a different campaign.")
    plan.name, plan.description, plan.priority, plan.status = name, _text(description), priority, status
    plan.target_date, plan.notes = _text(target_date), _text(notes)
    db.session.commit()
    return plan


def add_item(campaign, plan, *, target_type, object_id=None, build_id=None, soldier_id=None, description=None, priority="normal", notes=None):
    if plan.campaign_id != campaign.id:
        raise PlanningError("That plan belongs to a different campaign.")
    if priority not in PRIORITIES or target_type not in ("manual", "catalog", "build", "soldier"):
        raise PlanningError("Invalid objective type or priority.")
    obj = db.session.get(CatalogObject, object_id) if object_id else None
    build = db.session.get(CampaignBuild, build_id) if build_id else None
    soldier = db.session.get(CampaignSoldier, soldier_id) if soldier_id else None
    if target_type == "catalog" and obj is None:
        raise PlanningError("Select a valid catalog object.")
    if target_type == "build" and build is None:
        raise PlanningError("Select a valid build template.")
    if target_type == "soldier" and (soldier is None or soldier.campaign_id != campaign.id):
        raise PlanningError("Select a soldier from this campaign.")
    if target_type == "soldier" and build_id and build is None:
        raise PlanningError("Select a valid build template.")
    if target_type == "manual" and not _text(description):
        raise PlanningError("Describe the manual objective.")
    item = CampaignPlanItem(campaign_id=campaign.id, plan_id=plan.id, target_type=target_type,
        catalog_object_id=obj.id if target_type == "catalog" else None,
        build_template_id=build.id if target_type in ("build", "soldier") and build else None,
        soldier_id=soldier.id if target_type == "soldier" else None,
        action_hint=_text(description), rationale=_text(notes), priority=PRIORITIES[priority],
        sort_order=max((row.sort_order for row in plan.items), default=-1) + 1,
        intent_state="planned", cached_status="unknown")
    db.session.add(item)
    db.session.commit()
    return item


def update_item(campaign, item, *, intent_state, priority, notes=None, description=None):
    if item.campaign_id != campaign.id or item.plan.campaign_id != campaign.id:
        raise PlanningError("That objective belongs to a different campaign.")
    if intent_state not in INTENT_STATES or priority not in PRIORITIES:
        raise PlanningError("Invalid objective state or priority.")
    if item.target_type == "manual" and not _text(description):
        raise PlanningError("Describe the manual objective.")
    item.intent_state, item.priority = intent_state, PRIORITIES[priority]
    item.action_hint, item.rationale = _text(description), _text(notes)
    db.session.commit()


def move_item(campaign, item, offset):
    if item.campaign_id != campaign.id or item.plan.campaign_id != campaign.id:
        raise PlanningError("That objective belongs to a different campaign.")
    ordered = sorted((row for row in item.plan.items if row.campaign_id == campaign.id), key=lambda row: (row.sort_order, row.id))
    position = ordered.index(item)
    destination = max(0, min(len(ordered) - 1, position + offset))
    ordered.insert(destination, ordered.pop(position))
    for position, row in enumerate(ordered):
        row.sort_order = position
    db.session.commit()


@dataclass(frozen=True)
class Evaluation:
    item: CampaignPlanItem
    label: str
    readiness: str
    blockers: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    object_ids: tuple[int, ...] = ()


def _strict_requirement(node):
    if isinstance(node, RequirementLeaf):
        return replace(node, gating=True)
    return RequirementGroup(logic=node.logic, members=tuple(_strict_requirement(member) for member in node.members))


def requirement_graph(campaign, object_id, *, index=None):
    index = index or DependencyIndex(campaign, include_missing_requirements=True)
    if index.campaign.id != campaign.id:
        raise PlanningError("Dependency index belongs to a different campaign.")
    obj = db.session.get(CatalogObject, object_id)
    if obj is None:
        raise PlanningError("That catalog object no longer exists.")
    winner = index.winner_of(object_id)
    target = winner if winner is not None else object_id
    facts = {key: replace(value, derived=False, gating=True) for key, value in index.facts().items()}
    original_requirements = dict(index.requirement_map())
    pending = [target]
    visited = set()
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        if current not in facts:
            missing = db.session.get(CatalogObject, current)
            facts[current] = ObjectFacts(object_id=current, name=missing.name if missing else f"Unknown object #{current}",
                                         type_slug=index.type_slug(current), derived=False, gating=True)
            original_requirements[current] = index.missing_object_roots(current)
        for root in original_requirements.get(current, ()):
            pending.extend(leaf.object_id for leaf in iter_leaves(root) if leaf.object_id not in visited)
    requirements = {key: [_strict_requirement(root) for root in roots] for key, roots in original_requirements.items()}
    return index, build_dependency_graph(target, facts, requirements)


def _object_evaluation(index, object_id, *, balances=None):
    obj = db.session.get(CatalogObject, object_id)
    if obj is None:
        return "missing_content", [f"Broken catalog reference #{object_id}"], []
    winner = index.winner_of(object_id)
    if winner is None:
        source = db.session.get(ContentSource, obj.source_id)
        return "missing_content", [f"{obj.name}: requires {source.name if source else 'missing source'}"], []
    facts = index.facts()
    strict_facts = {key: replace(fact, derived=False, gating=True) for key, fact in facts.items()}
    strict_map = {key: [_strict_requirement(root) for root in roots] for key, roots in index.requirement_map().items()}
    graph = build_dependency_graph(winner, strict_facts, strict_map)
    recorded = {key for key, fact in facts.items() if fact.recorded == "completed"}
    explicit = recorded | {key for key, fact in facts.items() if fact.override_satisfied}
    requirements = index.roots_for(winner)
    from app.services import inventory

    balances = balances if balances is not None else {}
    stock = inventory.evaluate_requirements_for_inventory(index.campaign, requirements, satisfied_ids=explicit, index=index, balances=balances)
    missing = list(stock.descriptions) if stock.state in ('shortage', 'missing_content') else []
    unknown = list(stock.descriptions) if stock.state == 'unknown' else []
    pending = [(winner, False)]
    visited = set()
    seen = set()
    mandatory_seen = set()
    while pending:
        dependent, optional = pending.pop()
        if (dependent, optional) in seen or dependent in explicit:
            continue
        seen.add((dependent, optional))
        visited.add(dependent)
        if not optional:
            mandatory_seen.add(dependent)
        nodes = [(root, optional) for root in index.roots_for(dependent)]
        while nodes:
            node, branch_optional = nodes.pop()
            node_result = inventory.evaluate_requirements_for_inventory(index.campaign, [node], satisfied_ids=explicit, index=index, balances=balances)
            if node_result.state == 'satisfied':
                continue
            if isinstance(node, RequirementGroup):
                nodes.extend((child, branch_optional or (node.logic == "OR" and len(node.members) > 1))
                             for child in reversed(node.members))
                continue
            if node.kind in ('requires_resource', 'requires_item', 'requires_inventory', 'requires_owned') or not node.gating:
                continue
            resolved = index.winner_of(node.object_id)
            if resolved is not None:
                pending.append((resolved, branch_optional))
            else:
                missing_obj = db.session.get(CatalogObject, node.object_id)
                source = db.session.get(ContentSource, missing_obj.source_id) if missing_obj else None
                missing.append(f"{node.name}: requires {source.name if source else 'unavailable content'}" + (" (alternative)" if branch_optional else ""))
    if any(set(cycle) <= mandatory_seen for cycle in graph.cycles):
        missing.append("Cyclic requirements require manual review")
    actions = []
    for candidate in graph.analysis.actionable_ids:
        if candidate not in facts or candidate not in visited:
            continue
        fact = facts[candidate]
        candidate_roots = index.roots_for(candidate)
        candidate_stock = inventory.evaluate_requirements_for_inventory(index.campaign, candidate_roots, satisfied_ids=explicit, index=index, balances=balances)
        if (fact.type_slug in ("research_project", "autopsy_project", "technology", "facility")
                and fact.recorded != "in_progress" and candidate_stock.state == 'satisfied'):
            actions.append(fact.name)
        elif candidate in mandatory_seen and candidate != winner and candidate_stock.state == 'unknown':
            unknown.extend(candidate_stock.descriptions)
        elif candidate in mandatory_seen and candidate != winner and candidate_stock.state in ('shortage', 'missing_content'):
            missing.extend(candidate_stock.descriptions)
    if winner in recorded:
        return "satisfied", [], []
    if missing:
        has_missing_source = any(': requires ' in reason and ', available ' not in reason and ', owned ' not in reason and not reason.endswith(' (alternative)') for reason in missing)
        status = "missing_content" if stock.state == 'missing_content' or has_missing_source else "blocked"
        return status, list(dict.fromkeys(missing + unknown)), list(dict.fromkeys(actions))
    if unknown or facts[winner].type_slug not in ("research_project", "autopsy_project", "technology", "facility"):
        return "unknown", list(dict.fromkeys(unknown or ["Ownership or engineering is not tracked"])), actions
    if facts[winner].recorded == "in_progress":
        return "unknown", ["This objective is already in progress."], []
    return "ready", [], [facts[winner].name]


def evaluate_item(campaign, item, *, index=None):
    if item.campaign_id != campaign.id or item.plan.campaign_id != campaign.id:
        raise PlanningError("That objective belongs to a different campaign.")
    dependency_blocker = None
    if item.depends_on_plan_item_id:
        dependency = db.session.get(CampaignPlanItem, item.depends_on_plan_item_id)
        if dependency is None or dependency.campaign_id != campaign.id or dependency.plan_id != item.plan_id:
            dependency_blocker = "Manual dependency is unavailable"
        elif dependency.intent_state != "completed":
            dependency_blocker = f"Complete earlier objective: {dependency.action_hint or dependency.id}"
    result = _evaluate_target(campaign, item, index=index)
    if dependency_blocker:
        return replace(result, readiness="blocked", blockers=(dependency_blocker, *result.blockers), actions=())
    return result


def _evaluate_target(campaign, item, *, index=None):
    if item.target_type == "manual":
        return Evaluation(item, item.action_hint or "Manual objective", "unknown")
    index = index or DependencyIndex(campaign, include_missing_requirements=True)
    ids = []
    label = item.action_hint
    warnings = []
    if item.target_type == "catalog":
        obj = db.session.get(CatalogObject, item.catalog_object_id)
        label = label or (obj.name if obj else "Missing catalog object")
        ids = [item.catalog_object_id] if item.catalog_object_id else []
    else:
        build = db.session.get(CampaignBuild, item.build_template_id) if item.build_template_id else None
        soldier = db.session.get(CampaignSoldier, item.soldier_id) if item.soldier_id else None
        if item.target_type == "soldier" and (soldier is None or soldier.campaign_id != campaign.id):
            return Evaluation(item, label or "Missing soldier", "missing_content", ("Soldier is unavailable",))
        if build:
            label = label or (f"Equip {soldier.name} with {build.name}" if soldier else build.name)
            ids = [build.base_object_id, *(slot.attached_object_id for slot in build.slots)]
            availability = builds.template_availability(build, campaign)
            warnings.extend(availability.invalid_objects)
            assigned = bool(soldier and CampaignSoldierBuild.query.filter_by(campaign_id=campaign.id, soldier_id=soldier.id, build_id=build.id).first())
        elif item.build_template_id:
            return Evaluation(item, label or "Missing template", "missing_content", ("Build template is unavailable",))
        else:
            return Evaluation(item, label or (soldier.name if soldier else "Soldier objective"), "unknown")
    evaluations = [_object_evaluation(index, object_id) for object_id in ids]
    if item.target_type == "soldier" and assigned and availability.available:
        from collections import Counter

        from app.services import inventory

        required = Counter(index.winner_of(object_id) or object_id for object_id in ids)
        actual = Counter()
        for allocation in inventory.list_allocations(campaign, soldier_id=soldier.id):
            actual[index.winner_of(allocation.catalog_object_id) or allocation.catalog_object_id] += allocation.quantity_micros
        factual_blockers = [reason for result in evaluations if result[0] in ("blocked", "missing_content") for reason in result[1]]
        if not factual_blockers and all(actual[object_id] >= count * inventory.SCALE for object_id, count in required.items()):
            return Evaluation(item, label, "satisfied", object_ids=tuple(ids))
    order = ("missing_content", "blocked", "unknown", "ready", "satisfied")
    status = next((state for state in order if any(result[0] == state for result in evaluations)), "unknown")
    if warnings and status not in ("missing_content", "blocked"):
        status = "blocked"
    if item.target_type in ("build", "soldier") and status in ("ready", "satisfied"):
        status = "unknown"
        warnings.append("Equipment ownership or assignment is not tracked as complete.")
    reasons = tuple(dict.fromkeys(warnings + [reason for result in evaluations for reason in result[1]]))
    actions = tuple(dict.fromkeys(action for result in evaluations for action in result[2]))
    if item.target_type in ("build", "soldier") and all(result[0] == "satisfied" for result in evaluations):
        actions = ()
    return Evaluation(item, label, status, reasons, actions, tuple(ids))


def suggest_order(campaign, plan):
    if plan.campaign_id != campaign.id:
        raise PlanningError("That plan belongs to a different campaign.")
    ordered = sorted((item for item in plan.items if item.campaign_id == campaign.id), key=lambda item: (item.sort_order, item.id))
    index = DependencyIndex(campaign, include_missing_requirements=True)
    by_object = {}
    for item in ordered:
        winner = index.winner_of(item.catalog_object_id) if item.catalog_object_id else None
        if winner is not None:
            by_object.setdefault(winner, []).append(item.id)
    dependencies = {}
    alternatives = []
    facts = {key: replace(fact, derived=False, gating=True) for key, fact in index.facts().items()}
    graph_cache = {}
    for item in ordered:
        winner = index.winner_of(item.catalog_object_id) if item.catalog_object_id else None
        required = set()
        if winner is not None:
            if winner not in graph_cache:
                graph_cache[winner] = build_dependency_graph(winner, facts, index.requirement_map())
            graph = graph_cache[winner]
            required = {item_id for object_id in graph.analysis.mandatory_steps if object_id != winner for item_id in by_object.get(object_id, ())}
            for group in graph.analysis.alternatives:
                options = [index.facts()[object_id].name for object_id in group.member_ids if object_id in index.facts()]
                if options:
                    alternatives.append(" or ".join(options))
        if winner is not None and any(winner in cycle for cycle in graph.cycles):
            required.add(item.id)
        if item.depends_on_plan_item_id in {other.id for other in ordered}:
            required.add(item.depends_on_plan_item_id)
        dependencies[item.id] = required
    remaining = list(ordered)
    result = []
    while remaining:
        selected = next((item for item in remaining if dependencies[item.id] <= {row.id for row in result}), None)
        if selected is None:
            return ordered, tuple(alternatives + ["A dependency cycle prevents a complete suggested order."])
        remaining.remove(selected)
        result.append(selected)
    return result, tuple(dict.fromkeys(alternatives))


def apply_order(campaign, plan, ids):
    if plan.campaign_id != campaign.id:
        raise PlanningError("That plan belongs to a different campaign.")
    rows = {item.id: item for item in plan.items if item.campaign_id == campaign.id}
    if len(ids) != len(rows) or set(ids) != set(rows):
        raise PlanningError("The suggested order is outdated. Request it again.")
    suggested, alternatives = suggest_order(campaign, plan)
    if any(message.startswith("A dependency cycle") for message in alternatives):
        raise PlanningError("A dependency cycle prevents applying a prerequisite order.")
    if ids != [item.id for item in suggested]:
        raise PlanningError("The suggested order is outdated. Request it again.")
    for position, item_id in enumerate(ids):
        rows[item_id].sort_order = position
    db.session.commit()


def plan_views(campaign):
    index = DependencyIndex(campaign, include_missing_requirements=True)
    plans = CampaignPlan.query.filter_by(campaign_id=campaign.id).order_by(CampaignPlan.id).all()
    return [(plan, [evaluate_item(campaign, item, index=index) for item in sorted(plan.items, key=lambda row: (row.sort_order, row.id)) if item.campaign_id == campaign.id]) for plan in plans]
