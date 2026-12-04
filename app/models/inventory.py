from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import CreatedAtMixin, Model


class InventoryTransaction(Model, CreatedAtMixin):
    __tablename__ = "inventory_transactions"
    __table_args__ = (
        UniqueConstraint("campaign_id", "event_key", name="uq_inventory_transaction_event"),
        UniqueConstraint("reverses_id", name="uq_inventory_reversal"),
        CheckConstraint("quantity_micros <> 0 OR transaction_type = 'initial'", name="ck_inventory_nonzero"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_object_id: Mapped[int] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False, index=True)
    transaction_type: Mapped[str] = mapped_column(String, nullable=False)
    quantity_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String, nullable=False, default="item")
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String)
    event_key: Mapped[str | None] = mapped_column(String)
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_transactions.id", ondelete="RESTRICT"))
    notes: Mapped[str | None] = mapped_column(String)


class InventoryAllocation(Model, CreatedAtMixin):
    __tablename__ = "inventory_allocations"
    __table_args__ = (CheckConstraint("quantity_micros > 0", name="ck_inventory_allocation_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_object_id: Mapped[int] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False, index=True)
    soldier_id: Mapped[int] = mapped_column(ForeignKey("campaign_soldiers.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String, nullable=False, default="item")
    released_at: Mapped[str | None] = mapped_column(String)


class InventoryEngineeringReview(Model, CreatedAtMixin):
    __tablename__ = "inventory_engineering_reviews"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_inventory_review_event"),
        CheckConstraint("status IN ('pending', 'applied', 'skipped', 'clarification')", name="ck_inventory_review_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    event_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_transactions.id", ondelete="RESTRICT"))
    notes: Mapped[str | None] = mapped_column(String)
