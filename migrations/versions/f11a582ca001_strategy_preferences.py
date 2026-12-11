"""Add campaign strategy preferences and action feedback.

Revision ID: f11a582ca001
Revises: e10a9c026b11
"""
import sqlalchemy as sa
from alembic import op

revision = "f11a582ca001"
down_revision = "e10a9c026b11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "campaign_strategy_preferences",
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("profile", sa.String(), nullable=False),
        sa.Column("research_weight", sa.Integer(), nullable=False),
        sa.Column("equipment_weight", sa.Integer(), nullable=False),
        sa.Column("infrastructure_weight", sa.Integer(), nullable=False),
        sa.Column("resources_weight", sa.Integer(), nullable=False),
        sa.Column("plans_weight", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
    )
    op.create_table(
        "campaign_strategy_feedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_key", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("disposition", sa.String(), nullable=False),
        sa.Column("reason", sa.String()),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.UniqueConstraint("campaign_id", "action_key", name="uq_strategy_feedback_campaign_action"),
    )
    op.create_index("ix_campaign_strategy_feedback_campaign_id", "campaign_strategy_feedback", ["campaign_id"])


def downgrade():
    raise RuntimeError("Strategy preference and feedback history cannot be safely downgraded; restore a backup.")
