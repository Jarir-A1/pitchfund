"""simpler evaluation lab and Coach: remove the fairness study, the bias probes, the
manual citation audit and pasted Coach drafts

The evaluation lab now runs three checks (consistency, evidence, agreement with the
lecturer's blind marks), and the Coach reads only the team's uploaded proposal. What the
removed features stored is deleted with them:

    user_demographics, fairness_team_groups()      the optional fairness self-declaration
    probe_variants, judge_scores.probe_variant_id  padded and trimmed proposal copies
                                                    (the length probe)
    judge runs of purpose order_probe/length_probe  and their scores
    citation_audits                                 the manual citation audit
    coach_sessions.pending_input                    a pasted draft waiting for the worker

pf_judge_score_gate() no longer reads probe_variants: a verified score always quotes a
submission. uq_judge_scores_task is now simply (run, submission, criterion).

Judge scores are append-only (pf_forbid_update_delete). The probe scores are deleted with
that trigger switched off for the one statement, inside this migration's transaction, so
the rule is back before anything else can run.

downgrade() restores the empty structures from the 0001 definitions; deleted rows cannot
come back.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13 12:00:00.000000
"""
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.security_sql import SECURITY_SQL, run_script

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROBE_PURPOSES = "('order_probe', 'length_probe')"

UPGRADE_SQL = rf"""
DROP FUNCTION IF EXISTS fairness_team_groups(uuid, int);
DROP TABLE IF EXISTS user_demographics;
DROP TABLE IF EXISTS citation_audits;

ALTER TABLE judge_scores DISABLE TRIGGER trg_append_only;
DELETE FROM judge_scores
 WHERE probe_variant_id IS NOT NULL
    OR run_id IN (SELECT id FROM judge_runs WHERE purpose IN {PROBE_PURPOSES});
ALTER TABLE judge_scores ENABLE TRIGGER trg_append_only;
DELETE FROM document_chunks WHERE source_id IN (SELECT id FROM probe_variants);
DELETE FROM judge_runs WHERE purpose IN {PROBE_PURPOSES};

DROP INDEX IF EXISTS uq_judge_scores_task;
ALTER TABLE judge_scores DROP COLUMN probe_variant_id;
CREATE UNIQUE INDEX uq_judge_scores_task ON judge_scores (run_id, submission_id, criterion_id);
DROP TABLE probe_variants;

ALTER TABLE judge_runs DROP CONSTRAINT ck_judge_runs_purpose_valid;
ALTER TABLE judge_runs ADD CONSTRAINT ck_judge_runs_purpose_valid CHECK (purpose IN ('official', 'consistency'));

ALTER TABLE coach_sessions DROP COLUMN pending_input;

CREATE OR REPLACE FUNCTION pf_judge_score_gate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_text text;
  v_rubric text;
  v_cstart int;
  v_cend int;
BEGIN
  IF NEW.status = 'verified' THEN
    SELECT proposal_text INTO v_text FROM submissions WHERE id = NEW.submission_id;
    IF v_text IS NULL OR NEW.char_start < 0 OR NEW.char_end > length(v_text) OR NEW.char_end <= NEW.char_start
       OR substr(v_text, NEW.char_start + 1, NEW.char_end - NEW.char_start) <> NEW.proposal_quote THEN
      RAISE EXCEPTION 'PF_GATE_PROPOSAL: the proposal quotation does not match the stored source text';
    END IF;

    SELECT r.canonical_text, rc.char_start, rc.char_end INTO v_rubric, v_cstart, v_cend
      FROM rubric_criteria rc JOIN rubrics r ON r.id = rc.rubric_id
     WHERE rc.id = NEW.criterion_id;
    IF v_rubric IS NULL OR v_cstart IS NULL OR NEW.rubric_char_start < v_cstart OR NEW.rubric_char_end > v_cend
       OR NEW.rubric_char_end <= NEW.rubric_char_start
       OR substr(v_rubric, NEW.rubric_char_start + 1, NEW.rubric_char_end - NEW.rubric_char_start) <> NEW.rubric_quote THEN
      RAISE EXCEPTION 'PF_GATE_RUBRIC: the rubric quotation does not match the criterion being scored';
    END IF;
    NEW.quote_verified := true;
  ELSE
    NEW.quote_verified := false;
  END IF;
  RETURN NEW;
END $$;
"""


def _from_0001(start: str) -> str:
    """One statement of the 0001 security script (migrations/security_sql.py), from its
    first words up to the end of its $$ body: downgrade() restores exactly that."""
    match = re.search(re.escape(start) + r".*?\$\$;", SECURITY_SQL, flags=re.S)
    if match is None:  # pragma: no cover - the 0001 script is frozen
        raise RuntimeError(f"'{start}' is not in the 0001 security script")
    return match.group(0)


def _tenant_rls(table: str) -> str:
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
CREATE POLICY pf_tenant ON {table}
  USING (owner_lecturer_id = ANY (app_tenant_ids()) AND (app_is_staff() OR campaign_id = ANY (app_campaign_ids())))
  WITH CHECK (owner_lecturer_id = ANY (app_tenant_ids()) AND (app_is_staff() OR campaign_id = ANY (app_campaign_ids())));
CREATE POLICY pf_staff_only ON {table} AS RESTRICTIVE USING (app_is_staff()) WITH CHECK (app_is_staff());
"""


def upgrade() -> None:
    run_script(op, UPGRADE_SQL)


def downgrade() -> None:
    op.add_column('coach_sessions', sa.Column('pending_input', sa.Text(), nullable=True))
    op.execute("ALTER TABLE judge_runs DROP CONSTRAINT ck_judge_runs_purpose_valid")
    op.execute(
        "ALTER TABLE judge_runs ADD CONSTRAINT ck_judge_runs_purpose_valid "
        "CHECK (purpose IN ('official', 'consistency', 'order_probe', 'length_probe'))"
    )
    op.create_table('probe_variants',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('campaign_id', sa.Uuid(), nullable=False),
    sa.Column('owner_lecturer_id', sa.Uuid(), nullable=False),
    sa.Column('base_submission_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('word_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('original', 'padded', 'trimmed')", name=op.f('ck_probe_variants_kind_valid')),
    sa.ForeignKeyConstraint(['base_submission_id'], ['submissions.id'], name=op.f('fk_probe_variants_base_submission_id_submissions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], name=op.f('fk_probe_variants_campaign_id_campaigns'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_lecturer_id'], ['users.id'], name=op.f('fk_probe_variants_owner_lecturer_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_probe_variants'))
    )
    op.create_index(op.f('ix_probe_variants_campaign_id'), 'probe_variants', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_probe_variants_owner_lecturer_id'), 'probe_variants', ['owner_lecturer_id'], unique=False)
    op.drop_index('uq_judge_scores_task', table_name='judge_scores')
    op.add_column('judge_scores', sa.Column('probe_variant_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f('fk_judge_scores_probe_variant_id_probe_variants'), 'judge_scores', 'probe_variants', ['probe_variant_id'], ['id']
    )
    op.create_index('uq_judge_scores_task', 'judge_scores', ['run_id', 'submission_id', 'criterion_id', sa.literal_column("coalesce(probe_variant_id, '00000000-0000-0000-0000-000000000000'::uuid)")], unique=True)
    op.create_table('citation_audits',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('score_id', sa.Uuid(), nullable=False),
    sa.Column('campaign_id', sa.Uuid(), nullable=False),
    sa.Column('owner_lecturer_id', sa.Uuid(), nullable=False),
    sa.Column('auditor_id', sa.Uuid(), nullable=False),
    sa.Column('verdict', sa.String(length=20), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("verdict IN ('supports', 'partial', 'does_not_support')", name=op.f('ck_citation_audits_verdict_valid')),
    sa.ForeignKeyConstraint(['auditor_id'], ['users.id'], name=op.f('fk_citation_audits_auditor_id_users')),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], name=op.f('fk_citation_audits_campaign_id_campaigns'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_lecturer_id'], ['users.id'], name=op.f('fk_citation_audits_owner_lecturer_id_users')),
    sa.ForeignKeyConstraint(['score_id'], ['judge_scores.id'], name=op.f('fk_citation_audits_score_id_judge_scores')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_citation_audits')),
    sa.UniqueConstraint('score_id', 'auditor_id', name=op.f('uq_citation_audits_score_id_auditor_id'))
    )
    op.create_index(op.f('ix_citation_audits_campaign_id'), 'citation_audits', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_citation_audits_owner_lecturer_id'), 'citation_audits', ['owner_lecturer_id'], unique=False)
    op.create_index(op.f('ix_citation_audits_score_id'), 'citation_audits', ['score_id'], unique=False)
    op.create_table('user_demographics',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('language_background', sa.String(length=24), nullable=False),
    sa.Column('residency', sa.String(length=24), nullable=False),
    sa.Column('consented_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("language_background IN ('english_first', 'english_additional', 'prefer_not')", name=op.f('ck_user_demographics_language_background_valid')),
    sa.CheckConstraint("residency IN ('domestic', 'international', 'prefer_not')", name=op.f('ck_user_demographics_residency_valid')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_demographics_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_user_demographics'))
    )
    run_script(op, "\n".join([
        _tenant_rls("probe_variants"),
        _tenant_rls("citation_audits"),
        "CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON probe_variants "
        "FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();",
        "ALTER TABLE user_demographics ENABLE ROW LEVEL SECURITY;",
        "CREATE POLICY pf_own_row ON user_demographics USING (user_id = app_user_id()) WITH CHECK (user_id = app_user_id());",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON probe_variants, citation_audits, user_demographics TO pitchfund_app;",
        _from_0001("CREATE OR REPLACE FUNCTION fairness_team_groups("),
        "REVOKE ALL ON FUNCTION fairness_team_groups(uuid, int) FROM PUBLIC;",
        "GRANT EXECUTE ON FUNCTION fairness_team_groups(uuid, int) TO pitchfund_app;",
        _from_0001("CREATE OR REPLACE FUNCTION pf_judge_score_gate()"),
    ]))
