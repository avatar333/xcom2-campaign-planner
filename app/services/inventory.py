from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import wraps

from sqlalchemy import event, func
from sqlalchemy.orm import Session

from app.extensions import db
from app.models import (
    CampaignSoldier,
    CatalogObject,
    EngineeringExpenditure,
    EngineeringOutcome,
    EngineeringWorkOrder,
    InventoryAllocation,
    InventoryEngineeringReview,
    InventoryTransaction,
)
from app.models.base import utc_now_iso
from app.services.dependency_index import DependencyIndex

SCALE = 1_000_000
MAX_AMOUNT = 9_000_000_000_000_000_000


@event.listens_for(Session, "before_flush")
def _protect_history(session, flush_context, instances):
    for row in session.dirty | session.deleted:
        if isinstance(row, InventoryTransaction):
            raise InventoryError("Inventory ledger entries are append-only.")


class InventoryError(ValueError):
    pass


@dataclass(frozen=True)
class Balance:
    known: bool
    total: Decimal | None
    allocated: Decimal | None
    available: Decimal | None
    unit: str | None
    missing_content: bool = False
    ownership_model: str = "unknown"


def _micros(value, *, discrete=False):
    if isinstance(value, (bool, float)):
        raise InventoryError("Use an integer or decimal string, not a floating-point number.")
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise InventoryError("Invalid quantity.") from None
    scaled = amount * SCALE
    if not amount.is_finite() or scaled != scaled.to_integral_value() or abs(scaled) > MAX_AMOUNT:
        raise InventoryError("Quantity must have at most six decimal places and fit the supported range.")
    if discrete and amount != amount.to_integral_value():
        raise InventoryError("Individual items require whole quantities.")
    return int(scaled)


def _lock():
    connection = db.session.connection()
    if connection.dialect.name != "sqlite":
        raise InventoryError("Inventory writes require SQLite transaction locking.")
    raw = connection.connection.driver_connection
    if raw.in_transaction:
        raise InventoryError("Inventory mutation requires a fresh transaction before any writes.")
    connection.exec_driver_sql("BEGIN IMMEDIATE")


def _mutation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            db.session.rollback()
            raise
    return wrapped


@dataclass(frozen=True)
class RequirementResult:
    state: str
    descriptions: tuple[str, ...]


def evaluate_requirements_for_inventory(campaign, roots, *, quantity=1, cost_basis=None, satisfied_ids=None, index=None, balances=None):
    from app.domain.requirements import RequirementGroup, RequirementLeaf

    index = index or DependencyIndex(campaign, include_missing_requirements=True)
    if index.campaign.id != campaign.id:
        raise InventoryError("Dependency index belongs to a different campaign.")
    balances = balances if balances is not None else {}

    def visit(node):
        if isinstance(node, RequirementGroup):
            members = [visit(member) for member in node.members]
            if not members:
                return RequirementResult('satisfied', ())
            if node.logic not in ('AND', 'OR'):
                return RequirementResult('unknown', ('Invalid requirement group logic',))
            if node.logic == 'OR':
                if any(item.state == 'satisfied' for item in members):
                    return RequirementResult('satisfied', ())
                state = 'unknown' if any(item.state == 'unknown' for item in members) else 'missing_content' if all(item.state == 'missing_content' for item in members) else 'shortage'
            else:
                state = next((value for value in ('missing_content', 'shortage', 'unknown') if any(item.state == value for item in members)), 'satisfied')
            if node.logic == 'OR':
                descriptions = tuple(description for item in members if item.state == state for description in item.descriptions)
            else:
                descriptions = tuple(description for item in members for description in item.descriptions)
            return RequirementResult(state, descriptions)
        if not isinstance(node, RequirementLeaf):
            return RequirementResult('unknown', ('Unknown requirement',))
        is_stock = node.kind in ('requires_resource', 'requires_item', 'requires_inventory', 'requires_owned') or not node.gating
        winner = index.winner_of(node.object_id)
        if winner is None:
            return RequirementResult('missing_content', (f'{node.name}: missing content',))
        if not is_stock:
            if satisfied_ids is None:
                return RequirementResult('unknown', (f'{node.name}: non-inventory requirement not evaluated',))
            met = winner in satisfied_ids or node.object_id in satisfied_ids
            return RequirementResult('satisfied' if met else 'shortage',
                                     () if met else (f'{node.name}: prerequisite incomplete',))
        if winner not in balances:
            balances[winner] = balance(campaign, winner, index=index)
        current = balances[winner]
        if not current.known and node.object_id != winner:
            if node.object_id not in balances:
                balances[node.object_id] = balance(campaign, node.object_id, index=index)
            current = balances[node.object_id]
        if not current.known:
            return RequirementResult('unknown', (f'{node.name}: inventory is not tracked',))
        if node.unit is None and current.unit != 'item':
            return RequirementResult('unknown', (f'{node.name}: requirement unit is not specified',))
        requirement_unit = node.unit or 'item'
        if current.unit != requirement_unit:
            return RequirementResult('unknown', (f'{node.name}: requirement unit does not match tracked stock',))
        required = node.amount
        if required is None or (quantity != 1 and cost_basis != 'per_unit'):
            return RequirementResult('unknown', (f'{node.name}: required quantity is unknown',))
        required_amount = Decimal(str(required)) * (quantity if cost_basis == 'per_unit' else 1)
        stock = current.total if node.kind == 'requires_owned' else current.available
        if stock < required_amount:
            label = 'owned' if node.kind == 'requires_owned' else 'available'
            return RequirementResult('shortage', (f'{node.name}: requires {required_amount}, {label} {stock}',))
        return RequirementResult('satisfied', ())

    return visit(RequirementGroup('AND', tuple(roots)))


def _object(object_id):
    obj = db.session.get(CatalogObject, object_id)
    if obj is None:
        raise InventoryError("Catalog object does not exist.")
    return obj


def balance(campaign, object_id, *, index=None):
    from app.domain.attributes import parse_attributes_json

    obj = _object(object_id)
    index = index or DependencyIndex(campaign)
    if index.campaign.id != campaign.id:
        raise InventoryError("Dependency index belongs to a different campaign.")
    missing = index.winner_of(object_id) is None
    model = parse_attributes_json(obj.attributes or "{}").get("ownership_model") or "unknown"
    rows = InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).all()
    if not rows or not any(row.transaction_type == "initial" for row in rows):
        return Balance(False, None, None, None, None, missing, model)
    units = {row.unit for row in rows}
    if len(units) != 1:
        raise InventoryError("Inventory ledger contains incompatible units.")
    total = sum(row.quantity_micros for row in rows)
    allocated = db.session.query(func.coalesce(func.sum(InventoryAllocation.quantity_micros), 0)).filter_by(
        campaign_id=campaign.id, catalog_object_id=object_id, released_at=None).scalar()
    return Balance(True, Decimal(total) / SCALE, Decimal(allocated) / SCALE, Decimal(total - allocated) / SCALE, units.pop(), missing, model)


@_mutation
def initialize(campaign, object_id, quantity, *, unit="item", notes=None):
    _lock()
    obj = _object(object_id)
    if not isinstance(unit, str) or not unit.strip() or unit != unit.strip():
        raise InventoryError("A valid unit without surrounding whitespace is required.")
    existing = InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).all()
    if any(row.transaction_type == "initial" for row in existing):
        raise InventoryError("Inventory has already been initialized for this object.")
    if any(row.unit != unit for row in existing):
        raise InventoryError("Inventory units do not match existing receipts.")
    from app.domain.attributes import parse_attributes_json

    semantics = parse_attributes_json(obj.attributes or "{}").get("ownership_model")
    if semantics == "squad_wide":
        raise InventoryError("Squad-wide technology is not individual stock.")
    if unit != "item" and parse_attributes_json(obj.attributes or "{}").get("inventory_unit") != unit:
        raise InventoryError("Fractional units require an explicitly declared catalog inventory unit.")
    amount = _micros(quantity, discrete=unit == "item")
    if amount < 0:
        raise InventoryError("Starting balance cannot be negative.")
    if amount + sum(row.quantity_micros for row in existing) > MAX_AMOUNT:
        raise InventoryError("Inventory balance exceeds the supported range.")
    row = InventoryTransaction(campaign_id=campaign.id, catalog_object_id=object_id, transaction_type="initial",
                               quantity_micros=amount, unit=unit, source_type="manual", notes=notes)
    db.session.add(row)
    db.session.commit()
    return row


def _post(campaign, object_id, amount, *, kind, unit, source_type="manual", source_reference=None, event_key=None, notes=None, reverses_id=None):
    current = balance(campaign, object_id)
    if not current.known:
        prior = InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).all()
        if not ((kind == "engineering_receipt" and amount > 0) or (kind == "correction" and reverses_id is not None)):
            raise InventoryError("Initialize the inventory balance first; it is currently unknown.")
        prior_units = {row.unit for row in prior}
        if prior_units and prior_units != {unit}:
            raise InventoryError("Inventory units do not match.")
        if sum(row.quantity_micros for row in prior) + amount < 0:
            raise InventoryError("Correction exceeds the uninitialized receipt amount.")
    elif current.unit != unit:
        raise InventoryError("Inventory units do not match.")
    if amount == 0:
        raise InventoryError("Adjustment cannot be zero.")
    if not current.known:
        known_delta = sum(row.quantity_micros for row in InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).all())
        if known_delta + amount > MAX_AMOUNT:
            raise InventoryError("Inventory balance exceeds the supported range.")
    if current.known and Decimal(amount) / SCALE + current.available < 0:
        raise InventoryError("Insufficient available inventory.")
    if current.known and abs(int(current.total * SCALE) + amount) > MAX_AMOUNT:
        raise InventoryError("Inventory balance exceeds the supported range.")
    row = InventoryTransaction(campaign_id=campaign.id, catalog_object_id=object_id, transaction_type=kind,
        quantity_micros=amount, unit=unit, source_type=source_type, source_reference=source_reference,
        event_key=event_key, notes=notes, reverses_id=reverses_id)
    db.session.add(row)
    return row


@_mutation
def adjust(campaign, object_id, quantity, *, kind, unit="item", notes=None, request_key=None):
    if kind not in ("acquisition", "consumption", "disposal", "correction"):
        raise InventoryError("Invalid transaction type.")
    amount = _micros(quantity, discrete=unit == "item")
    if request_key is not None and (not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 200):
        raise InventoryError("Request key must be a nonempty string of at most 200 characters.")
    if (kind == "acquisition" and amount <= 0) or (kind in ("consumption", "disposal") and amount >= 0):
        raise InventoryError("Adjustment direction does not match the transaction type.")
    _lock()
    event_key = f"manual:{request_key}" if request_key else None
    existing = InventoryTransaction.query.filter_by(campaign_id=campaign.id, event_key=event_key).first() if event_key else None
    if existing:
        if (existing.catalog_object_id, existing.quantity_micros, existing.transaction_type, existing.unit) != (object_id, amount, kind, unit):
            raise InventoryError("Request key was already used for a different adjustment.")
        db.session.commit()
        return existing
    row = _post(campaign, object_id, amount, kind=kind, unit=unit, notes=notes, event_key=event_key)
    db.session.commit()
    return row


@_mutation
def reverse(campaign, transaction_id, *, notes=None):
    _lock()
    original = db.session.get(InventoryTransaction, transaction_id)
    if original is None or original.campaign_id != campaign.id or original.transaction_type == "initial":
        raise InventoryError("That transaction cannot be reversed.")
    if InventoryTransaction.query.filter_by(reverses_id=original.id).first():
        raise InventoryError("That transaction has already been reversed.")
    row = _post(campaign, original.catalog_object_id, -original.quantity_micros, kind="correction",
                unit=original.unit, notes=notes, reverses_id=original.id)
    db.session.commit()
    return row


@_mutation
def allocate(campaign, soldier_id, object_id, quantity=1):
    _lock()
    soldier = db.session.get(CampaignSoldier, soldier_id)
    if soldier is None or soldier.campaign_id != campaign.id:
        raise InventoryError("Soldier does not belong to this campaign.")
    current = balance(campaign, object_id)
    amount = _micros(quantity, discrete=True)
    from app.domain.attributes import parse_attributes_json

    semantics = parse_attributes_json(_object(object_id).attributes or "{}").get("ownership_model")
    if semantics != "individual":
        raise InventoryError("Allocation requires catalog-confirmed individual ownership semantics.")
    if current.missing_content:
        raise InventoryError("The item is unavailable in this campaign's content sources.")
    if not current.known or current.unit != "item" or amount <= 0 or Decimal(amount) / SCALE > current.available:
        raise InventoryError("Insufficient known individual stock.")
    row = InventoryAllocation(campaign_id=campaign.id, soldier_id=soldier.id, catalog_object_id=object_id,
                              quantity_micros=amount, unit="item")
    db.session.add(row)
    db.session.commit()
    return row


@dataclass(frozen=True)
class EngineeringEvent:
    key: str
    campaign_id: int
    work_order_id: int
    object_id: int
    quantity: Decimal
    kind: str
    created_at: str
    unit: str | None = None
    error: str | None = None


def engineering_events(campaign, *, include_unconfirmed=False):
    events = []
    query = EngineeringWorkOrder.query.filter_by(campaign_id=campaign.id)
    if not include_unconfirmed:
        query = query.filter_by(progress="completed")
    orders = query.all()
    for order in orders:
        outcomes = EngineeringOutcome.query.filter_by(work_order_id=order.id).all()
        expenses = EngineeringExpenditure.query.filter_by(work_order_id=order.id).all()
        for outcome in outcomes:
            events.append(EngineeringEvent(f"outcome:{outcome.id}", campaign.id, order.id, outcome.catalog_object_id,
                                           Decimal(outcome.quantity), "receipt", outcome.created_at))
        for expense in expenses:
            value = expense.amount_decimal if expense.amount_decimal is not None else str(expense.amount)
            try:
                quantity = Decimal(value)
                error = None if quantity.is_finite() else 'Invalid historical quantity'
            except InvalidOperation:
                quantity, error = Decimal(0), 'Invalid historical quantity'
            events.append(EngineeringEvent(f"expenditure:{expense.id}", campaign.id, order.id, expense.catalog_object_id,
                                           quantity, "expenditure", expense.created_at, expense.unit, error))
    return sorted(events, key=lambda event: (event.created_at, event.key))


def pending_engineering_events(campaign):
    reviews = {review.event_key: review.status for review in InventoryEngineeringReview.query.filter_by(campaign_id=campaign.id).all()}
    return tuple((item, reviews.get(item.key, 'pending')) for item in engineering_events(campaign, include_unconfirmed=True)
                 if reviews.get(item.key, 'pending') in ('pending', 'clarification'))


@_mutation
def review_event(campaign, event_key, decision, *, unit=None, notes=None):
    if decision not in ("apply", "skipped", "clarification"):
        raise InventoryError("Invalid reconciliation decision.")
    _lock()
    return _review_locked(campaign, event_key, decision, unit=unit, notes=notes)


def _review_locked(campaign, event_key, decision, *, unit=None, notes=None, commit=True):
    event = next((item for item in engineering_events(campaign, include_unconfirmed=True) if item.key == event_key), None)
    if event is None:
        raise InventoryError("Engineering event is unavailable for this campaign.")
    order = db.session.get(EngineeringWorkOrder, event.work_order_id)
    if event.kind == "receipt" and decision == "apply" and order.progress != "completed":
        raise InventoryError("Only confirmed completed work can produce an inventory receipt.")
    review = InventoryEngineeringReview.query.filter_by(event_key=event_key).first()
    if review is not None and review.campaign_id != campaign.id:
        raise InventoryError("Engineering event belongs to another campaign.")
    if review and review.status in ("applied", "skipped"):
        if (decision, review.status) in (("apply", "applied"), ("skipped", "skipped")):
            if decision == "apply" and unit is not None:
                transaction = db.session.get(InventoryTransaction, review.transaction_id)
                if transaction is None or transaction.unit != unit:
                    raise InventoryError("The event was applied with a different unit.")
            if commit:
                db.session.commit()
            return review
        raise InventoryError("The event has already been reconciled.")
    if review is None:
        review = InventoryEngineeringReview(campaign_id=campaign.id, event_key=event_key, status="pending")
        db.session.add(review)
    if decision == "apply":
        if event.kind == "receipt":
            from app.domain.attributes import parse_attributes_json

            obj = _object(event.object_id)
            attrs = parse_attributes_json(obj.attributes or "{}")
            if attrs.get("ownership_model") == "squad_wide" or attrs.get("production_scope") == "squad_wide":
                raise InventoryError("Squad-wide technology is not individual inventory stock.")
        if event.error or event.quantity <= 0:
            raise InventoryError("Engineering event quantity requires clarification.")
        if unit is None:
            unit = event.unit or "item"
        if event.unit and unit != event.unit:
            raise InventoryError("Engineering expenditure unit does not match the ledger unit.")
        amount = _micros(event.quantity, discrete=unit == "item")
        if event.kind == "expenditure":
            amount = -amount
        transaction = _post(campaign, event.object_id, amount, kind="engineering_receipt" if amount > 0 else "expenditure",
                            unit=unit, source_type="engineering", source_reference=str(event.work_order_id),
                            event_key=event.key, notes=notes)
        db.session.flush()
        review.transaction_id = transaction.id
        review.status = "applied"
    else:
        review.status = decision
    review.notes = notes
    if commit:
        db.session.commit()
    return review


def transaction_history(campaign, *, object_id=None):
    query = InventoryTransaction.query.filter_by(campaign_id=campaign.id)
    if object_id is not None:
        query = query.filter_by(catalog_object_id=object_id)
    return query.order_by(InventoryTransaction.created_at, InventoryTransaction.id).all()


def list_allocations(campaign, *, soldier_id=None, active_only=True):
    query = InventoryAllocation.query.filter_by(campaign_id=campaign.id)
    if soldier_id is not None:
        query = query.filter_by(soldier_id=soldier_id)
    if active_only:
        query = query.filter_by(released_at=None)
    return query.order_by(InventoryAllocation.id).all()


@_mutation
def release(campaign, allocation_id):
    _lock()
    row = db.session.get(InventoryAllocation, allocation_id)
    if row is None or row.campaign_id != campaign.id or row.released_at is not None:
        raise InventoryError("Allocation is unavailable.")
    row.released_at = utc_now_iso()
    db.session.commit()
