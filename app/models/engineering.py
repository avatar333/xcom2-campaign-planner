from __future__ import annotations

from sqlalchemy import CheckConstraint, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import CreatedAtMixin, Model, TimestampMixin


class EngineeringWorkOrder(Model, TimestampMixin):
    __tablename__ = "engineering_work_orders"
    __table_args__ = (
        CheckConstraint("quantity_requested > 0", name="ck_engineering_requested_positive"),
        CheckConstraint("quantity_completed >= 0 AND quantity_completed <= quantity_requested", name="ck_engineering_completed_quantity"),
        CheckConstraint("progress IN ('planned', 'in_progress', 'completed', 'cancelled')", name="ck_engineering_progress"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    work_type: Mapped[str] = mapped_column(String, nullable=False)
    target_object_id: Mapped[int] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False, index=True)
    cell_id: Mapped[int | None] = mapped_column(ForeignKey("campaign_avenger_cells.id", ondelete="CASCADE"), nullable=True, index=True)
    facility_object_id: Mapped[int | None] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=True, index=True)
    quantity_requested: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    quantity_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress: Mapped[str] = mapped_column(String, nullable=False, default="planned")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[str | None] = mapped_column(String)
    completed_at: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(String)
    outputs: Mapped[list[EngineeringOutcome]] = relationship(cascade="all, delete-orphan", order_by="EngineeringOutcome.id")
    expenditures: Mapped[list[EngineeringExpenditure]] = relationship(cascade="all, delete-orphan", order_by="EngineeringExpenditure.id")


class EngineeringOutcome(Model, CreatedAtMixin):
    __tablename__ = "engineering_outcomes"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_engineering_outcome_quantity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("engineering_work_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_object_id: Mapped[int] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(String)
    request_key: Mapped[str | None] = mapped_column(String, unique=True)


class EngineeringExpenditure(Model, CreatedAtMixin):
    __tablename__ = "engineering_expenditures"
    __table_args__ = (CheckConstraint("amount >= 0", name="ck_engineering_expenditure_amount"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("engineering_work_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_object_id: Mapped[int] = mapped_column(ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str | None] = mapped_column(String)
    amount_decimal: Mapped[str | None] = mapped_column(String)
    request_key: Mapped[str | None] = mapped_column(String, unique=True)
