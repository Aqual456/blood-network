"""messages to hospitals, blood banks and the national desk, delivered through n8n"""

from alembic import op

revision = "0005"
down_revision = "0004"

UP = """
CREATE TABLE bn.notification (
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
  event_id uuid NOT NULL, audience text NOT NULL CHECK (audience IN ('HOSPITAL','BLOOD_BANK','NATIONAL','REGION','USER')),
  priority text NOT NULL CHECK (priority IN ('EMERGENCY','HIGH','NORMAL')), kind text NOT NULL,
  recipient_name text NOT NULL, recipient_email text NOT NULL, subject text NOT NULL, body text NOT NULL, is_simulated boolean NOT NULL,
  status text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','SENDING','DELIVERED','FAILED','IN_APP')),
  attempts int NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT now(), last_error text,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(), delivered_at timestamptz,
  UNIQUE (event_id, audience));  -- a redelivered event cannot create a second message
CREATE INDEX notification_due_ix ON bn.notification (next_attempt_at) WHERE status IN ('QUEUED','SENDING');
GRANT SELECT, INSERT ON bn.notification TO bn_app;
GRANT UPDATE (status,attempts,next_attempt_at,last_error,delivered_at) ON bn.notification TO bn_app;
"""


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(UP)


def downgrade() -> None:
    op.execute("DROP TABLE bn.notification")
