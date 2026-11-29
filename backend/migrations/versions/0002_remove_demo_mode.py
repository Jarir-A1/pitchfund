"""remove demo mode: drop users.demo_key and auth_sessions.impersonated_by

Semester 2 removed the built-in demo mode (one-click demo accounts, account switching and
the guided tour). These two columns only served that feature. The first administrator now
comes from BOOTSTRAP_ADMIN_* settings or `python -m app.cli create-admin`.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-25 15:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f('uq_users_demo_key'), 'users', type_='unique')
    op.drop_column('users', 'demo_key')
    op.drop_column('auth_sessions', 'impersonated_by')


def downgrade() -> None:
    op.add_column('auth_sessions', sa.Column('impersonated_by', sa.Uuid(), nullable=True))
    op.add_column('users', sa.Column('demo_key', sa.String(length=40), nullable=True))
    op.create_unique_constraint(op.f('uq_users_demo_key'), 'users', ['demo_key'])
