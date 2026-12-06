"""ledger aggregates

Part 10: holdings.commitment_amount_cents is renamed to commitment_cents (the
name docs/metrics.md uses), and transactions gets an index on
(holding_id, type, status) for the posted-ledger sums.

Autogenerate saw the rename as drop + add inside a batch rebuild of holdings.
That would lose every commitment and rebuild a table that documents,
transactions and statements reference, so this file is written by hand:

- ALTER TABLE ... RENAME COLUMN (SQLite 3.25+) renames in place: no rebuild,
  data and foreign keys untouched.
- CREATE INDEX on transactions, a plain statement.

Revision ID: da81e3d0e7e7
Revises: adeaf6c0ae9b
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'da81e3d0e7e7'
down_revision: Union[str, Sequence[str], None] = 'adeaf6c0ae9b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX = "ix_transactions_holding_id_type_status"


def upgrade() -> None:
    op.execute("ALTER TABLE holdings RENAME COLUMN commitment_amount_cents TO commitment_cents")
    op.create_index(INDEX, "transactions", ["holding_id", "type", "status"], unique=False)


def downgrade() -> None:
    op.drop_index(INDEX, table_name="transactions")
    op.execute("ALTER TABLE holdings RENAME COLUMN commitment_cents TO commitment_amount_cents")
