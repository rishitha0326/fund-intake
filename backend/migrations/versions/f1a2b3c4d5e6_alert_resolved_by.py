"""alert resolved_by

Part 11: POST /alerts/{id}/resolve needs X-Reviewer and stores the name in
alerts.resolved_by. Written by hand as a plain ALTER TABLE ADD/DROP COLUMN
(no batch rebuild), like 064bf3ff7d45.

Revision ID: f1a2b3c4d5e6
Revises: da81e3d0e7e7
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'da81e3d0e7e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE alerts ADD COLUMN resolved_by VARCHAR")


def downgrade() -> None:
    op.execute("ALTER TABLE alerts DROP COLUMN resolved_by")
