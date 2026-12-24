"""test-only organisations, so live edge-case checks never distort national figures"""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("ALTER TABLE bn.hospital ADD COLUMN is_test boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE bn.blood_bank ADD COLUMN is_test boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE bn.hospital DROP COLUMN is_test")
    op.execute("ALTER TABLE bn.blood_bank DROP COLUMN is_test")
