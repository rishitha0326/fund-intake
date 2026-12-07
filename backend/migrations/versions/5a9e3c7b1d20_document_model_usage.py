"""document model usage

Part 15: documents.model_usage_json holds one entry per model call made for the
document (step, model, token counts, latency_ms, replayed, at). Never any
message content. Plain ALTER TABLE ADD/DROP COLUMN, no batch rebuild (documents
is referenced by other tables).

Revision ID: 5a9e3c7b1d20
Revises: 4f47fe55ba22
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '5a9e3c7b1d20'
down_revision: Union[str, Sequence[str], None] = '4f47fe55ba22'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN model_usage_json TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE documents DROP COLUMN model_usage_json")
