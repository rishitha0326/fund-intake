"""document validation

Adds the Part 6 validation columns to documents.

Written by hand as plain ALTER TABLE ADD/DROP COLUMN, like 97a1f106fbe2, so
neither direction can fall back to a batch rebuild of documents (other tables
reference it, and a rebuild fails under PRAGMA foreign_keys=ON once rows exist).
No CHECK constraints are needed: both columns are nullable.

Revision ID: 064bf3ff7d45
Revises: 97a1f106fbe2
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '064bf3ff7d45'
down_revision: Union[str, Sequence[str], None] = '97a1f106fbe2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = (
    "validation_json TEXT",  # ValidationReport.to_dict() as JSON text
    "validated_at DATETIME",  # UTC
)


def upgrade() -> None:
    """Upgrade schema."""
    for column in COLUMNS:
        op.execute(f"ALTER TABLE documents ADD COLUMN {column}")


def downgrade() -> None:
    """Downgrade schema."""
    for column in reversed(COLUMNS):
        op.execute(f"ALTER TABLE documents DROP COLUMN {column.split()[0]}")
