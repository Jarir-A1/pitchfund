"""the Pitch Coach runs as a background job

Until now a Coach request waited for the AI model inside the web request. A free-tier model
can take more than a minute, which is longer than CloudFront (60 s) and API Gateway (29 s)
let a request run, so a slow answer was lost even though the model finished. The web
request now only checks access and the hourly limit, reserves the coach_sessions row and
queues a `coach_request` job; the worker calls the model and stores the result, and the
browser polls GET /api/teams/{team}/coach/sessions/{session}.

    coach_sessions.pending_input        the pasted draft text (already sanitised) while the
                                        request waits for the worker; set to NULL as soon
                                        as the request finishes, so pasted text is never
                                        kept. It stays in coach_sessions, which only the
                                        team can read (RLS layer 3, FR6), and never goes into
                                        jobs.payload, which holds identifiers only.
    coach_sessions.neutralised_passages instruction-like passages replaced in the draft
                                        before the Coach read it (NFR7), shown with the result.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02 12:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('coach_sessions', sa.Column('pending_input', sa.Text(), nullable=True))
    op.add_column(
        'coach_sessions', sa.Column('neutralised_passages', sa.Integer(), server_default='0', nullable=False)
    )


def downgrade() -> None:
    op.drop_column('coach_sessions', 'neutralised_passages')
    op.drop_column('coach_sessions', 'pending_input')
