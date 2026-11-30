"""campaign activity counters for the pulse endpoint (live updates without a socket)

Semester 2 moved the web layer to Flask, which runs on gunicorn and later on AWS Lambda:
neither keeps a long-lived Server-Sent Events connection or a LISTEN connection per
process. Live updates therefore became POLLING: the browser asks
GET /api/campaigns/{id}/pulse every few seconds and refetches a view when a counter moved.

    campaign_activity    one row per campaign, a counter per kind of change. Every
                         events.publish(...) call bumps the counters INSIDE the transaction of
                         the change, so a counter moves exactly when the change becomes
                         visible (commit), and a rolled-back change never moves it.
                         `funding_listed_seq` counts only funding changes of teams listed for
                         external investors (FR20: investors never learn about a
                         low-visibility team, not even that someone backed it), and
                         `team_submission_seq` keeps one submission counter per team, so a
                         student only sees uploads of their own team (FR6).
    pf_campaign_activity_bump(campaign, type, team)
                         SECURITY DEFINER: participants may bump the counters of a campaign
                         they act in (an investment) but never write the table directly.

Row-level security: the same two layers as every tenant table (the owning lecturer;
participants of the campaign). The pulse view decides per viewer which counters to return.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01 10:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations.security_sql import run_script

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COUNTERS = ("seq", "funding_seq", "funding_listed_seq", "lifecycle_seq", "submission_seq", "judge_seq",
            "results_seq", "settings_seq")

SECURITY = r"""
ALTER TABLE campaign_activity ENABLE ROW LEVEL SECURITY;
CREATE POLICY pf_tenant ON campaign_activity
  USING (owner_lecturer_id = ANY (app_tenant_ids())
         AND (app_is_staff() OR campaign_id = ANY (app_campaign_ids())));
-- Read-only for the application role: counters move only through the function below.
GRANT SELECT ON campaign_activity TO pitchfund_app;
REVOKE INSERT, UPDATE, DELETE ON campaign_activity FROM pitchfund_app;

CREATE OR REPLACE FUNCTION pf_campaign_activity_bump(p_campaign uuid, p_type text, p_team uuid)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_owner uuid;
  v_listed boolean := true;
  v_team text := p_team::text;
BEGIN
  SELECT owner_lecturer_id INTO v_owner FROM campaigns WHERE id = p_campaign;
  -- Only for a campaign the caller may see (its own tenant); anything else is ignored.
  IF v_owner IS NULL OR NOT (v_owner = ANY (app_tenant_ids())) THEN
    RETURN;
  END IF;
  IF p_type = 'funding' AND p_team IS NOT NULL THEN
    SELECT NOT low_visibility INTO v_listed FROM teams WHERE id = p_team;
    v_listed := COALESCE(v_listed, true);
  END IF;
  INSERT INTO campaign_activity AS a (campaign_id, owner_lecturer_id) VALUES (p_campaign, v_owner)
    ON CONFLICT (campaign_id) DO NOTHING;
  UPDATE campaign_activity AS a SET
    seq = a.seq + 1,
    funding_seq = a.funding_seq + (p_type = 'funding')::int,
    funding_listed_seq = a.funding_listed_seq + (p_type = 'funding' AND v_listed)::int,
    lifecycle_seq = a.lifecycle_seq + (p_type = 'lifecycle')::int,
    submission_seq = a.submission_seq + (p_type = 'submission')::int,
    judge_seq = a.judge_seq + (p_type = 'judge_progress')::int,
    results_seq = a.results_seq + (p_type = 'results')::int,
    settings_seq = a.settings_seq + (p_type = 'settings')::int,
    team_submission_seq = CASE
      WHEN p_type = 'submission' AND p_team IS NOT NULL THEN
        jsonb_set(a.team_submission_seq, ARRAY[v_team],
                  to_jsonb(COALESCE((a.team_submission_seq ->> v_team)::bigint, 0) + 1))
      ELSE a.team_submission_seq END,
    updated_at = now()
  WHERE a.campaign_id = p_campaign;
END $$;
REVOKE ALL ON FUNCTION pf_campaign_activity_bump(uuid, text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION pf_campaign_activity_bump(uuid, text, uuid) TO pitchfund_app;
"""


def upgrade() -> None:
    op.create_table(
        'campaign_activity',
        sa.Column('campaign_id', sa.Uuid(), nullable=False),
        sa.Column('owner_lecturer_id', sa.Uuid(), nullable=False),
        *[sa.Column(name, sa.BigInteger(), server_default='0', nullable=False) for name in COUNTERS],
        sa.Column('team_submission_seq', postgresql.JSONB(astext_type=sa.Text()),
                  server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], name=op.f('fk_campaign_activity_campaign_id_campaigns'),
                                ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_lecturer_id'], ['users.id'],
                                name=op.f('fk_campaign_activity_owner_lecturer_id_users')),
        sa.PrimaryKeyConstraint('campaign_id', name=op.f('pk_campaign_activity')),
    )
    run_script(op, SECURITY)
    # Existing campaigns start at zero.
    op.execute(
        "INSERT INTO campaign_activity (campaign_id, owner_lecturer_id) SELECT id, owner_lecturer_id FROM campaigns"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS pf_campaign_activity_bump(uuid, text, uuid)")
    op.drop_table('campaign_activity')
