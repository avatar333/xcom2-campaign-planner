"""Store build definitions globally and preserve campaign associations.

Revision ID: b19f063dd220
Revises: 827415332929
"""
from alembic import op
import sqlalchemy as sa

revision = "b19f063dd220"
down_revision = "827415332929"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "build_templates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("build_type", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("purpose", sa.String),
        sa.Column("notes", sa.String),
        sa.Column("base_object_id", sa.Integer, sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.String, nullable=False),
        sa.Column("updated_at", sa.String, nullable=False),
    )
    op.create_index("ix_build_templates_base_object_id", "build_templates", ["base_object_id"])
    op.create_table(
        "build_template_slots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("build_id", sa.Integer, sa.ForeignKey("build_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slot_type", sa.String, nullable=False),
        sa.Column("slot_index", sa.Integer, nullable=False),
        sa.Column("attached_object_id", sa.Integer, sa.ForeignKey("catalog_objects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("is_override", sa.Boolean, nullable=False),
        sa.UniqueConstraint("build_id", "slot_type", "slot_index", name="uq_build_template_slots"),
    )
    op.create_index("ix_build_template_slots_build_id", "build_template_slots", ["build_id"])
    op.create_index("ix_build_template_slots_attached_object_id", "build_template_slots", ["attached_object_id"])
    op.create_table(
        "campaign_build_selections",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("campaign_id", sa.Integer, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("build_id", sa.Integer, sa.ForeignKey("build_templates.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.String, nullable=False),
        sa.UniqueConstraint("campaign_id", "build_id", name="uq_campaign_build_selections"),
    )
    op.create_index("ix_campaign_build_selections_campaign_id", "campaign_build_selections", ["campaign_id"])
    op.create_index("ix_campaign_build_selections_build_id", "campaign_build_selections", ["build_id"])
    op.execute("INSERT INTO build_templates (id, build_type, name, purpose, notes, base_object_id, created_at, updated_at) SELECT id, build_type, name, purpose, notes, base_object_id, created_at, updated_at FROM campaign_builds")
    op.execute("INSERT INTO build_template_slots (id, build_id, slot_type, slot_index, attached_object_id, is_override) SELECT id, build_id, slot_type, slot_index, attached_object_id, is_override FROM campaign_build_slots")
    op.execute("INSERT INTO campaign_build_selections (campaign_id, build_id, created_at) SELECT campaign_id, id, created_at FROM campaign_builds")
    op.create_table(
        "new_campaign_soldier_builds",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("campaign_id", sa.Integer, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("soldier_id", sa.Integer, sa.ForeignKey("campaign_soldiers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("build_id", sa.Integer, sa.ForeignKey("build_templates.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("build_type", sa.String, nullable=False),
        sa.Column("assignment_slot", sa.String, nullable=False),
        sa.Column("created_at", sa.String, nullable=False),
        sa.Column("updated_at", sa.String, nullable=False),
        sa.UniqueConstraint("soldier_id", "build_type", "assignment_slot", name="uq_campaign_soldier_builds"),
    )
    op.execute("INSERT INTO new_campaign_soldier_builds SELECT id, campaign_id, soldier_id, build_id, build_type, assignment_slot, created_at, updated_at FROM campaign_soldier_builds")
    op.drop_table("campaign_soldier_builds")
    op.rename_table("new_campaign_soldier_builds", "campaign_soldier_builds")
    for column in ("campaign_id", "soldier_id", "build_id"):
        op.create_index(f"ix_campaign_soldier_builds_{column}", "campaign_soldier_builds", [column])
    op.drop_table("campaign_build_slots")
    op.drop_table("campaign_builds")


def downgrade():
    raise RuntimeError("Downgrading shared build templates would lose global definitions and campaign associations; restore a backup instead.")
