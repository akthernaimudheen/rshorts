"""Preserve existing membership and protect intake and accounting history."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "approval_beta_0701"
down_revision = "approval_beta_0700"
branch_labels = depends_on = None


def upgrade():
    connection = op.get_bind()
    # OAuth-created accounts must still apply. Only pre-existing accounts are grandfathered.
    rows = connection.execute(sa.text("SELECT id, email, status FROM users WHERE id NOT IN (SELECT user_id FROM google_identities) AND id NOT IN (SELECT user_id FROM beta_applications)"))
    for row in rows:
        connection.execute(sa.text("INSERT INTO beta_applications (id,user_id,name,intended_use,status,counted,created_at) VALUES (:id,:user_id,:name,:use,:status,false,CURRENT_TIMESTAMP)"),
            {"id": str(uuid.uuid4()), "user_id": str(row.id), "name": row.email[:120],
             "use": "Existing account preserved at beta migration",
             "status": "suspended" if row.status in ("suspended", "deletion_requested") else "approved"})
    if connection.dialect.name == "sqlite":
        for table in ("credit_grants", "usage_events"):
            for action in ("UPDATE", "DELETE"):
                op.execute(f"CREATE TRIGGER protect_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'Accounting history is immutable'); END")
        op.execute("CREATE TRIGGER beta_counter_monotonic BEFORE UPDATE ON beta_control WHEN NEW.completed < OLD.completed BEGIN SELECT RAISE(ABORT, 'Intake count cannot decrease'); END")
        op.execute("CREATE TRIGGER beta_control_keep BEFORE DELETE ON beta_control BEGIN SELECT RAISE(ABORT, 'Intake history must remain'); END")
    else:
        op.execute("CREATE FUNCTION protect_beta_history() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Accounting history is immutable'; END $$")
        for table in ("credit_grants", "usage_events"):
            op.execute(f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION protect_beta_history()")
        op.execute("CREATE FUNCTION protect_beta_counter() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Intake history must remain'; END IF; IF NEW.completed < OLD.completed THEN RAISE EXCEPTION 'Intake count cannot decrease'; END IF; RETURN NEW; END $$")
        op.execute("CREATE TRIGGER beta_counter_monotonic BEFORE UPDATE OR DELETE ON beta_control FOR EACH ROW EXECUTE FUNCTION protect_beta_counter()")


def downgrade():
    raise RuntimeError("Preserve beta membership and ledger history; roll back the application with flags disabled instead.")
