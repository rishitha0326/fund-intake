"""review and posting

Part 9: reviewer columns on transactions, the transaction_edits audit table,
and posting/rejection columns on statements.

Autogenerate found the new columns and table but not the statements CHECK
change, so this file is written by hand:

- transactions only gains columns: plain ALTER TABLE ADD COLUMN (documents,
  alerts and now transaction_edits reference it; a rebuild would fail under
  PRAGMA foreign_keys=ON once rows exist).
- transaction_edits is a new table with an index on transaction_id.
- statements is rebuilt by hand (as in b3c8d1e2f4a5): status CHECK now allows
  'rejected' (Part 9 Step 6 rejects statements), and it gains posted_at,
  posted_by, rejected_reason and reviewed_by. Nothing references statements,
  so dropping and renaming it is safe with foreign keys on.

Revision ID: adeaf6c0ae9b
Revises: b3c8d1e2f4a5
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'adeaf6c0ae9b'
down_revision: Union[str, Sequence[str], None] = 'b3c8d1e2f4a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TRANSACTION_COLUMNS = (
    "rejected_reason TEXT",  # why a reviewer rejected the row
    "reviewed_by TEXT",  # reviewer who approved or rejected it (X-Reviewer)
)

_OLD_COLUMNS = (
    "id, holding_id, document_id, as_of_date, ending_capital_cents, "
    "contributions_to_date_cents, distributions_to_date_cents, status, created_at, updated_at"
)


def _statements_table(name: str, part9: bool) -> str:
    statuses = "'draft', 'posted', 'rejected'" if part9 else "'draft', 'posted'"
    review = ("\tposted_at DATETIME, \n\tposted_by TEXT, \n\trejected_reason TEXT, \n\treviewed_by TEXT, \n"
              if part9 else "")
    return f"""CREATE TABLE {name} (
	id INTEGER NOT NULL,
	holding_id INTEGER,
	document_id INTEGER NOT NULL,
	as_of_date DATE NOT NULL,
	ending_capital_cents BIGINT NOT NULL,
	contributions_to_date_cents BIGINT,
	distributions_to_date_cents BIGINT,
	status VARCHAR DEFAULT 'draft' NOT NULL,
{review}	created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
	updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
	CONSTRAINT pk_statements PRIMARY KEY (id),
	CONSTRAINT ck_statements_status CHECK (status IN ({statuses})),
	CONSTRAINT fk_statements_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id),
	CONSTRAINT fk_statements_holding_id_holdings FOREIGN KEY(holding_id) REFERENCES holdings (id),
	CONSTRAINT uq_statements_holding_id_as_of_date UNIQUE (holding_id, as_of_date)
)"""


def _rebuild_statements(part9: bool, where: str = "") -> None:
    columns = _OLD_COLUMNS  # the columns both shapes share
    op.execute(_statements_table("_statements_new", part9))
    op.execute(f"INSERT INTO _statements_new ({columns}) SELECT {columns} FROM statements {where}")
    op.execute("DROP TABLE statements")
    op.execute("ALTER TABLE _statements_new RENAME TO statements")


def upgrade() -> None:
    """Upgrade schema."""
    for column in TRANSACTION_COLUMNS:
        op.execute(f"ALTER TABLE transactions ADD COLUMN {column}")

    op.create_table(
        'transaction_edits',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('transaction_id', sa.Integer(), nullable=False),
        sa.Column('field', sa.Text(), nullable=False),
        sa.Column('old_value', sa.Text(), nullable=True),
        sa.Column('new_value', sa.Text(), nullable=True),
        sa.Column('edited_by', sa.Text(), nullable=False),
        sa.Column('edited_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=False),
        sa.ForeignKeyConstraint(['transaction_id'], ['transactions.id'],
                                name=op.f('fk_transaction_edits_transaction_id_transactions')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_transaction_edits')),
    )
    op.create_index(op.f('ix_transaction_edits_transaction_id'), 'transaction_edits', ['transaction_id'],
                    unique=False)

    # Existing statements keep their rows; the new columns start NULL.
    _rebuild_statements(part9=True)


def downgrade() -> None:
    """Downgrade schema."""
    # A rejected statement cannot exist before Part 9; drop it.
    _rebuild_statements(part9=False, where="WHERE status != 'rejected'")
    op.drop_index(op.f('ix_transaction_edits_transaction_id'), table_name='transaction_edits')
    op.drop_table('transaction_edits')
    for column in reversed(TRANSACTION_COLUMNS):
        op.execute(f"ALTER TABLE transactions DROP COLUMN {column.split()[0]}")
