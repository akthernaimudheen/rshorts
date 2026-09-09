"""Story drafts: a story a creator can read and edit before spending credits.

Revision ID: story_drafts_0900
Revises: approval_beta_0701
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "story_drafts_0900"
down_revision = "approval_beta_0701"
branch_labels = depends_on = None


def _uuid():
    return PGUUID(as_uuid=False).with_variant(sa.String(36), "sqlite")


def _json():
    return JSONB().with_variant(sa.JSON, "sqlite")


def upgrade():
    op.create_table(
        "story_drafts",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("user_id", _uuid(),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("topic", sa.String(400), nullable=False),
        sa.Column("style", sa.String(40), nullable=False),
        sa.Column("content_mode", sa.String(20), nullable=False,
                  server_default="realistic"),
        sa.Column("beats", sa.Integer, nullable=False, server_default="5"),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
        sa.Column("script", _json(), nullable=False),
        sa.Column("stale_beats", _json(), nullable=True),
        sa.Column("job_id", _uuid(),
                  sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_story_drafts_user_created", "story_drafts",
                    ["user_id", "created_at"])


def downgrade():
    # A draft is unrendered work, not accounting: no credit was reserved and no
    # provider was charged for one, so dropping the table loses nothing that
    # has to be retained. The jobs made FROM drafts keep their own copy of the
    # approved script in `jobs.params` and are unaffected.
    op.drop_index("ix_story_drafts_user_created", table_name="story_drafts")
    op.drop_table("story_drafts")
