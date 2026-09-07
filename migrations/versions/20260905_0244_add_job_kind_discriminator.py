"""add job kind discriminator

Revision ID: 4ba8de24e7da
Revises: 30e8e5630df0
Create Date: 2026-09-05 02:44:13.392293
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '4ba8de24e7da'
down_revision: Union[str, None] = '30e8e5630df0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    values = ('clip', 'faceless', 'ranking')
    if bind.dialect.name == 'postgresql':
        postgresql.ENUM(*values, name='job_kind').create(bind, checkfirst=True)
        job_kind = postgresql.ENUM(*values, name='job_kind', create_type=False)
    else:
        job_kind = sa.Enum(*values, name='job_kind')

    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('kind', job_kind, server_default='clip', nullable=False))
        batch_op.create_index(batch_op.f('ix_jobs_kind'), ['kind'], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_jobs_kind'))
        batch_op.drop_column('kind')
    if bind.dialect.name == 'postgresql':
        postgresql.ENUM(name='job_kind').drop(bind, checkfirst=True)
