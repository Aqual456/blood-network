"""core schema"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    # Raw driver cursor: the file contains '%' and ':' that SQLAlchemy would interpret.
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.get_bind().connection.driver_connection.execute(sql)


def downgrade() -> None:
    op.execute("DROP SCHEMA lab CASCADE")
    op.execute("DROP SCHEMA bn CASCADE")
