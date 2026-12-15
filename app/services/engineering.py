from __future__ import annotations

from dataclasses import dataclass

from app.extensions import db
from app.models import (
    CampaignAvengerCell,
    CatalogObject,
    CatalogRelationship,
    CatalogRelationshipType,
    EngineeringExpenditure,
    EngineeringOutcome,
    EngineeringWorkOrder,
)
from app.models.base import utc_now_iso
from app.services.dependency_index import DependencyIndex

WORK_TYPES = {
    "manufacturing": ("weapon", "armor", "ammo", "grenade", "utility_item", "weapon_upgrade", "armor_modification"),
    "proving_ground": ("proving_ground_project",),
    "facility_construction": ("facility",),
    "facility_upgrade": ("facility_upgrade",),
    "excavation": ("avenger_room_state",),
}
PROGRESS = ("planned", "in_progress", "completed", "cancelled")


class EngineeringError(ValueError):
    pass


@dataclass(frozen=True)
class MaterialRequirement:
    object_id: int
    name: str
    amount: float | None
    unit: str | None
    total: float | None
    alternative: bool = False


@dataclass(frozen=True)
class EngineeringEvaluation:
    readiness: str
    requirements: tuple
    blockers: tuple[str, ...]
    unknown: tuple[str, ...]
    materials: tuple[MaterialRequirement, ...]
    production_semantics: dict
    possible_outputs: tuple
    progress: str


@dataclass(frozen=True)
class CompletionRecord:
    work_order_id: int
    campaign_id: int
    target_object_id: int
    work_type: str
    quantity_completed: int
    completed_at: str | None
    outputs: tuple[tuple[int, int], ...]
    cell_id: int | None


def list_orders(campaign, *, target_object_id=None):
    query = EngineeringWorkOrder.query.filter_by(campaign_id=campaign.id)
    if target_object_id is not None:
        index = DependencyIndex(campaign)
        winner = index.winner_of(target_object_id)
        return [order for order in query.order_by(EngineeringWorkOrder.sort_order, EngineeringWorkOrder.id).all()
                if order.target_object_id == target_object_id or (winner is not None and index.winner_of(order.target_object_id) == winner)]
    return query.order_by(EngineeringWorkOrder.sort_order, EngineeringWorkOrder.id).all()


def get_order(campaign, order_id):
    return EngineeringWorkOrder.query.filter_by(campaign_id=campaign.id, id=order_id).first()


def completed_project_ids(campaign):
    result = set()
    for order in EngineeringWorkOrder.query.filter_by(campaign_id=campaign.id, progress="completed").all():
        if order.work_type == "proving_ground":
            result.add(order.target_object_id)
        elif order.work_type == "facility_upgrade":
            cell = db.session.get(CampaignAvengerCell, order.cell_id)
            if (cell is not None and cell.campaign_id == campaign.id and cell.build_state == "built"
                    and cell.facility_object_id == order.facility_object_id):
                result.add(order.target_object_id)
    return result


def facility_upgrade_orders(campaign, cell_id):
    cell = _cell(campaign, cell_id)
    return [order for order in list_orders(campaign) if order.work_type == "facility_upgrade"
            and order.cell_id == cell.id and order.facility_object_id == cell.facility_object_id]


def completion_records(campaign):
    return tuple(CompletionRecord(order.id, campaign.id, order.target_object_id, order.work_type,
                                  order.quantity_completed, order.completed_at,
                                  tuple((outcome.catalog_object_id, outcome.quantity) for outcome in order.outputs), order.cell_id)
                 for order in list_orders(campaign) if order.progress == "completed")


def _cell(campaign, cell_id):
    cell = db.session.get(CampaignAvengerCell, cell_id) if cell_id is not None else None
    if cell is None or cell.campaign_id != campaign.id:
        raise EngineeringError("Choose an Avenger cell belonging to this campaign.")
    return cell


def _target(campaign, work_type, object_id, *, allow_missing=False):
    index = DependencyIndex(campaign)
    winner = index.winner_of(object_id)
    if work_type not in WORK_TYPES:
        raise EngineeringError("Unknown engineering work type.")
    if winner is None:
        obj = db.session.get(CatalogObject, object_id) if object_id is not None else None
        if not allow_missing or obj is None or obj.is_retired or work_type not in ("manufacturing", "proving_ground"):
            raise EngineeringError("The target is not available in this campaign's content sources.")
        from app.services.effective_catalog import _object_to_dict

        winner = obj.id
        slug = index.type_slug(winner)
        attrs = _object_to_dict(obj).get("attributes") or {}
    else:
        slug = index.type_slug(winner)
        attrs = index.effective[winner].get("attributes") or {}
    if slug not in WORK_TYPES[work_type] and not (work_type == "manufacturing" and attrs.get("manufacturable") is True):
        raise EngineeringError("This catalog object is not valid for that work type.")
    return index, winner, attrs


def _semantics(attrs):
    return {key: attrs.get(key) for key in ("production_scope", "repeatable", "production_mode", "duration", "cost_basis", "output_mode")}


def _validate_cell(index, campaign, work_type, cell_id, winner):
    if work_type not in ("facility_construction", "facility_upgrade", "excavation"):
        if cell_id is not None:
            raise EngineeringError("This work type cannot target an Avenger cell.")
        return None
    cell = _cell(campaign, cell_id)
    if work_type == "facility_construction":
        if cell.facility_object_id is None or index.winner_of(cell.facility_object_id) != winner:
            raise EngineeringError("Assign this facility to the cell in the Avenger planner first.")
    elif work_type == "excavation":
        attrs = index.effective[winner].get("attributes") or {}
        if attrs.get("is_default_empty") is not True:
            raise EngineeringError("The target must be a catalog room state explicitly marked as the cleared default.")
        if cell.facility_object_id is not None:
            raise EngineeringError("Excavation requires an unoccupied room.")
    elif work_type == "facility_upgrade":
        if cell.facility_object_id is None or cell.build_state != "built":
            raise EngineeringError("Facility upgrades require a built facility.")
        compatible = index.effective[winner].get("attributes", {}).get("facility_template_keys")
        facility = index.effective.get(index.winner_of(cell.facility_object_id))
        if not isinstance(compatible, list) or not facility or facility.get("template_key") not in compatible:
            raise EngineeringError("The catalog does not confirm that this upgrade applies to the facility.")
    return cell


def create_order(campaign, *, work_type, target_object_id, quantity=1, cell_id=None, priority=0, notes=None, allow_missing=False):
    index, winner, attrs = _target(campaign, work_type, target_object_id, allow_missing=allow_missing)
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise EngineeringError("Priority must be an integer.")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        raise EngineeringError("Quantity must be a positive integer.")
    if quantity != 1 and (work_type in ("facility_construction", "facility_upgrade", "excavation") or attrs.get("repeatable") is False or attrs.get("production_scope") == "squad_wide"):
        raise EngineeringError("This activity permits only one unit per order.")
    cell = _validate_cell(index, campaign, work_type, cell_id, winner)
    for existing in list_orders(campaign):
        if existing.work_type != work_type or existing.progress == "cancelled":
            continue
        same_target = existing.target_object_id == winner or index.winner_of(existing.target_object_id) == winner
        same_cell = existing.cell_id == cell_id
        if work_type == "facility_construction" and same_cell and existing.progress != "completed":
            raise EngineeringError("An active construction order already exists for this cell.")
        if ((attrs.get("repeatable") is False or attrs.get("production_scope") == "squad_wide")
                and same_target and (work_type not in ("facility_construction", "facility_upgrade") or same_cell)):
            raise EngineeringError("A non-repeatable activity is already recorded.")
    order = EngineeringWorkOrder(campaign_id=campaign.id, work_type=work_type, target_object_id=winner,
                                 cell_id=cell_id, facility_object_id=cell.facility_object_id if cell and work_type == "facility_upgrade" else None,
                                 quantity_requested=quantity, quantity_completed=0,
                                 progress="planned", priority=priority,
                                 sort_order=max((row.sort_order for row in list_orders(campaign)), default=-1) + 1,
                                 notes=(notes or "").strip() or None)
    db.session.add(order)
    db.session.commit()
    return order


def update_order(campaign, order, *, priority=None, sort_order=None, notes=None, quantity=None):
    _own(campaign, order)
    if order.progress in ("completed", "cancelled"):
        raise EngineeringError("Completed or cancelled work is immutable.")
    if priority is not None and (not isinstance(priority, int) or isinstance(priority, bool)):
        raise EngineeringError("Priority must be an integer.")
    if sort_order is not None and (not isinstance(sort_order, int) or isinstance(sort_order, bool) or sort_order < 0):
        raise EngineeringError("Order must be a non-negative integer.")
    if quantity is not None:
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1 or quantity < order.quantity_completed:
            raise EngineeringError("Requested quantity must be positive and at least the completed quantity.")
        if order.progress != "planned" and quantity != order.quantity_requested:
            raise EngineeringError("Change quantity only while work is planned.")
        if quantity > 1:
            _, _, attrs = _target(campaign, order.work_type, order.target_object_id)
            if order.work_type in ("facility_construction", "facility_upgrade", "excavation") or attrs.get("repeatable") is False or attrs.get("production_scope") == "squad_wide":
                raise EngineeringError("This activity permits only one unit per order.")
    if priority is not None:
        order.priority = priority
    if sort_order is not None:
        order.sort_order = sort_order
    if quantity is not None:
        order.quantity_requested = quantity
    order.notes = (notes or "").strip() or None
    db.session.commit()
    return order


def move_order(campaign, order, offset):
    _own(campaign, order)
    if offset not in (-1, 1):
        raise EngineeringError("Invalid order direction.")
    rows = list_orders(campaign)
    position = next((number for number, row in enumerate(rows) if row.id == order.id), None)
    if position is None:
        raise EngineeringError("Work order no longer exists.")
    destination = max(0, min(len(rows) - 1, position + offset))
    rows.insert(destination, rows.pop(position))
    for number, row in enumerate(rows):
        row.sort_order = number
    db.session.commit()


def _own(campaign, order):
    if order.campaign_id != campaign.id:
        raise EngineeringError("That work order belongs to a different campaign.")


def delete_order(campaign, order):
    _own(campaign, order)
    if order.progress == "completed" or evaluate_order(campaign, order).progress == "completed" or order.outputs or order.expenditures:
        raise EngineeringError("Completed work and recorded outcomes cannot be deleted.")
    db.session.delete(order)
    db.session.commit()


def _resource_requirements(index, winner, quantity, attrs, *, roots=None):
    from app.domain.requirements import RequirementGroup

    result = []
    pending = [(root, False) for root in (roots if roots is not None else index.roots_for(winner))]
    while pending:
        node, alternative = pending.pop()
        if isinstance(node, RequirementGroup):
            pending.extend((member, alternative or (node.logic == "OR" and len(node.members) > 1))
                           for member in reversed(node.members))
            continue
        if node.kind != "requires_resource":
            continue
        total = node.amount if quantity == 1 else node.amount * quantity if node.amount is not None and attrs.get("cost_basis") == "per_unit" else None
        result.append(MaterialRequirement(node.object_id, node.name, node.amount, node.unit, total, alternative))
    return tuple(result)


def _outputs(index, winner):
    types = {row.id for row in CatalogRelationshipType.query.filter_by(slug="produced_by").all()}
    edges = CatalogRelationship.query.filter(CatalogRelationship.relationship_type_id.in_(types),
            CatalogRelationship.source_object_id.in_(index.members_by_winner.get(winner, {winner})),
            CatalogRelationship.source_pack_id.in_(index.enabled_source_ids)).all()
    return tuple((edge.target_object_id, edge.amount) for edge in edges if index.winner_of(edge.target_object_id) is not None)


def evaluate_catalog_readiness(index, object_id, *, balances=None):
    from app.services.planning import _object_evaluation

    return _object_evaluation(index, object_id, balances=balances)


def evaluate_order(campaign, order, *, index=None, balances=None, readiness_cache=None, outputs_cache=None):
    _own(campaign, order)
    index = index or DependencyIndex(campaign, include_missing_requirements=True)
    if index.campaign.id != campaign.id:
        raise EngineeringError("Dependency index belongs to a different campaign.")
    winner = index.winner_of(order.target_object_id)
    if winner is None:
        obj = db.session.get(CatalogObject, order.target_object_id)
        from app.models import ContentSource
        from app.services.effective_catalog import _object_to_dict

        source = db.session.get(ContentSource, obj.source_id) if obj else None
        name = obj.name if obj else 'target'
        attrs = _object_to_dict(obj).get('attributes', {}) if obj else {}
        roots = index.missing_object_roots(obj.id) if obj else []
        materials = _resource_requirements(index, order.target_object_id, order.quantity_requested, attrs, roots=roots)
        return EngineeringEvaluation("missing_content", tuple(roots), (f"Missing content for {name}: {source.name if source else 'unknown source'}",), ("Resource availability is unverified",), materials, _semantics(attrs), (), order.progress)
    attrs = index.effective[winner].get("attributes") or {}
    roots = index.roots_for(winner)
    facts = index.facts()
    satisfied = {object_id for object_id, fact in facts.items() if fact.recorded == "completed" or fact.override_satisfied}
    from app.services import inventory

    readiness_cache = readiness_cache if readiness_cache is not None else {}
    if winner not in readiness_cache:
        readiness_cache[winner] = evaluate_catalog_readiness(index, winner, balances=balances)
    status, explained, _ = readiness_cache[winner]
    materials = _resource_requirements(index, winner, order.quantity_requested, attrs)
    affordability = inventory.evaluate_requirements_for_inventory(campaign, roots, quantity=order.quantity_requested, cost_basis=attrs.get('cost_basis'), satisfied_ids=satisfied, index=index, balances=balances)
    blockers = tuple(affordability.descriptions) if affordability.state in ('shortage', 'missing_content') else ()
    unknown = list(affordability.descriptions) if affordability.state == 'unknown' else []
    if status == 'blocked' and affordability.state == 'satisfied':
        blockers += tuple(reason for reason in explained if 'not tracked' not in reason and reason != 'Ownership or engineering is not tracked')
    if attrs.get("cost_known") is not True or any(item.amount is None or item.total is None for item in materials):
        unknown.append("Resource cost is unknown or incomplete")
    if order.cell_id is not None:
        cell = _cell(campaign, order.cell_id)
        if order.work_type == "facility_construction":
            matches = cell.facility_object_id is not None and index.winner_of(cell.facility_object_id) == winner
            progress = {"planned": "planned", "constructing": "in_progress", "built": "completed"}.get(cell.build_state, "planned") if matches and order.progress != "cancelled" else order.progress
            if not matches:
                blockers += ("The target facility is no longer assigned to this cell",)
            if cell.room_state_object_id is None:
                unknown.append("Room state is not configured")
            else:
                room_winner = index.winner_of(cell.room_state_object_id)
                room = index.effective.get(room_winner) if room_winner is not None else None
                room_attrs = (room or {}).get("attributes") or {}
                if room is None:
                    blockers += ("Room state content is unavailable",)
                elif room_attrs.get("blocks_construction") is True:
                    blockers += (f"Clear {room['name']} before construction",)
                elif room_attrs.get("blocks_construction") is not False:
                    unknown.append("Room construction compatibility is not recorded")
        else:
            progress = order.progress
            if order.work_type == "facility_upgrade":
                try:
                    if cell.facility_object_id != order.facility_object_id:
                        raise EngineeringError("The original facility is no longer assigned to this cell.")
                    _validate_cell(index, campaign, order.work_type, cell.id, winner)
                except EngineeringError as error:
                    blockers += (str(error),)
    else:
        progress = order.progress
    invalid_upgrade = order.work_type == "facility_upgrade" and order.target_object_id not in completed_project_ids(campaign)
    readiness = ("blocked" if progress == "completed" and invalid_upgrade else "satisfied" if progress == "completed" else
                 "unknown" if progress in ("cancelled", "in_progress") else "missing_content" if status == "missing_content" else
                 "blocked" if blockers else "unknown" if unknown else "ready")
    outputs_cache = outputs_cache if outputs_cache is not None else {}
    if winner not in outputs_cache:
        outputs_cache[winner] = _outputs(index, winner)
    return EngineeringEvaluation(readiness, tuple(roots), blockers, tuple(unknown), materials, _semantics(attrs), outputs_cache[winner], progress)


def set_progress(campaign, order, progress, *, quantity_completed=None):
    _own(campaign, order)
    if progress not in PROGRESS:
        raise EngineeringError("Invalid work progress.")
    if order.progress in ("completed", "cancelled"):
        if progress != order.progress or (quantity_completed is not None and quantity_completed != order.quantity_completed):
            raise EngineeringError("Completed or cancelled work cannot be changed.")
        return
    if progress in ("in_progress", "completed") and order.work_type == "facility_upgrade":
        index, winner, _ = _target(campaign, order.work_type, order.target_object_id)
        cell = _validate_cell(index, campaign, order.work_type, order.cell_id, winner)
        if cell.facility_object_id != order.facility_object_id:
            raise EngineeringError("The original facility is no longer assigned to this cell.")
    if order.work_type == "facility_construction" and progress == "cancelled":
        cell = _cell(campaign, order.cell_id)
        index = DependencyIndex(campaign)
        target = index.winner_of(order.target_object_id)
        if target is not None and cell.facility_object_id and index.winner_of(cell.facility_object_id) == target and cell.build_state == "built":
            raise EngineeringError("The facility is already built; record completion instead.")
    if progress == "planned" and order.progress == "in_progress":
        raise EngineeringError("In-progress work cannot be moved back to planned.")
    quantity = order.quantity_requested if progress == "completed" and quantity_completed is None else (order.quantity_completed if quantity_completed is None else quantity_completed)
    if not isinstance(quantity, int) or isinstance(quantity, bool) or not 0 <= quantity <= order.quantity_requested:
        raise EngineeringError("Completed quantity must be between zero and the requested quantity.")
    if progress == "completed" and quantity != order.quantity_requested:
        raise EngineeringError("Complete the requested quantity before completing the order.")
    if quantity < order.quantity_completed:
        raise EngineeringError("Completed quantity cannot decrease.")
    if progress == "planned" and quantity != 0:
        raise EngineeringError("Planned work cannot have completed units.")
    if order.work_type == "facility_construction" and progress in ("planned", "in_progress", "completed"):
        from app.services import avenger
        cell = _cell(campaign, order.cell_id)
        index, winner, _ = _target(campaign, order.work_type, order.target_object_id)
        _validate_cell(index, campaign, order.work_type, cell.id, winner)
        states = {"planned": "planned", "in_progress": "constructing", "completed": "built"}
        if cell.build_state == "built" and progress != "completed":
            raise EngineeringError("The facility is already built; record completion instead.")
        avenger.set_build_state(campaign, cell.coordinate, states[progress], commit=False)
    if order.work_type == "excavation" and progress == "completed":
        from app.services import avenger
        cell = _cell(campaign, order.cell_id)
        index, winner, _ = _target(campaign, order.work_type, order.target_object_id)
        _validate_cell(index, campaign, order.work_type, cell.id, winner)
        avenger.set_room_state(campaign, cell.coordinate, winner, commit=False)
    order.progress = progress
    order.quantity_completed = quantity
    if progress in ("in_progress", "completed") and not order.started_at:
        order.started_at = utc_now_iso()
    if progress == "completed" and not order.completed_at:
        order.completed_at = utc_now_iso()
    db.session.commit()


def record_outcome(campaign, order, *, object_id, quantity, notes=None, request_key=None):
    from app.services import inventory

    _own(campaign, order)
    if order.progress != "completed":
        raise EngineeringError("Record outcomes after work is completed.")
    if db.session.get(CatalogObject, object_id) is None or not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        raise EngineeringError("Choose a valid outcome and positive quantity.")
    try:
        inventory._lock()
        if request_key is not None and (not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 200):
            raise EngineeringError("Invalid request key.")
        existing = EngineeringOutcome.query.filter_by(request_key=request_key).first() if request_key else None
        if existing:
            if (existing.work_order_id, existing.catalog_object_id, existing.quantity) != (order.id, object_id, quantity):
                raise EngineeringError("Request key was already used for another outcome.")
            db.session.commit()
            return existing
        outcome = EngineeringOutcome(work_order_id=order.id, catalog_object_id=object_id, quantity=quantity, notes=(notes or "").strip() or None, request_key=request_key)
        db.session.add(outcome)
        db.session.flush()
        obj = db.session.get(CatalogObject, object_id)
        from app.domain.attributes import parse_attributes_json

        attrs = parse_attributes_json(obj.attributes or "{}")
        if inventory.balance(campaign, object_id).ownership_model == "squad_wide" or attrs.get("production_scope") == "squad_wide":
            inventory._review_locked(campaign, f"outcome:{outcome.id}", "clarification", notes="Squad-wide entitlement is not individual stock.", commit=False)
        else:
            inventory._review_locked(campaign, f"outcome:{outcome.id}", "apply", commit=False)
        db.session.commit()
        return outcome
    except Exception:
        db.session.rollback()
        raise


def record_expenditure(campaign, order, *, object_id, amount, unit=None, request_key=None):
    from app.services import inventory

    _own(campaign, order)
    if db.session.get(CatalogObject, object_id) is None:
        raise EngineeringError("Choose a valid material.")
    try:
        amount_micros = inventory._micros(amount, discrete=(unit or "item") == "item")
    except inventory.InventoryError as error:
        raise EngineeringError(str(error)) from error
    if amount_micros <= 0:
        raise EngineeringError("Actual expenditure must be positive.")
    try:
        inventory._lock()
        if request_key is not None and (not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 200):
            raise EngineeringError("Invalid request key.")
        existing = EngineeringExpenditure.query.filter_by(request_key=request_key).first() if request_key else None
        if existing:
            if (existing.work_order_id, existing.catalog_object_id, inventory._micros(existing.amount_decimal if existing.amount_decimal is not None else str(existing.amount)), existing.unit) != (order.id, object_id, amount_micros, unit):
                raise EngineeringError("Request key was already used for another expenditure.")
            db.session.commit()
            return existing
        from decimal import Decimal

        precise_amount = str(Decimal(amount_micros) / inventory.SCALE)
        expenditure = EngineeringExpenditure(work_order_id=order.id, catalog_object_id=object_id, amount=float(precise_amount), amount_decimal=precise_amount, unit=unit, request_key=request_key)
        db.session.add(expenditure)
        db.session.flush()
        inventory._review_locked(campaign, f"expenditure:{expenditure.id}", "apply", unit=unit, commit=False)
        db.session.commit()
        return expenditure
    except Exception:
        db.session.rollback()
        raise
