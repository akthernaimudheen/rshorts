"""Approval-only beta intake and Google identity tables."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

UUID_TYPE = UUID(as_uuid=False).with_variant(sa.String(36), "sqlite")

revision = "approval_beta_0700"
down_revision = "f204b490128c"
branch_labels = depends_on = None

def upgrade():
    op.create_table("beta_control",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("registration_open", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("generation_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("id = 1 AND completed >= 0 AND completed <= 40", name="ck_beta_cap"))
    op.execute("INSERT INTO beta_control (id, completed, registration_open, generation_enabled) VALUES (1, 0, false, false)")
    op.create_table("beta_applications",
        sa.Column("id", UUID_TYPE, primary_key=True), sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False), sa.Column("intended_use", sa.String(2000), nullable=False), sa.Column("link", sa.String(2048)),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"), sa.Column("counted", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('pending','approved','rejected','suspended')", name="ck_beta_status"))
    op.create_table("google_identities", sa.Column("subject", sa.String(255), primary_key=True), sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id"), nullable=False, unique=True))
    op.create_table("google_oauth_attempts", sa.Column("state_hash", sa.String(64), primary_key=True), sa.Column("nonce", sa.String(100), nullable=False), sa.Column("verifier", sa.String(100), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("used", sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    op.drop_table("google_oauth_attempts"); op.drop_table("google_identities"); op.drop_table("beta_applications"); op.drop_table("beta_control")
