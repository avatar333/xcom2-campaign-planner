"""Add campaign inventory ledger, allocations and engineering review states.

Revision ID: e10a9c026b11
Revises: d39a091a1200
"""
import sqlalchemy as sa
from alembic import op

revision = "e10a9c026b11"
down_revision = "d39a091a1200"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("engineering_outcomes") as batch:
        batch.add_column(sa.Column("request_key", sa.String(), nullable=True))
        batch.create_unique_constraint("uq_engineering_outcome_request_key", ["request_key"])
    with op.batch_alter_table("engineering_expenditures") as batch:
        batch.add_column(sa.Column("request_key", sa.String(), nullable=True))
        batch.add_column(sa.Column("amount_decimal", sa.String(), nullable=True))
        batch.create_unique_constraint("uq_engineering_expenditure_request_key", ["request_key"])
    op.create_table(
        "inventory_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("catalog_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("transaction_type", sa.String(), nullable=False),
        sa.Column("quantity_micros", sa.Integer(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("source_reference", sa.String()),
        sa.Column("event_key", sa.String()),
        sa.Column("reverses_id", sa.Integer(), sa.ForeignKey("inventory_transactions.id", ondelete="RESTRICT")),
        sa.Column("notes", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint("campaign_id", "event_key", name="uq_inventory_transaction_event"),
        sa.UniqueConstraint("reverses_id", name="uq_inventory_reversal"),
        sa.CheckConstraint("quantity_micros <> 0 OR transaction_type = 'initial'", name="ck_inventory_nonzero"),
    )
    for column in ("campaign_id", "catalog_object_id"):
        op.create_index(f"ix_inventory_transactions_{column}", "inventory_transactions", [column])
    op.create_table(
        "inventory_allocations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("catalog_object_id", sa.Integer(), sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("soldier_id", sa.Integer(), sa.ForeignKey("campaign_soldiers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity_micros", sa.Integer(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("released_at", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint("quantity_micros > 0", name="ck_inventory_allocation_positive"),
    )
    for column in ("campaign_id", "catalog_object_id", "soldier_id"):
        op.create_index(f"ix_inventory_allocations_{column}", "inventory_allocations", [column])
    op.create_table(
        "inventory_engineering_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("inventory_transactions.id", ondelete="RESTRICT")),
        sa.Column("notes", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint("event_key", name="uq_inventory_review_event"),
        sa.CheckConstraint("status IN ('pending', 'applied', 'skipped', 'clarification')", name="ck_inventory_review_status"),
    )
    op.create_index("ix_inventory_engineering_reviews_campaign_id", "inventory_engineering_reviews", ["campaign_id"])
    op.execute("INSERT INTO inventory_engineering_reviews (campaign_id,event_key,status,created_at) SELECT w.campaign_id, 'outcome:' || o.id, 'pending', o.created_at FROM engineering_outcomes o JOIN engineering_work_orders w ON w.id = o.work_order_id")
    op.execute("INSERT INTO inventory_engineering_reviews (campaign_id,event_key,status,created_at) SELECT w.campaign_id, 'expenditure:' || e.id, 'pending', e.created_at FROM engineering_expenditures e JOIN engineering_work_orders w ON w.id = e.work_order_id")


def downgrade():
    raise RuntimeError("Inventory ledger history cannot safely be downgraded; restore a backup.")
