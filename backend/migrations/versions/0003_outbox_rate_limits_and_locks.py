"""outbox, shared rate limits and campaign row locks in two triggers

Semester 2 hardening, so the API can run on several servers (AWS ECS) and the campaign
lifecycle holds under concurrency:

  1. email_outbox      every email is written to this table inside the transaction that
                       caused it; the background worker sends it after commit (SMTP/Resend)
                       and console mode keeps it for the administrator. Body and link are
                       encrypted at rest (Fernet, key derived from SECRET_KEY) and deleted
                       after sending. Row-level security: anyone may queue, only the
                       administrator and background jobs ("system") may read or change.
  2. rate_limit_hits   the sign-in / sign-up / reset / join-code limiters, shared by every API
                       server. Keys are stored only as an HMAC-SHA256 (no raw emails or IP
                       addresses, PDPA 2010).
  3. pf_ledger_validate() and pf_submission_guard() now read the campaign row FOR SHARE.
                       Before, an investment or an upload racing the lecturer's
                       funding -> locked move read the campaign without a lock, saw "funding"
                       and committed AFTER the campaign had locked (NFR2, FR7). Now the
                       trigger waits for the move and then sees the new status. Everything
                       else in both functions is unchanged (copied from security_sql.py),
                       except that pf_ledger_validate takes the campaign lock BEFORE the
                       wallet lock: one lock order everywhere (campaign, then wallet), which
                       is also the order a lecturer's team removal uses (lock_campaign, then
                       refund rows), so the two can never deadlock.

Migration 0001 is not edited: its definitions are kept below for the downgrade.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 10:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.security_sql import run_script

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# ----------------------------------------------------------------------------- 3. trigger functions
LEDGER_VALIDATE_WITH_LOCK = r"""
CREATE OR REPLACE FUNCTION pf_ledger_validate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  w wallets%ROWTYPE;
  c campaigns%ROWTYPE;
  t teams%ROWTYPE;
  o ledger_entries%ROWTYPE;
  v_spent bigint;
  v_balance bigint;
  v_in_team bigint;
BEGIN
  -- Rule 0 (migration 0003): read the campaign FOR SHARE, and FIRST. A lifecycle move holds
  -- this row FOR UPDATE until it commits, so the entry waits and then checks the NEW status:
  -- an investment can no longer commit after the campaign locked. Campaign before wallet is
  -- the lock order every other writer uses, so this lock cannot cause a deadlock.
  SELECT * INTO c FROM campaigns WHERE id = NEW.campaign_id FOR SHARE;
  -- Rule 1: lock the wallet row BEFORE recomputing the balance, so two concurrent
  -- investments cannot both succeed on the same dollars. The counter bump makes
  -- concurrent writers conflict even under REPEATABLE READ.
  SELECT * INTO w FROM wallets WHERE id = NEW.wallet_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'PF_LEDGER_WALLET: wallet not found';
  END IF;
  UPDATE wallets SET ledger_seq = ledger_seq + 1 WHERE id = NEW.wallet_id;

  IF w.campaign_id <> NEW.campaign_id OR w.owner_lecturer_id <> NEW.owner_lecturer_id THEN
    RAISE EXCEPTION 'PF_LEDGER_SCOPE: the wallet belongs to another campaign';
  END IF;
  SELECT * INTO t FROM teams WHERE id = NEW.team_id;
  IF NOT FOUND OR t.campaign_id <> NEW.campaign_id THEN
    RAISE EXCEPTION 'PF_LEDGER_SCOPE: the team is not part of this campaign';
  END IF;

  IF NEW.entry_type = 'INVEST' THEN
    IF c.status <> 'funding' THEN
      RAISE EXCEPTION 'PF_LEDGER_CLOSED: investing is only possible during the funding window';
    END IF;
    IF w.revoked_at IS NOT NULL THEN
      RAISE EXCEPTION 'PF_LEDGER_REVOKED: this wallet has been withdrawn by the lecturer';
    END IF;
    IF t.removed_at IS NOT NULL THEN
      RAISE EXCEPTION 'PF_LEDGER_SCOPE: the team has been removed';
    END IF;
    -- Rule 4: no self-investment. Checked on team MEMBERSHIP, not on the signed-in account.
    IF EXISTS (SELECT 1 FROM team_members m
               WHERE m.team_id = NEW.team_id AND m.user_id = w.user_id AND m.removed_at IS NULL) THEN
      RAISE EXCEPTION 'PF_SELF_INVEST: a team may not invest in its own submission';
    END IF;
    -- Rule 2a: derived balance may never go below zero.
    SELECT COALESCE(SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END), 0)
      INTO v_spent FROM ledger_entries WHERE wallet_id = NEW.wallet_id;
    v_balance := w.opening_balance - v_spent;
    IF v_balance - NEW.amount < 0 THEN
      RAISE EXCEPTION 'PF_INSUFFICIENT_BALANCE: balance % is below the amount %', v_balance, NEW.amount;
    END IF;
    -- Rule 2b: per-investor, per-team cap set by the lecturer.
    SELECT COALESCE(SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END), 0)
      INTO v_in_team FROM ledger_entries WHERE wallet_id = NEW.wallet_id AND team_id = NEW.team_id;
    IF v_in_team + NEW.amount > c.investment_cap THEN
      RAISE EXCEPTION 'PF_CAP_EXCEEDED: % already placed in this team; the cap is %', v_in_team, c.investment_cap;
    END IF;
  ELSE
    -- Rule 3: a withdrawal is a REVERSAL row that mirrors the original INVEST row.
    SELECT * INTO o FROM ledger_entries WHERE id = NEW.reversal_of;
    IF NOT FOUND OR o.entry_type <> 'INVEST' OR o.wallet_id <> NEW.wallet_id
       OR o.team_id <> NEW.team_id OR o.amount <> NEW.amount THEN
      RAISE EXCEPTION 'PF_REVERSAL_INVALID: a reversal must mirror an existing investment exactly';
    END IF;
    IF c.status NOT IN ('open', 'funding') THEN
      RAISE EXCEPTION 'PF_LEDGER_CLOSED: withdrawals are only possible while funding is open';
    END IF;
  END IF;
  RETURN NEW;
END $$;
"""

SUBMISSION_GUARD_WITH_LOCK = r"""
CREATE OR REPLACE FUNCTION pf_submission_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_status text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    -- FOR SHARE (migration 0003): an upload waits for a lifecycle move in progress and then
    -- checks the new status, so no version can be added after the campaign locked (FR7).
    SELECT status INTO v_status FROM campaigns WHERE id = NEW.campaign_id FOR SHARE;
    IF v_status NOT IN ('open', 'funding') THEN
      RAISE EXCEPTION 'PF_SUBMISSIONS_CLOSED: submissions can only change while the campaign is open (status %)', v_status;
    END IF;
  ELSIF TG_OP = 'UPDATE' THEN
    -- Once a proposal's text is ready it can never change: scores point at its offsets.
    IF OLD.proposal_status = 'ready' AND NEW.proposal_text IS DISTINCT FROM OLD.proposal_text THEN
      RAISE EXCEPTION 'PF_SUBMISSION_IMMUTABLE: upload a new version instead of editing a ready proposal';
    END IF;
  END IF;
  RETURN NEW;
END $$;
"""

# The 0001 definitions (migrations/security_sql.py), restored by downgrade().
LEDGER_VALIDATE_0001 = r"""
CREATE OR REPLACE FUNCTION pf_ledger_validate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  w wallets%ROWTYPE;
  c campaigns%ROWTYPE;
  t teams%ROWTYPE;
  o ledger_entries%ROWTYPE;
  v_spent bigint;
  v_balance bigint;
  v_in_team bigint;
BEGIN
  -- Rule 1: lock the wallet row BEFORE recomputing the balance, so two concurrent
  -- investments cannot both succeed on the same dollars. The counter bump makes
  -- concurrent writers conflict even under REPEATABLE READ.
  SELECT * INTO w FROM wallets WHERE id = NEW.wallet_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'PF_LEDGER_WALLET: wallet not found';
  END IF;
  UPDATE wallets SET ledger_seq = ledger_seq + 1 WHERE id = NEW.wallet_id;

  IF w.campaign_id <> NEW.campaign_id OR w.owner_lecturer_id <> NEW.owner_lecturer_id THEN
    RAISE EXCEPTION 'PF_LEDGER_SCOPE: the wallet belongs to another campaign';
  END IF;
  SELECT * INTO c FROM campaigns WHERE id = NEW.campaign_id;
  SELECT * INTO t FROM teams WHERE id = NEW.team_id;
  IF NOT FOUND OR t.campaign_id <> NEW.campaign_id THEN
    RAISE EXCEPTION 'PF_LEDGER_SCOPE: the team is not part of this campaign';
  END IF;

  IF NEW.entry_type = 'INVEST' THEN
    IF c.status <> 'funding' THEN
      RAISE EXCEPTION 'PF_LEDGER_CLOSED: investing is only possible during the funding window';
    END IF;
    IF w.revoked_at IS NOT NULL THEN
      RAISE EXCEPTION 'PF_LEDGER_REVOKED: this wallet has been withdrawn by the lecturer';
    END IF;
    IF t.removed_at IS NOT NULL THEN
      RAISE EXCEPTION 'PF_LEDGER_SCOPE: the team has been removed';
    END IF;
    -- Rule 4: no self-investment. Checked on team MEMBERSHIP, not on the signed-in account.
    IF EXISTS (SELECT 1 FROM team_members m
               WHERE m.team_id = NEW.team_id AND m.user_id = w.user_id AND m.removed_at IS NULL) THEN
      RAISE EXCEPTION 'PF_SELF_INVEST: a team may not invest in its own submission';
    END IF;
    -- Rule 2a: derived balance may never go below zero.
    SELECT COALESCE(SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END), 0)
      INTO v_spent FROM ledger_entries WHERE wallet_id = NEW.wallet_id;
    v_balance := w.opening_balance - v_spent;
    IF v_balance - NEW.amount < 0 THEN
      RAISE EXCEPTION 'PF_INSUFFICIENT_BALANCE: balance % is below the amount %', v_balance, NEW.amount;
    END IF;
    -- Rule 2b: per-investor, per-team cap set by the lecturer.
    SELECT COALESCE(SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END), 0)
      INTO v_in_team FROM ledger_entries WHERE wallet_id = NEW.wallet_id AND team_id = NEW.team_id;
    IF v_in_team + NEW.amount > c.investment_cap THEN
      RAISE EXCEPTION 'PF_CAP_EXCEEDED: % already placed in this team; the cap is %', v_in_team, c.investment_cap;
    END IF;
  ELSE
    -- Rule 3: a withdrawal is a REVERSAL row that mirrors the original INVEST row.
    SELECT * INTO o FROM ledger_entries WHERE id = NEW.reversal_of;
    IF NOT FOUND OR o.entry_type <> 'INVEST' OR o.wallet_id <> NEW.wallet_id
       OR o.team_id <> NEW.team_id OR o.amount <> NEW.amount THEN
      RAISE EXCEPTION 'PF_REVERSAL_INVALID: a reversal must mirror an existing investment exactly';
    END IF;
    IF c.status NOT IN ('open', 'funding') THEN
      RAISE EXCEPTION 'PF_LEDGER_CLOSED: withdrawals are only possible while funding is open';
    END IF;
  END IF;
  RETURN NEW;
END $$;
"""

SUBMISSION_GUARD_0001 = r"""
CREATE OR REPLACE FUNCTION pf_submission_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_status text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT status INTO v_status FROM campaigns WHERE id = NEW.campaign_id;
    IF v_status NOT IN ('open', 'funding') THEN
      RAISE EXCEPTION 'PF_SUBMISSIONS_CLOSED: submissions can only change while the campaign is open (status %)', v_status;
    END IF;
  ELSIF TG_OP = 'UPDATE' THEN
    -- Once a proposal's text is ready it can never change: scores point at its offsets.
    IF OLD.proposal_status = 'ready' AND NEW.proposal_text IS DISTINCT FROM OLD.proposal_text THEN
      RAISE EXCEPTION 'PF_SUBMISSION_IMMUTABLE: upload a new version instead of editing a ready proposal';
    END IF;
  END IF;
  RETURN NEW;
END $$;
"""

# ----------------------------------------------------------------------------- 1-2. security of the new tables
NEW_TABLES_SECURITY = r"""
-- The email outbox holds other people's (encrypted) invitation and reset links.
ALTER TABLE email_outbox ENABLE ROW LEVEL SECURITY;
-- Any request may queue a message: a sign-up or a password reset is anonymous.
CREATE POLICY pf_outbox_queue ON email_outbox FOR INSERT WITH CHECK (true);
-- Only the administrator (System page, email outbox) and background jobs (sending, purging)
-- may read, update or delete messages.
CREATE POLICY pf_outbox_staff ON email_outbox
  USING (app_role() IN ('admin', 'system'))
  WITH CHECK (app_role() IN ('admin', 'system'));
GRANT SELECT, INSERT, UPDATE, DELETE ON email_outbox TO pitchfund_app;

-- Rate-limit hits are inserted, counted and deleted, never edited.
GRANT SELECT, INSERT, DELETE ON rate_limit_hits TO pitchfund_app;
REVOKE UPDATE ON rate_limit_hits FROM pitchfund_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pitchfund_app;
"""


def upgrade() -> None:
    op.create_table(
        'email_outbox',
        sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('recipient', sa.String(length=320), nullable=False),
        sa.Column('recipient_role', sa.String(length=16), nullable=True),
        sa.Column('subject', sa.String(length=300), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False),
        sa.Column('body_encrypted', sa.Text(), nullable=True),
        sa.Column('link_encrypted', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('invite', 'verify_email', 'reset_password', 'notice')", name=op.f('ck_email_outbox_kind_valid')
        ),
        sa.CheckConstraint(
            "status IN ('console', 'queued', 'sent', 'failed')", name=op.f('ck_email_outbox_status_valid')
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_email_outbox')),
    )
    op.create_index('ix_email_outbox_created_at', 'email_outbox', ['created_at'], unique=False)

    op.create_table(
        'rate_limit_hits',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('limiter', sa.String(length=40), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('hit_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_limit_hits')),
    )
    op.create_index('ix_rate_limit_hits_lookup', 'rate_limit_hits', ['limiter', 'key_hash', 'hit_at'], unique=False)
    op.create_index('ix_rate_limit_hits_expires_at', 'rate_limit_hits', ['expires_at'], unique=False)

    run_script(op, NEW_TABLES_SECURITY)
    run_script(op, LEDGER_VALIDATE_WITH_LOCK)
    run_script(op, SUBMISSION_GUARD_WITH_LOCK)


def downgrade() -> None:
    run_script(op, SUBMISSION_GUARD_0001)
    run_script(op, LEDGER_VALIDATE_0001)
    op.drop_index('ix_rate_limit_hits_expires_at', table_name='rate_limit_hits')
    op.drop_index('ix_rate_limit_hits_lookup', table_name='rate_limit_hits')
    op.drop_table('rate_limit_hits')
    op.drop_index('ix_email_outbox_created_at', table_name='email_outbox')
    op.drop_table('email_outbox')
