"""campaign deletion by the lecturer, and deletion after the retention period

A lecturer may delete a campaign at any stage. The data notice also promises that a
campaign's data is deleted `retention_days` after it is archived, and the worker now keeps
that promise. Both use one database function, so the rules live in one place.

    pf_purge_campaign(campaign)   SECURITY DEFINER. Allowed only for the owning lecturer's
                                  context (or a background job acting for that tenant).
                                  Returns the stored file keys (the caller deletes the
                                  files after commit), then deletes the campaign's queued
                                  jobs, its ledger and the campaign row; every other
                                  campaign table follows through ON DELETE CASCADE.
    pf_forbid_update_delete()     the append-only trigger now lets exactly that function
                                  delete rows of the campaign it is purging: the
                                  transaction-local setting pf.purge_campaign must name the
                                  row's campaign AND the statement must run as the
                                  function's owner, never as the application role. UPDATE
                                  stays forbidden, and the audit log is never deleted: its
                                  hash chain keeps the record that the campaign existed
                                  and who deleted it.
    pf_expired_campaigns()        SECURITY DEFINER, background jobs only: archived campaigns
                                  whose retention period has ended.
    campaigns.cloned_from_id      keeps the id of the campaign it was copied from, but no
                                  longer as a foreign key: deleting a source campaign must
                                  not touch (or be blocked by) the copies, which may be
                                  archived and therefore read-only.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 12:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.security_sql import run_script

revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = r"""
CREATE OR REPLACE FUNCTION pf_forbid_update_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- The one exception: pf_purge_campaign() deleting the campaign it was asked to delete.
  IF TG_OP = 'DELETE' AND TG_TABLE_NAME <> 'audit_log'
     AND current_user <> 'pitchfund_app'
     AND NULLIF(current_setting('pf.purge_campaign', true), '') = OLD.campaign_id::text THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION 'PF_APPEND_ONLY: rows in % are append-only (attempted %)', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'P0001';
END $$;

CREATE OR REPLACE FUNCTION pf_purge_campaign(p_campaign uuid) RETURNS SETOF text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_owner uuid;
BEGIN
  SELECT owner_lecturer_id INTO v_owner FROM campaigns WHERE id = p_campaign FOR UPDATE;
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'PF_NOT_FOUND: campaign % does not exist', p_campaign USING ERRCODE = 'P0001';
  END IF;
  -- Only the owning lecturer, or a background job acting for that lecturer's tenant.
  IF NOT (app_is_staff() AND v_owner = ANY (app_tenant_ids())) THEN
    RAISE EXCEPTION 'PF_FORBIDDEN: this campaign cannot be deleted in the current context' USING ERRCODE = 'P0001';
  END IF;
  PERFORM set_config('pf.purge_campaign', p_campaign::text, true);
  RETURN QUERY
    SELECT storage_key::text FROM rubrics WHERE campaign_id = p_campaign AND storage_key IS NOT NULL
    UNION SELECT storage_key::text FROM briefs WHERE campaign_id = p_campaign AND storage_key IS NOT NULL
    UNION SELECT proposal_storage_key::text FROM submissions
           WHERE campaign_id = p_campaign AND proposal_storage_key IS NOT NULL
    UNION SELECT slides_storage_key::text FROM submissions
           WHERE campaign_id = p_campaign AND slides_storage_key IS NOT NULL;
  DELETE FROM jobs WHERE campaign_id = p_campaign;
  DELETE FROM ledger_entries WHERE campaign_id = p_campaign;   -- no cascade from campaigns: explicit
  DELETE FROM campaigns WHERE id = p_campaign;                 -- every other table cascades
  PERFORM set_config('pf.purge_campaign', '', true);
END $$;

CREATE OR REPLACE FUNCTION pf_expired_campaigns()
RETURNS TABLE (id uuid, owner_lecturer_id uuid, title text, archived_at timestamptz, retention_days int)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF app_role() <> 'system' THEN
    RAISE EXCEPTION 'PF_FORBIDDEN: only background jobs may list expired campaigns' USING ERRCODE = 'P0001';
  END IF;
  RETURN QUERY
    SELECT c.id, c.owner_lecturer_id, c.title::text, c.archived_at, c.retention_days
      FROM campaigns c
     WHERE c.status = 'archived' AND c.archived_at IS NOT NULL
       AND c.archived_at + make_interval(days => c.retention_days) < now()
     ORDER BY c.archived_at;
END $$;

REVOKE ALL ON FUNCTION pf_purge_campaign(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION pf_expired_campaigns() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION pf_purge_campaign(uuid) TO pitchfund_app;
GRANT EXECUTE ON FUNCTION pf_expired_campaigns() TO pitchfund_app;
"""

# The 0001 definition (migrations/security_sql.py), restored by downgrade().
DOWNGRADE_SQL = r"""
DROP FUNCTION IF EXISTS pf_expired_campaigns();
DROP FUNCTION IF EXISTS pf_purge_campaign(uuid);
CREATE OR REPLACE FUNCTION pf_forbid_update_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'PF_APPEND_ONLY: rows in % are append-only (attempted %)', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'P0001';
END $$;
"""


def upgrade() -> None:
    op.drop_constraint(op.f('fk_campaigns_cloned_from_id_campaigns'), 'campaigns', type_='foreignkey')
    run_script(op, UPGRADE_SQL)


def downgrade() -> None:
    run_script(op, DOWNGRADE_SQL)
    # NOT VALID: copies of a deleted campaign keep their dangling id (archived rows are read-only).
    op.execute(sa.text(
        "ALTER TABLE campaigns ADD CONSTRAINT fk_campaigns_cloned_from_id_campaigns "
        "FOREIGN KEY (cloned_from_id) REFERENCES campaigns (id) NOT VALID"
    ))
