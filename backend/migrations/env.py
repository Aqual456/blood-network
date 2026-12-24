import os

from alembic import context
from sqlalchemy import create_engine

url = os.environ.get("BN_OWNER_DSN", "postgresql://bn_owner:bn_owner_dev@localhost:5432/bloodnet")
engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()
