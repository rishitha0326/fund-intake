"""pipeline and drafts

Part 8: pipeline progress columns on documents, source_field on transactions,
and draft/posted status on statements.

documents and transactions only gain columns, so they use plain ALTER TABLE
ADD COLUMN (other tables reference both; a rebuild would fail under
PRAGMA foreign_keys=ON once rows exist).

statements is rebuilt by hand: holding_id becomes nullable (a draft statement
from an unmatched document has no holding yet, Part 8 Step 3) and status gets a
named CHECK. Nothing references statements, so dropping and renaming it is
safe with foreign keys on. Every other column and named constraint is kept.

Revision ID: b3c8d1e2f4a5
Revises: 67ffd29b61ff
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b3c8d1e2f4a5'
down_revision: Union[str, Sequence[str], None] = '67ffd29b61ff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DOCUMENT_COLUMNS = (
    "pipeline_step TEXT",  # the step running now, or the last one that ran
    "pipeline_error TEXT",  # message of an uncaught exception (no trace, no key)
    "pipeline_stop_reason TEXT",  # why the pipeline ended early, if it did
    "pipeline_finished_at DATETIME",  # UTC
)
TRANSACTION_COLUMNS = (
    "source_field TEXT",  # extraction field the row came from, e.g. line_items[1]
)

_STATEMENT_COLUMNS = (
    "id, holding_id, document_id, as_of_date, ending_capital_cents, "
    "contributions_to_date_cents, distributions_to_date_cents, created_at, updated_at"
)


def _statements_table(name: str, holding_null: bool, with_status: bool) -> str:
    holding = "INTEGER" if holding_null else "INTEGER NOT NULL"
    status = "\tstatus VARCHAR DEFAULT 'draft' NOT NULL, \n" if with_status else ""
    check = ("\tCONSTRAINT ck_statements_status CHECK (status IN ('draft', 'posted')), \n"
             if with_status else "")
    return f"""CREATE TABLE {name} (
	id INTEGER NOT NULL, 
	holding_id {holding}, 
	document_id INTEGER NOT NULL, 
	as_of_date DATE NOT NULL, 
	ending_capital_cents BIGINT NOT NULL, 
	contributions_to_date_cents BIGINT, 
	distributions_to_date_cents BIGINT, 
{status}	created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
	updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
	CONSTRAINT pk_statements PRIMARY KEY (id), 
{check}	CONSTRAINT fk_statements_document_id_documents FOREIGN KEY(document_id) REFERENCES documents (id), 
	CONSTRAINT fk_statements_holding_id_holdings FOREIGN KEY(holding_id) REFERENCES holdings (id), 
	CONSTRAINT uq_statements_holding_id_as_of_date UNIQUE (holding_id, as_of_date)
)"""


def _rebuild_statements(holding_null: bool, with_status: bool, where: str = "") -> None:
    op.execute(_statements_table("_statements_new", holding_null, with_status))
    op.execute(f"INSERT INTO _statements_new ({_STATEMENT_COLUMNS}) "
               f"SELECT {_STATEMENT_COLUMNS} FROM statements {where}")
    op.execute("DROP TABLE statements")
    op.execute("ALTER TABLE _statements_new RENAME TO statements")


def upgrade() -> None:
    """Upgrade schema."""
    for column in DOCUMENT_COLUMNS:
        op.execute(f"ALTER TABLE documents ADD COLUMN {column}")
    for column in TRANSACTION_COLUMNS:
        op.execute(f"ALTER TABLE transactions ADD COLUMN {column}")
    # Statements that exist before Part 8 came from nowhere but tests/seed; they
    # keep their rows and become drafts (the column default).
    _rebuild_statements(holding_null=True, with_status=True)


def downgrade() -> None:
    """Downgrade schema."""
    # A draft statement without a holding cannot exist before Part 8; drop it.
    _rebuild_statements(holding_null=False, with_status=False, where="WHERE holding_id IS NOT NULL")
    for column in reversed(TRANSACTION_COLUMNS):
        op.execute(f"ALTER TABLE transactions DROP COLUMN {column.split()[0]}")
    for column in reversed(DOCUMENT_COLUMNS):
        op.execute(f"ALTER TABLE documents DROP COLUMN {column.split()[0]}")
