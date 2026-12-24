"""account lifecycle: PENDING -> ACTIVE / REJECTED, ACTIVE <-> SUSPENDED; administrator invitations"""

from alembic import op

revision = "0003"
down_revision = "0002"

UP = """
ALTER TABLE bn.app_user
  ADD COLUMN status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','ACTIVE','REJECTED','SUSPENDED')),
  ADD COLUMN contact_name text, ADD COLUMN licence_no text,
  ADD COLUMN reviewed_by uuid REFERENCES bn.app_user, ADD COLUMN reviewed_at timestamptz, ADD COLUMN review_note text;
UPDATE bn.app_user SET status = CASE WHEN is_active THEN 'ACTIVE' ELSE 'PENDING' END;
ALTER TABLE bn.app_user DROP COLUMN is_active;
CREATE INDEX app_user_status_ix ON bn.app_user (status, created_at);
-- Organisations that signed themselves up count nationally only once somebody has checked them.
ALTER TABLE bn.hospital ADD COLUMN is_verified boolean NOT NULL DEFAULT true;
ALTER TABLE bn.blood_bank ADD COLUMN is_verified boolean NOT NULL DEFAULT true;

CREATE TABLE bn.admin_invite (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text NOT NULL, token_hash bytea NOT NULL UNIQUE,
  invited_by uuid NOT NULL REFERENCES bn.app_user, expires_at timestamptz NOT NULL, used_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now());

CREATE FUNCTION bn.user_status_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status <> OLD.status AND NOT (
      (OLD.status='PENDING' AND NEW.status IN ('ACTIVE','REJECTED')) OR (OLD.status='REJECTED' AND NEW.status='ACTIVE') OR
      (OLD.status='ACTIVE' AND NEW.status='SUSPENDED') OR (OLD.status='SUSPENDED' AND NEW.status='ACTIVE')) THEN
    RAISE EXCEPTION 'account is already %', lower(OLD.status) USING ERRCODE='BN001'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER user_status_guard BEFORE UPDATE ON bn.app_user FOR EACH ROW EXECUTE FUNCTION bn.user_status_guard();

GRANT UPDATE (status,reviewed_by,reviewed_at,review_note) ON bn.app_user TO bn_app;
GRANT UPDATE (is_verified) ON bn.hospital, bn.blood_bank TO bn_app;
GRANT SELECT, INSERT ON bn.admin_invite TO bn_app;
GRANT UPDATE (used_at) ON bn.admin_invite TO bn_app;
"""


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(UP)


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute("""
      DROP TRIGGER user_status_guard ON bn.app_user; DROP FUNCTION bn.user_status_guard(); DROP TABLE bn.admin_invite;
      ALTER TABLE bn.app_user ADD COLUMN is_active boolean NOT NULL DEFAULT true;
      UPDATE bn.app_user SET is_active = (status='ACTIVE');
      ALTER TABLE bn.app_user DROP COLUMN status, DROP COLUMN contact_name, DROP COLUMN licence_no, DROP COLUMN reviewed_by, DROP COLUMN reviewed_at, DROP COLUMN review_note;
      ALTER TABLE bn.hospital DROP COLUMN is_verified; ALTER TABLE bn.blood_bank DROP COLUMN is_verified;
      GRANT UPDATE (is_active) ON bn.app_user TO bn_app;""")
