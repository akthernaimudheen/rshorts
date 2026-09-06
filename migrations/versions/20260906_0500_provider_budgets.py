"""Add provider dispatch budget lock and included-in-project usage.

Revision ID: f204b490128c
Revises: 9d013cc40a62
"""
from alembic import op
import sqlalchemy as sa

revision = "f204b490128c"
down_revision = "9d013cc40a62"
branch_labels = depends_on = None


def upgrade():
    op.create_table("provider_budgets",
                    sa.Column("provider", sa.String(60), primary_key=True),
                    sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("usage_operations") as batch:
        batch.drop_constraint("ck_operation_credits_positive", type_="check")
        batch.create_check_constraint("ck_operation_credits_positive",
            "credits_reserved >= 0 AND credits_to_charge >= 0 AND credits_consumed >= 0 AND credits_refunded >= 0")


def downgrade():
    if op.get_bind().execute(sa.text(
            "SELECT COUNT(*) FROM usage_operations WHERE credits_reserved = 0")).scalar():
        raise RuntimeError("Retain provider accounting history; roll back the application instead.")
    with op.batch_alter_table("usage_operations") as batch:
        batch.drop_constraint("ck_operation_credits_positive", type_="check")
        batch.create_check_constraint("ck_operation_credits_positive",
            "credits_reserved > 0 AND credits_to_charge >= 0 AND credits_consumed >= 0 AND credits_refunded >= 0")
    op.drop_table("provider_budgets")
