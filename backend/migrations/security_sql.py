"""Database-level integrity rules for PitchFund (used by migration 0001).

These rules are the reason the platform's guarantees are "structural rather than
procedural" (IR 3.9): they hold even if application code has a bug.

  1. pitchfund_app role + grants          the API runs as a role WITHOUT BYPASSRLS
  2. row-level security                   per-lecturer isolation (NFR1) plus
                                          per-campaign and per-team layers
  3. append-only triggers                 ledger, judge scores, overrides, audit log
  4. ledger validation trigger            balance >= 0, per-team cap, no self-investment,
                                          funding window, wallet row lock (NFR2)
  5. evidence gate trigger                a verified score's quotations must equal the
                                          stored source text at the stored offsets (FR24)
  6. immutability guards                  scored proposal text and confirmed rubric text
                                          can never change
  7. lifecycle guard                      only the permitted campaign transitions
  8. hash-chained audit log               audit_append() / audit_verify_chain() (FR31)
  9. privileged read helpers              memberships, join codes, admin counts and the
                                          k-anonymous fairness aggregate (NFR6)
"""

import re


def split_sql(script: str) -> list[str]:
    """Split a SQL script into single statements.

    asyncpg runs one statement per call, so the script is split on semicolons that are
    outside single-quoted strings, $tag$-quoted bodies and -- comments.
    """
    statements: list[str] = []
    buf: list[str] = []
    i, n = 0, len(script)
    in_single = False
    dollar_tag: str | None = None
    while i < n:
        ch = script[i]
        if dollar_tag is not None:
            if script.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
            else:
                buf.append(ch)
                i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if script.startswith("--", i):
            newline = script.find("\n", i)
            i = n if newline == -1 else newline
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == "$":
            match = re.match(r"\$[A-Za-z_]*\$", script[i:])
            if match:
                dollar_tag = match.group(0)
                buf.append(dollar_tag)
                i += len(dollar_tag)
                continue
        if ch == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def run_script(op, script: str) -> None:  # noqa: ANN001 - alembic.op proxy
    for statement in split_sql(script):
        op.execute(statement)


TENANT_TABLES = (
    "campaigns",
    "rubrics",
    "rubric_criteria",
    "briefs",
    "notice_acknowledgements",
    "teams",
    "team_members",
    "submissions",
    "document_chunks",
    "probe_variants",
    "wallets",
    "ledger_entries",
    "coach_sessions",
    "coach_hints",
    "judge_runs",
    "judge_scores",
    "score_overrides",
    "awards",
    "lecturer_marks",
    "citation_audits",
)

APPEND_ONLY_TABLES = ("ledger_entries", "judge_scores", "score_overrides", "audit_log")


def _tenant_policies() -> str:
    parts: list[str] = []
    for table in TENANT_TABLES:
        campaign_col = "id" if table == "campaigns" else "campaign_id"
        parts.append(
            f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
-- Layer 1 (NFR1): rows of other lecturers are invisible.
-- Layer 2: students and investors only see the campaigns they take part in.
CREATE POLICY pf_tenant ON {table}
  USING (owner_lecturer_id = ANY (app_tenant_ids())
         AND (app_is_staff() OR {campaign_col} = ANY (app_campaign_ids())))
  WITH CHECK (owner_lecturer_id = ANY (app_tenant_ids())
         AND (app_is_staff() OR {campaign_col} = ANY (app_campaign_ids())));
"""
        )
    return "\n".join(parts)


SECURITY_SQL = r"""
-- =========================================================================
-- 1. Restricted application role
-- =========================================================================
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pitchfund_app') THEN
    CREATE ROLE pitchfund_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END $$;
-- The login role used by the API must be able to SET ROLE pitchfund_app.
GRANT pitchfund_app TO CURRENT_USER;

GRANT USAGE ON SCHEMA public TO pitchfund_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO pitchfund_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pitchfund_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO pitchfund_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO pitchfund_app;

-- Append-only tables: the application role may insert but never update or delete.
REVOKE UPDATE, DELETE ON ledger_entries, judge_scores, score_overrides FROM pitchfund_app;
-- The audit log is written only through audit_append().
REVOKE INSERT, UPDATE, DELETE ON audit_log FROM pitchfund_app;
-- Platform tables the API never deletes from.
REVOKE DELETE ON users FROM pitchfund_app;

-- =========================================================================
-- 2. Context helpers read by the row-level security policies
-- =========================================================================
CREATE OR REPLACE FUNCTION app_uuid_array_setting(p_name text) RETURNS uuid[]
LANGUAGE sql STABLE AS $$
  SELECT COALESCE(NULLIF(current_setting(p_name, true), ''), '{}')::uuid[]
$$;

CREATE OR REPLACE FUNCTION app_tenant_ids() RETURNS uuid[]
LANGUAGE sql STABLE AS $$ SELECT app_uuid_array_setting('app.tenant_ids') $$;

CREATE OR REPLACE FUNCTION app_campaign_ids() RETURNS uuid[]
LANGUAGE sql STABLE AS $$ SELECT app_uuid_array_setting('app.campaign_ids') $$;

CREATE OR REPLACE FUNCTION app_team_ids() RETURNS uuid[]
LANGUAGE sql STABLE AS $$ SELECT app_uuid_array_setting('app.team_ids') $$;

CREATE OR REPLACE FUNCTION app_user_id() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;

CREATE OR REPLACE FUNCTION app_role() RETURNS text
LANGUAGE sql STABLE AS $$ SELECT COALESCE(NULLIF(current_setting('app.role', true), ''), 'anonymous') $$;

-- Lecturers and background jobs are "staff": the campaign and team layers do not apply.
CREATE OR REPLACE FUNCTION app_is_staff() RETURNS boolean
LANGUAGE sql STABLE AS $$ SELECT app_role() IN ('lecturer', 'system') $$;
""" + _tenant_policies() + r"""

-- =========================================================================
-- 3. Extra restrictive layers (combined with pf_tenant using AND)
-- =========================================================================
-- Layer 3 (FR6): coaching is private to the team that asked for it.
CREATE POLICY pf_team_private ON coach_sessions AS RESTRICTIVE
  USING (app_is_staff() OR team_id = ANY (app_team_ids()))
  WITH CHECK (app_is_staff() OR team_id = ANY (app_team_ids()));
CREATE POLICY pf_team_private ON coach_hints AS RESTRICTIVE
  USING (app_is_staff() OR team_id = ANY (app_team_ids()))
  WITH CHECK (app_is_staff() OR team_id = ANY (app_team_ids()));

-- Rubric scores: a student sees only their own team's scores, and only once results are
-- published; investors never see any (IR 3.6.1: an external investor may not read the
-- assessment of a team).
CREATE OR REPLACE FUNCTION app_campaign_published(p_campaign uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM campaigns c WHERE c.id = p_campaign AND c.status IN ('published', 'archived')
                 AND c.published_at IS NOT NULL)
$$;
REVOKE ALL ON FUNCTION app_campaign_published(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_campaign_published(uuid) TO pitchfund_app;

CREATE POLICY pf_scores_private ON judge_scores AS RESTRICTIVE
  USING (app_is_staff() OR (app_role() = 'student' AND team_id = ANY (app_team_ids())
                            AND app_campaign_published(campaign_id)));
CREATE POLICY pf_scores_private ON score_overrides AS RESTRICTIVE
  USING (app_is_staff() OR (app_role() = 'student' AND team_id = ANY (app_team_ids())
                            AND app_campaign_published(campaign_id)));
-- FR29: an award row is a proposal until a human confirms it. Participants can only ever
-- read published rows.
CREATE POLICY pf_awards_published ON awards AS RESTRICTIVE
  USING (app_is_staff() OR published_at IS NOT NULL);

-- Participant writes are limited to their own team and their own wallet.
CREATE POLICY pf_team_write ON submissions AS RESTRICTIVE FOR INSERT
  WITH CHECK (app_is_staff() OR team_id = ANY (app_team_ids()));
CREATE POLICY pf_team_update ON submissions AS RESTRICTIVE FOR UPDATE
  USING (app_is_staff() OR team_id = ANY (app_team_ids()));
CREATE POLICY pf_staff_write ON teams AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_team_update ON teams AS RESTRICTIVE FOR UPDATE
  USING (app_is_staff() OR id = ANY (app_team_ids()));
CREATE POLICY pf_staff_write ON team_members AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_update ON team_members AS RESTRICTIVE FOR UPDATE USING (app_is_staff());
CREATE POLICY pf_staff_write ON wallets AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_update ON wallets AS RESTRICTIVE FOR UPDATE USING (app_is_staff());
CREATE POLICY pf_own_wallet ON ledger_entries AS RESTRICTIVE FOR INSERT
  WITH CHECK (app_is_staff() OR EXISTS (SELECT 1 FROM wallets w WHERE w.id = wallet_id AND w.user_id = app_user_id()));
CREATE POLICY pf_own_ack ON notice_acknowledgements AS RESTRICTIVE FOR INSERT
  WITH CHECK (app_is_staff() OR user_id = app_user_id());
CREATE POLICY pf_staff_only ON lecturer_marks AS RESTRICTIVE USING (app_is_staff()) WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_only ON citation_audits AS RESTRICTIVE USING (app_is_staff()) WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_only ON probe_variants AS RESTRICTIVE USING (app_is_staff()) WITH CHECK (app_is_staff());

-- Only staff may create or change campaign configuration and rubric data.
CREATE POLICY pf_staff_write ON campaigns AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_update ON campaigns AS RESTRICTIVE FOR UPDATE USING (app_is_staff());
CREATE POLICY pf_staff_write ON rubrics AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON rubric_criteria AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON briefs AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON judge_runs AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON judge_scores AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON score_overrides AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_write ON awards AS RESTRICTIVE FOR INSERT WITH CHECK (app_is_staff());
CREATE POLICY pf_staff_update ON awards AS RESTRICTIVE FOR UPDATE USING (app_is_staff());

-- Self-declared demographics: a user can read and write only their own row.
ALTER TABLE user_demographics ENABLE ROW LEVEL SECURITY;
CREATE POLICY pf_own_row ON user_demographics
  USING (user_id = app_user_id()) WITH CHECK (user_id = app_user_id());

-- FR18: who funded which team is lecturer-only by default. Participants can read only
-- their own wallet and their own ledger rows; everyone else's activity reaches them only
-- as aggregates through campaign_team_totals() / team_backers() below.
CREATE POLICY pf_own_wallet_read ON wallets AS RESTRICTIVE FOR SELECT
  USING (app_is_staff() OR user_id = app_user_id());
CREATE POLICY pf_own_ledger_read ON ledger_entries AS RESTRICTIVE FOR SELECT
  USING (app_is_staff() OR EXISTS (SELECT 1 FROM wallets w WHERE w.id = wallet_id AND w.user_id = app_user_id()));

-- Audit log: lecturers read their own tenant's chain; platform rows only admins.
-- Participants never read audit rows (they could reveal other people's investments).
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY pf_audit_read ON audit_log FOR SELECT
  USING ((owner_lecturer_id = ANY (app_tenant_ids()) AND app_is_staff())
     OR (owner_lecturer_id IS NULL AND app_role() = 'admin'));

-- =========================================================================
-- 4. Append-only enforcement
-- =========================================================================
CREATE OR REPLACE FUNCTION pf_forbid_update_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'PF_APPEND_ONLY: rows in % are append-only (attempted %)', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'P0001';
END $$;

CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();
CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON judge_scores
  FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();
CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON score_overrides
  FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();
CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();

-- =========================================================================
-- 5. Ledger validation (IR 3.6.3, Figure 53). Runs inside the inserting transaction.
-- =========================================================================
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

CREATE TRIGGER trg_ledger_validate BEFORE INSERT ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION pf_ledger_validate();

-- Derived balances (never stored). security_invoker => RLS of the caller applies.
CREATE VIEW wallet_balances WITH (security_invoker = true) AS
SELECT w.id AS wallet_id, w.campaign_id, w.user_id, w.owner_lecturer_id, w.kind, w.opening_balance,
       COALESCE(SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END), 0)::bigint AS invested,
       (w.opening_balance - COALESCE(SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END), 0))::bigint AS balance
FROM wallets w
LEFT JOIN ledger_entries e ON e.wallet_id = w.id
GROUP BY w.id;
GRANT SELECT ON wallet_balances TO pitchfund_app;

-- =========================================================================
-- 6. Evidence gate (IR 3.7.4, FR23, FR24): a verified score is only accepted if both
--    quotations equal the stored source text, character for character, at the stored
--    offsets, and the rubric quotation lies inside the criterion being scored.
-- =========================================================================
CREATE OR REPLACE FUNCTION pf_judge_score_gate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_text text;
  v_rubric text;
  v_cstart int;
  v_cend int;
BEGIN
  IF NEW.status = 'verified' THEN
    IF NEW.probe_variant_id IS NOT NULL THEN
      SELECT text INTO v_text FROM probe_variants WHERE id = NEW.probe_variant_id;
    ELSE
      SELECT proposal_text INTO v_text FROM submissions WHERE id = NEW.submission_id;
    END IF;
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

CREATE TRIGGER trg_judge_score_gate BEFORE INSERT ON judge_scores
  FOR EACH ROW EXECUTE FUNCTION pf_judge_score_gate();

-- =========================================================================
-- 7. Immutability of scored text
-- =========================================================================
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

CREATE TRIGGER trg_submission_guard BEFORE INSERT OR UPDATE ON submissions
  FOR EACH ROW EXECUTE FUNCTION pf_submission_guard();

CREATE OR REPLACE FUNCTION pf_rubric_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status = 'confirmed' AND NEW.canonical_text IS DISTINCT FROM OLD.canonical_text THEN
    RAISE EXCEPTION 'PF_RUBRIC_IMMUTABLE: a confirmed rubric cannot be edited; upload a new version';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_rubric_guard BEFORE UPDATE ON rubrics
  FOR EACH ROW EXECUTE FUNCTION pf_rubric_guard();

CREATE TRIGGER trg_append_only BEFORE UPDATE OR DELETE ON probe_variants
  FOR EACH ROW EXECUTE FUNCTION pf_forbid_update_delete();

-- =========================================================================
-- 8. Campaign lifecycle guard (IR Figure 3): only permitted transitions.
-- =========================================================================
CREATE OR REPLACE FUNCTION pf_campaign_lifecycle_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
       (OLD.status, NEW.status) IN (
         ('draft', 'open'), ('open', 'funding'), ('funding', 'locked'),
         ('locked', 'funding'),                 -- reopen for investing (audited)
         ('locked', 'review'), ('review', 'published'),
         ('published', 'review'),               -- revise published results (audited)
         ('draft', 'archived'), ('open', 'archived'), ('funding', 'archived'),
         ('locked', 'archived'), ('review', 'archived'), ('published', 'archived')
       )) THEN
    RAISE EXCEPTION 'PF_LIFECYCLE: the transition % -> % is not permitted', OLD.status, NEW.status;
  END IF;
  IF OLD.status = 'archived' AND NEW IS DISTINCT FROM OLD THEN
    RAISE EXCEPTION 'PF_ARCHIVED: an archived campaign is read-only';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_campaign_lifecycle BEFORE UPDATE ON campaigns
  FOR EACH ROW EXECUTE FUNCTION pf_campaign_lifecycle_guard();

-- =========================================================================
-- 9. Hash-chained audit log (FR31, NFR12). One chain per tenant (+ one platform chain).
-- =========================================================================
CREATE OR REPLACE FUNCTION pf_audit_row_hash(
  p_prev text, p_owner uuid, p_campaign uuid, p_actor uuid, p_actor_role text, p_action text,
  p_entity_type text, p_entity_id text, p_payload jsonb, p_created timestamptz
) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT encode(sha256(convert_to(concat_ws('|',
    p_prev, COALESCE(p_owner::text, ''), COALESCE(p_campaign::text, ''), COALESCE(p_actor::text, ''),
    COALESCE(p_actor_role, ''), p_action, COALESCE(p_entity_type, ''), COALESCE(p_entity_id, ''),
    COALESCE(p_payload, '{}'::jsonb)::text,
    to_char(p_created AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US')), 'UTF8')), 'hex')
$$;

CREATE OR REPLACE FUNCTION audit_append(
  p_owner uuid, p_campaign uuid, p_actor uuid, p_actor_role text, p_action text,
  p_entity_type text, p_entity_id text, p_payload jsonb, p_ip text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_prev text;
  v_now timestamptz := date_trunc('microseconds', clock_timestamp());
  v_id bigint;
BEGIN
  -- A caller may only append to a chain it is allowed to see.
  IF p_owner IS NOT NULL AND NOT (p_owner = ANY (app_tenant_ids())) THEN
    RAISE EXCEPTION 'PF_AUDIT_SCOPE: cannot write audit entries for another tenant';
  END IF;
  PERFORM pg_advisory_xact_lock(4242, hashtext(COALESCE(p_owner::text, 'platform')));
  SELECT hash INTO v_prev FROM audit_log
   WHERE owner_lecturer_id IS NOT DISTINCT FROM p_owner ORDER BY id DESC LIMIT 1;
  v_prev := COALESCE(v_prev, repeat('0', 64));
  INSERT INTO audit_log (owner_lecturer_id, campaign_id, actor_user_id, actor_role, action, entity_type,
                         entity_id, payload, ip, created_at, prev_hash, hash)
  VALUES (p_owner, p_campaign, p_actor, p_actor_role, p_action, p_entity_type, p_entity_id,
          COALESCE(p_payload, '{}'::jsonb), p_ip, v_now, v_prev,
          pf_audit_row_hash(v_prev, p_owner, p_campaign, p_actor, p_actor_role, p_action,
                            p_entity_type, p_entity_id, COALESCE(p_payload, '{}'::jsonb), v_now))
  RETURNING id INTO v_id;
  RETURN v_id;
END $$;

-- Returns the id of the first row whose hash or link is wrong, or NULL if the chain is intact.
CREATE OR REPLACE FUNCTION audit_verify_chain(p_owner uuid)
RETURNS TABLE (checked bigint, first_broken_id bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  r audit_log%ROWTYPE;
  v_prev text := repeat('0', 64);
  v_count bigint := 0;
BEGIN
  IF NOT ((p_owner IS NOT NULL AND p_owner = ANY (app_tenant_ids()) AND app_is_staff())
          OR (p_owner IS NULL AND app_role() = 'admin')) THEN
    RAISE EXCEPTION 'PF_AUDIT_SCOPE: not permitted';
  END IF;
  FOR r IN SELECT * FROM audit_log WHERE owner_lecturer_id IS NOT DISTINCT FROM p_owner ORDER BY id LOOP
    v_count := v_count + 1;
    IF r.prev_hash <> v_prev OR r.hash <> pf_audit_row_hash(r.prev_hash, r.owner_lecturer_id, r.campaign_id,
         r.actor_user_id, r.actor_role, r.action, r.entity_type, r.entity_id, r.payload, r.created_at) THEN
      checked := v_count; first_broken_id := r.id; RETURN NEXT; RETURN;
    END IF;
    v_prev := r.hash;
  END LOOP;
  checked := v_count; first_broken_id := NULL; RETURN NEXT;
END $$;

-- =========================================================================
-- 10. Privileged read helpers (SECURITY DEFINER, narrow and self-checking)
-- =========================================================================
-- Memberships of the CURRENT user only (never a parameter, so it cannot be used to probe others).
CREATE OR REPLACE FUNCTION app_user_memberships()
RETURNS TABLE (tenant_ids uuid[], campaign_ids uuid[], team_ids uuid[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  WITH me AS (SELECT app_user_id() AS uid),
  m AS (
    SELECT w.owner_lecturer_id AS owner, w.campaign_id, NULL::uuid AS team_id
      FROM wallets w, me WHERE w.user_id = me.uid AND w.revoked_at IS NULL
    UNION
    SELECT tm.owner_lecturer_id, tm.campaign_id, tm.team_id
      FROM team_members tm JOIN teams t ON t.id = tm.team_id, me
     WHERE tm.user_id = me.uid AND tm.removed_at IS NULL AND t.removed_at IS NULL
  )
  SELECT COALESCE(array_agg(DISTINCT owner), '{}'),
         COALESCE(array_agg(DISTINCT campaign_id), '{}'),
         COALESCE(array_agg(DISTINCT team_id) FILTER (WHERE team_id IS NOT NULL), '{}')
    FROM m
$$;

-- Resolve a team join code for a signed-in student (FR5). Reveals only names and status.
CREATE OR REPLACE FUNCTION lookup_join_code(p_code text)
RETURNS TABLE (team_id uuid, campaign_id uuid, owner_lecturer_id uuid, team_name text,
               campaign_title text, campaign_status text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT t.id, t.campaign_id, t.owner_lecturer_id, t.name, c.title, c.status
    FROM teams t JOIN campaigns c ON c.id = t.campaign_id
   WHERE app_user_id() IS NOT NULL AND upper(t.join_code) = upper(trim(p_code)) AND t.removed_at IS NULL
$$;

-- Counts only, for the admin dashboard. Admins never see campaign content.
CREATE OR REPLACE FUNCTION admin_platform_stats()
RETURNS TABLE (lecturer_id uuid, campaigns bigint, live_campaigns bigint, archived_campaigns bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF app_role() <> 'admin' THEN
    RAISE EXCEPTION 'PF_ADMIN_ONLY: not permitted';
  END IF;
  RETURN QUERY
    SELECT c.owner_lecturer_id, count(*), count(*) FILTER (WHERE c.status IN ('open', 'funding')),
           count(*) FILTER (WHERE c.status = 'archived')
      FROM campaigns c GROUP BY c.owner_lecturer_id;
END $$;

-- Fairness audit (NFR6). Individual demographics never leave the database: this returns
-- one majority label per team, and replaces any label held by fewer than p_min_teams
-- teams with 'suppressed' (k-anonymity).
CREATE OR REPLACE FUNCTION fairness_team_groups(p_campaign uuid, p_min_teams int DEFAULT 3)
RETURNS TABLE (team_id uuid, language_group text, residency_group text, declared_members int, team_size int)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app_is_staff() OR NOT EXISTS (
       SELECT 1 FROM campaigns c WHERE c.id = p_campaign AND c.owner_lecturer_id = ANY (app_tenant_ids())) THEN
    RAISE EXCEPTION 'PF_FAIRNESS_SCOPE: not permitted';
  END IF;
  RETURN QUERY
  WITH m AS (
    SELECT tm.team_id AS tid, d.language_background AS lb, d.residency AS rs
      FROM team_members tm
      JOIN teams t ON t.id = tm.team_id AND t.removed_at IS NULL
      LEFT JOIN user_demographics d ON d.user_id = tm.user_id
     WHERE tm.campaign_id = p_campaign AND tm.removed_at IS NULL
  ), per_team AS (
    SELECT m.tid,
      count(*)::int AS size,
      count(*) FILTER (WHERE m.lb IN ('english_first', 'english_additional'))::int AS lb_declared,
      count(*) FILTER (WHERE m.lb = 'english_first')::int AS lb_first,
      count(*) FILTER (WHERE m.lb = 'english_additional')::int AS lb_add,
      count(*) FILTER (WHERE m.rs IN ('domestic', 'international'))::int AS rs_declared,
      count(*) FILTER (WHERE m.rs = 'domestic')::int AS rs_dom,
      count(*) FILTER (WHERE m.rs = 'international')::int AS rs_int
    FROM m GROUP BY m.tid
  ), labelled AS (
    SELECT p.tid, p.size, GREATEST(p.lb_declared, p.rs_declared) AS declared,
      CASE WHEN p.lb_declared = 0 THEN 'undeclared'
           WHEN p.lb_first * 2 > p.lb_declared THEN 'english_first'
           WHEN p.lb_add * 2 > p.lb_declared THEN 'english_additional'
           ELSE 'mixed' END AS lg,
      CASE WHEN p.rs_declared = 0 THEN 'undeclared'
           WHEN p.rs_dom * 2 > p.rs_declared THEN 'domestic'
           WHEN p.rs_int * 2 > p.rs_declared THEN 'international'
           ELSE 'mixed' END AS rg
    FROM per_team p
  )
  SELECT l.tid,
         CASE WHEN count(*) OVER (PARTITION BY l.lg) < p_min_teams THEN 'suppressed' ELSE l.lg END,
         CASE WHEN count(*) OVER (PARTITION BY l.rg) < p_min_teams THEN 'suppressed' ELSE l.rg END,
         l.declared, l.size
    FROM labelled l;
END $$;

-- Funding totals per team (FR17). Lecturers always get numbers. Participants of the
-- campaign get numbers only when the lecturer's visibility setting allows it right now;
-- otherwise total and backers are NULL and totals_visible is false.
CREATE OR REPLACE FUNCTION campaign_team_totals(p_campaign uuid)
RETURNS TABLE (team_id uuid, total bigint, backers int, investments int, totals_visible boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  c campaigns%ROWTYPE;
  v_staff boolean := app_is_staff();
  v_visible boolean;
  v_count int;
BEGIN
  SELECT * INTO c FROM campaigns WHERE id = p_campaign AND owner_lecturer_id = ANY (app_tenant_ids());
  IF NOT FOUND OR NOT (v_staff OR p_campaign = ANY (app_campaign_ids())) THEN
    RAISE EXCEPTION 'PF_SCOPE: not a participant of this campaign';
  END IF;
  SELECT count(*) INTO v_count FROM ledger_entries e
   WHERE e.campaign_id = p_campaign AND e.entry_type = 'INVEST'
     AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reversal_of = e.id);
  v_visible := v_staff OR CASE c.funding_visibility
      WHEN 'live' THEN true
      WHEN 'lecturer_only' THEN false
      WHEN 'revealed_at_close' THEN c.status IN ('locked', 'review', 'published', 'archived')
      WHEN 'hidden_until_threshold' THEN v_count >= c.funding_threshold
                                         OR c.status IN ('locked', 'review', 'published', 'archived')
      ELSE false END;
  RETURN QUERY
  WITH net AS (
    SELECT e.team_id AS tid, e.wallet_id,
           SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END) AS amount
      FROM ledger_entries e WHERE e.campaign_id = p_campaign
     GROUP BY e.team_id, e.wallet_id
  )
  SELECT t.id,
         CASE WHEN v_visible THEN COALESCE(SUM(n.amount), 0)::bigint END,
         CASE WHEN v_visible THEN COUNT(n.wallet_id) FILTER (WHERE n.amount > 0)::int END,
         CASE WHEN v_visible THEN v_count END,
         v_visible
    FROM teams t LEFT JOIN net n ON n.tid = t.id
   WHERE t.campaign_id = p_campaign AND t.removed_at IS NULL
   GROUP BY t.id;
END $$;

-- Named backers of one team (FR18): lecturers always; participants only when the
-- lecturer widened visibility ('team' -> that team's own members, 'everyone' -> all).
CREATE OR REPLACE FUNCTION team_backers(p_team uuid)
RETURNS TABLE (user_id uuid, full_name text, kind text, amount bigint, last_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  t teams%ROWTYPE;
  c campaigns%ROWTYPE;
BEGIN
  SELECT * INTO t FROM teams WHERE id = p_team;
  SELECT * INTO c FROM campaigns WHERE id = t.campaign_id AND owner_lecturer_id = ANY (app_tenant_ids());
  IF NOT FOUND THEN
    RAISE EXCEPTION 'PF_SCOPE: not permitted';
  END IF;
  IF NOT (app_is_staff()
          OR (t.campaign_id = ANY (app_campaign_ids())
              AND (c.backer_visibility = 'everyone'
                   OR (c.backer_visibility = 'team' AND p_team = ANY (app_team_ids()))))) THEN
    RAISE EXCEPTION 'PF_SCOPE: backers of this team are not visible to you';
  END IF;
  RETURN QUERY
  SELECT u.id, u.full_name::text, w.kind::text,
         SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END)::bigint,
         max(e.created_at)
    FROM ledger_entries e
    JOIN wallets w ON w.id = e.wallet_id
    JOIN users u ON u.id = w.user_id
   WHERE e.team_id = p_team
   GROUP BY u.id, u.full_name, w.kind
  HAVING SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END) > 0
   ORDER BY 4 DESC;
END $$;

REVOKE ALL ON FUNCTION campaign_team_totals(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION team_backers(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION campaign_team_totals(uuid) TO pitchfund_app;
GRANT EXECUTE ON FUNCTION team_backers(uuid) TO pitchfund_app;

REVOKE ALL ON FUNCTION audit_append(uuid, uuid, uuid, text, text, text, text, jsonb, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION audit_verify_chain(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION app_user_memberships() FROM PUBLIC;
REVOKE ALL ON FUNCTION lookup_join_code(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION admin_platform_stats() FROM PUBLIC;
REVOKE ALL ON FUNCTION fairness_team_groups(uuid, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_append(uuid, uuid, uuid, text, text, text, text, jsonb, text) TO pitchfund_app;
GRANT EXECUTE ON FUNCTION audit_verify_chain(uuid) TO pitchfund_app;
GRANT EXECUTE ON FUNCTION app_user_memberships() TO pitchfund_app;
GRANT EXECUTE ON FUNCTION lookup_join_code(text) TO pitchfund_app;
GRANT EXECUTE ON FUNCTION admin_platform_stats() TO pitchfund_app;
GRANT EXECUTE ON FUNCTION fairness_team_groups(uuid, int) TO pitchfund_app;
"""


DROP_SECURITY_SQL = r"""
DROP FUNCTION IF EXISTS team_backers(uuid);
DROP FUNCTION IF EXISTS campaign_team_totals(uuid);
DROP VIEW IF EXISTS wallet_balances;
DROP FUNCTION IF EXISTS fairness_team_groups(uuid, int);
DROP FUNCTION IF EXISTS admin_platform_stats();
DROP FUNCTION IF EXISTS lookup_join_code(text);
DROP FUNCTION IF EXISTS app_user_memberships();
DROP FUNCTION IF EXISTS audit_verify_chain(uuid);
DROP FUNCTION IF EXISTS audit_append(uuid, uuid, uuid, text, text, text, text, jsonb, text);
DROP FUNCTION IF EXISTS pf_audit_row_hash(text, uuid, uuid, uuid, text, text, text, text, jsonb, timestamptz);
DROP TRIGGER IF EXISTS trg_campaign_lifecycle ON campaigns;
DROP FUNCTION IF EXISTS pf_campaign_lifecycle_guard();
DROP TRIGGER IF EXISTS trg_rubric_guard ON rubrics;
DROP FUNCTION IF EXISTS pf_rubric_guard();
DROP TRIGGER IF EXISTS trg_submission_guard ON submissions;
DROP FUNCTION IF EXISTS pf_submission_guard();
DROP TRIGGER IF EXISTS trg_judge_score_gate ON judge_scores;
DROP FUNCTION IF EXISTS pf_judge_score_gate();
DROP TRIGGER IF EXISTS trg_ledger_validate ON ledger_entries;
DROP FUNCTION IF EXISTS pf_ledger_validate();
DROP TRIGGER IF EXISTS trg_append_only ON ledger_entries;
DROP TRIGGER IF EXISTS trg_append_only ON judge_scores;
DROP TRIGGER IF EXISTS trg_append_only ON score_overrides;
DROP TRIGGER IF EXISTS trg_append_only ON audit_log;
DROP TRIGGER IF EXISTS trg_append_only ON probe_variants;
DROP FUNCTION IF EXISTS pf_forbid_update_delete();
"""
