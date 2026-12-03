from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import event, func, text
from sqlalchemy.orm import Session

from app.extensions import db
from app.models import (
    CampaignSoldier,
    CatalogObject,
    EngineeringWorkOrder,
    InventoryAllocation,
    InventoryEngineeringReview,
    InventoryTransaction,
)
from app.models.base import utc_now_iso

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
    if connection.dialect.name == "sqlite":
        connection.execute(text("UPDATE campaigns SET id=id WHERE id=-1"))


def _object(object_id):
    obj = db.session.get(CatalogObject, object_id)
    if obj is None:
        raise InventoryError("Catalog object does not exist.")
    return obj


def balance(campaign, object_id):
    _object(object_id)
    rows = InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).all()
    if not rows or not any(row.transaction_type == "initial" for row in rows):
        return Balance(False, None, None, None, None)
    units = {row.unit for row in rows}
    if len(units) != 1:
        raise InventoryError("Inventory ledger contains incompatible units.")
    total = sum(row.quantity_micros for row in rows)
    allocated = db.session.query(func.coalesce(func.sum(InventoryAllocation.quantity_micros), 0)).filter_by(
        campaign_id=campaign.id, catalog_object_id=object_id, released_at=None).scalar()
    return Balance(True, Decimal(total) / SCALE, Decimal(allocated) / SCALE, Decimal(total - allocated) / SCALE, units.pop())


def initialize(campaign, object_id, quantity, *, unit="item", notes=None):
    _lock()
    _object(object_id)
    if not unit or not unit.strip():
        raise InventoryError("A unit is required.")
    if InventoryTransaction.query.filter_by(campaign_id=campaign.id, catalog_object_id=object_id).first():
        raise InventoryError("Inventory has already been initialized for this object.")
    amount = _micros(quantity, discrete=unit == "item")
    if amount < 0:
        raise InventoryError("Starting balance cannot be negative.")
    row = InventoryTransaction(campaign_id=campaign.id, catalog_object_id=object_id, transaction_type="initial",
                               quantity_micros=amount, unit=unit, source_type="manual", notes=notes)
    db.session.add(row)
    db.session.commit()
    return row


def _post(campaign, object_id, amount, *, kind, unit, source_type="manual", source_reference=None, event_key=None, notes=None, reverses_id=None):
    current = balance(campaign, object_id)
    if not current.known:
        raise InventoryError("Initialize the inventory balance first; it is currently unknown.")
    if current.unit != unit:
        raise InventoryError("Inventory units do not match.")
    if amount == 0:
        raise InventoryError("Adjustment cannot be zero.")
    if Decimal(amount) / SCALE + current.available < 0:
        raise InventoryError("Insufficient available inventory.")
    row = InventoryTransaction(campaign_id=campaign.id, catalog_object_id=object_id, transaction_type=kind,
        quantity_micros=amount, unit=unit, source_type=source_type, source_reference=source_reference,
        event_key=event_key, notes=notes, reverses_id=reverses_id)
    db.session.add(row)
    return row


def adjust(campaign, object_id, quantity, *, kind, unit="item", notes=None):
    if kind not in ("acquisition", "consumption", "disposal", "correction"):
        raise InventoryError("Invalid transaction type.")
    amount = _micros(quantity, discrete=unit == "item")
    if (kind == "acquisition" and amount <= 0) or (kind in ("consumption", "disposal") and amount >= 0):
        raise InventoryError("Adjustment direction does not match the transaction type.")
    _lock()
    row = _post(campaign, object_id, amount, kind=kind, unit=unit, notes=notes)
    db.session.commit()
    return row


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


def allocate(campaign, soldier_id, object_id, quantity=1):
    _lock()
    soldier = db.session.get(CampaignSoldier, soldier_id)
    if soldier is None or soldier.campaign_id != campaign.id:
        raise InventoryError("Soldier does not belong to this campaign.")
    current = balance(campaign, object_id)
    amount = _micros(quantity, discrete=True)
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


def engineering_events(campaign):
    events = []
    orders = EngineeringWorkOrder.query.filter_by(campaign_id=campaign.id, progress="completed").all()
    for order in orders:
        for outcome in order.outputs:
            events.append(EngineeringEvent(f"outcome:{outcome.id}", campaign.id, order.id, outcome.catalog_object_id,
                                           Decimal(outcome.quantity), "receipt", outcome.created_at))
        for expense in order.expenditures:
            events.append(EngineeringEvent(f"expenditure:{expense.id}", campaign.id, order.id, expense.catalog_object_id,
                                           Decimal(str(expense.amount)), "expenditure", expense.created_at))
    return sorted(events, key=lambda event: (event.created_at, event.key))


def review_event(campaign, event_key, decision, *, unit="item", notes=None):
    if decision not in ("apply", "skipped", "clarification"):
        raise InventoryError("Invalid reconciliation decision.")
    _lock()
    event = next((item for item in engineering_events(campaign) if item.key == event_key), None)
    if event is None:
        raise InventoryError("Engineering event is unavailable for this campaign.")
    review = InventoryEngineeringReview.query.filter_by(event_key=event_key).first()
    if review is not None and review.campaign_id != campaign.id:
        raise InventoryError("Engineering event belongs to another campaign.")
    if review and review.status in ("applied", "skipped"):
        if decision == "apply" and review.status == "applied":
            return review
        raise InventoryError("The event has already been reconciled.")
    if review is None:
        review = InventoryEngineeringReview(campaign_id=campaign.id, event_key=event_key, status="pending")
        db.session.add(review)
    if decision == "apply":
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
    db.session.commit()
    return review


def release(campaign, allocation_id):
    _lock()
    row = db.session.get(InventoryAllocation, allocation_id)
    if row is None or row.campaign_id != campaign.id or row.released_at is not None:
        raise InventoryError("Allocation is unavailable.")
    row.released_at = utc_now_iso()
    db.session.commit()
