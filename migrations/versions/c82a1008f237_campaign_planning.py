"""Extend existing campaign plans with explicit intent and objective targets.

Revision ID: c82a1008f237
Revises: b19f063dd220
"""
import sqlalchemy as sa
from alembic import op

revision = "c82a1008f237"
down_revision = "b19f063dd220"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("campaign_plans") as batch:
        batch.add_column(sa.Column("description", sa.String(), nullable=True))
        batch.add_column(sa.Column("priority", sa.String(), nullable=False, server_default="normal"))
        batch.add_column(sa.Column("status", sa.String(), nullable=False, server_default="active"))
        batch.add_column(sa.Column("target_date", sa.String(), nullable=True))
    op.execute("CREATE TEMPORARY TABLE phase8_item_dependencies AS SELECT id, depends_on_plan_item_id FROM campaign_plan_items WHERE depends_on_plan_item_id IS NOT NULL")
    with op.batch_alter_table("campaign_plan_items", recreate="always") as batch:
        batch.alter_column("catalog_object_id", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("target_type", sa.String(), nullable=False, server_default="catalog"))
        batch.add_column(sa.Column("build_template_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("soldier_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("intent_state", sa.String(), nullable=False, server_default="planned"))
        batch.create_foreign_key("fk_plan_item_template", "build_templates", ["build_template_id"], ["id"], ondelete="RESTRICT")
        batch.create_foreign_key("fk_plan_item_soldier", "campaign_soldiers", ["soldier_id"], ["id"], ondelete="RESTRICT")
        batch.create_index("ix_plan_item_template", ["build_template_id"])
        batch.create_index("ix_plan_item_soldier", ["soldier_id"])
    op.execute("UPDATE campaign_plan_items SET depends_on_plan_item_id = (SELECT depends_on_plan_item_id FROM phase8_item_dependencies WHERE phase8_item_dependencies.id = campaign_plan_items.id) WHERE id IN (SELECT id FROM phase8_item_dependencies)")
    op.execute("DROP TABLE phase8_item_dependencies")
    op.execute("UPDATE campaign_plan_items SET intent_state = 'completed' WHERE cached_status = 'done'")


def downgrade():
    raise RuntimeError("Restoring the pre-planning schema requires a backup; new objective types cannot be represented safely.")
