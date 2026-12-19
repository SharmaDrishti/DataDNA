"""Create the PostgreSQL laboratory and local development schema."""
from pathlib import Path

from alembic import op

from datadna.db import metadata

revision = "0001"
down_revision = None


def upgrade():
    bind = op.get_bind()
    metadata.create_all(bind)
    if bind.dialect.name == "postgresql":
        sql = Path(__file__).resolve().parents[1] / "postgres.sql"
        bind.exec_driver_sql(sql.read_text())


def downgrade():
    raise RuntimeError("Create a new dedicated DataDNA database to reset its schema.")
