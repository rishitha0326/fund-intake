"""retrieval index

Part 12: chunks table plus the FTS5 external-content table chunks_fts (columns
text, header; unicode61 tokenizer with remove_diacritics 2) and the standard
triggers that keep it in sync with chunks on insert, update and delete.
Written by hand: autogenerate knows nothing about virtual tables or triggers,
and nothing existing is rebuilt (chunks is new; documents is only referenced).

Revision ID: c7d2e9a1b4f3
Revises: f1a2b3c4d5e6
Create Date: 2026-12-06

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c7d2e9a1b4f3'
down_revision: Union[str, Sequence[str], None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FTS_SQL = (
    """CREATE VIRTUAL TABLE chunks_fts USING fts5(
        text, header,
        content='chunks', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )""",
    """CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
        INSERT INTO chunks_fts(rowid, text, header) VALUES (new.id, new.text, new.header);
    END""",
    """CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, header) VALUES ('delete', old.id, old.text, old.header);
    END""",
    """CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, header) VALUES ('delete', old.id, old.text, old.header);
        INSERT INTO chunks_fts(rowid, text, header) VALUES (new.id, new.text, new.header);
    END""",
)


def upgrade() -> None:
    op.create_table(
        'chunks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('header', sa.Text(), server_default='', nullable=False),
        sa.Column('char_start', sa.Integer(), nullable=True),
        sa.Column('char_end', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=False),
        sa.CheckConstraint('page_number >= 1', name=op.f('ck_chunks_page_number')),
        sa.CheckConstraint('chunk_index >= 0', name=op.f('ck_chunks_chunk_index')),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_chunks_document_id_documents')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_chunks')),
        sa.UniqueConstraint('document_id', 'page_number', 'chunk_index',
                            name=op.f('uq_chunks_document_id_page_number_chunk_index')),
    )
    op.create_index(op.f('ix_chunks_document_id'), 'chunks', ['document_id'], unique=False)
    for statement in FTS_SQL:
        op.execute(statement)
    # Index any pages that already exist? No: chunks need the header from the
    # match, so existing documents are indexed by POST /documents/{id}/index or
    # a reprocess (scripts/reindex_all.py does every document at once).


def downgrade() -> None:
    for trigger in ('chunks_au', 'chunks_ad', 'chunks_ai'):
        op.execute(f'DROP TRIGGER IF EXISTS {trigger}')
    op.execute('DROP TABLE IF EXISTS chunks_fts')
    op.drop_index(op.f('ix_chunks_document_id'), table_name='chunks')
    op.drop_table('chunks')
