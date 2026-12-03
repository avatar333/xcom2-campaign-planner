"""Add campaign engineering work orders and recorded outcomes.

Revision ID: d39a091a1200
Revises: c82a1008f237
"""
import sqlalchemy as sa
from alembic import op

revision = "d39a091a1200"
down_revision = "c82a1008f237"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "engineering_work_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("work_type", sa.String(), nullable=False),
        sa.Column("target_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("cell_id", sa.Integer(), sa.ForeignKey("campaign_avenger_cells.id", ondelete="CASCADE")),
        sa.Column("facility_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT")),
        sa.Column("quantity_requested", sa.Integer(), nullable=False),
        sa.Column("quantity_completed", sa.Integer(), nullable=False),
        sa.Column("progress", sa.String(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.String()),
        sa.Column("completed_at", sa.String()),
        sa.Column("notes", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.CheckConstraint("quantity_requested > 0", name="ck_engineering_requested_positive"),
        sa.CheckConstraint("quantity_completed >= 0 AND quantity_completed <= quantity_requested", name="ck_engineering_completed_quantity"),
        sa.CheckConstraint("progress IN ('planned', 'in_progress', 'completed', 'cancelled')", name="ck_engineering_progress"),
    )
    for column in ("campaign_id", "target_object_id", "cell_id", "facility_object_id"):
        op.create_index(f"ix_engineering_work_orders_{column}", "engineering_work_orders", [column])
    op.create_table(
        "engineering_outcomes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("work_order_id", sa.Integer(), sa.ForeignKey("engineering_work_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("catalog_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("notes", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_engineering_outcome_quantity"),
    )
    for column in ("work_order_id", "catalog_object_id"):
        op.create_index(f"ix_engineering_outcomes_{column}", "engineering_outcomes", [column])
    op.create_table(
        "engineering_expenditures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("work_order_id", sa.Integer(), sa.ForeignKey("engineering_work_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("catalog_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("unit", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint("amount >= 0", name="ck_engineering_expenditure_amount"),
    )
    for column in ("work_order_id", "catalog_object_id"):
        op.create_index(f"ix_engineering_expenditures_{column}", "engineering_expenditures", [column])


def downgrade():
    raise RuntimeError("Engineering work records cannot be preserved by downgrade; restore a backup.")
