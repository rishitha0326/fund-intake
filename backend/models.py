from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

# Money columns are integer cents (see money.py). Never floats.
DOC_TYPES = ("capital_call", "distribution", "capital_account_statement")
DOC_STATUSES = ("uploaded", "processing", "needs_review", "rejected", "completed")
TXN_TYPES = ("capital_call", "distribution", "fee", "return_of_capital")
TXN_STATUSES = ("draft", "posted", "rejected")
STATEMENT_STATUSES = ("draft", "posted", "rejected")
SEVERITIES = ("info", "warning", "error")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def created_at_col():
    return mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)


def updated_at_col():
    return mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
        nullable=False,
    )


class Fund(Base):
    __tablename__ = "funds"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    aliases: Mapped[str | None] = mapped_column(Text)  # comma-separated
    commitment_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")


class Investor(Base):
    __tablename__ = "investors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    account_number: Mapped[str | None] = mapped_column(String)


class Holding(Base):
    __tablename__ = "holdings"
    __table_args__ = (UniqueConstraint("investor_id", "fund_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    investor_id: Mapped[int] = mapped_column(ForeignKey("investors.id"), nullable=False)
    fund_id: Mapped[int] = mapped_column(ForeignKey("funds.id"), nullable=False)
    commitment_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (
        CheckConstraint("round_type IN ('capital_call', 'distribution')", name="round_type"),
        UniqueConstraint("fund_id", "round_type", "round_number"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    fund_id: Mapped[int] = mapped_column(ForeignKey("funds.id"), nullable=False)
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    round_type: Mapped[str] = mapped_column(String, nullable=False)
    notice_date = mapped_column(Date, nullable=False)
    due_date = mapped_column(Date, nullable=True)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(f"doc_type IS NULL OR {_in('doc_type', DOC_TYPES)}", name="doc_type"),
        CheckConstraint(_in("status", DOC_STATUSES), name="status"),
        CheckConstraint(
            "classification_confidence IS NULL OR "
            "(classification_confidence >= 0 AND classification_confidence <= 1)",
            name="classification_confidence",
        ),
        Index(None, "holding_id"),
        Index(None, "fund_id"),
        Index(None, "fund_id", "holding_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    doc_type: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, nullable=False, default="uploaded")
    holding_id: Mapped[int | None] = mapped_column(ForeignKey("holdings.id"))
    fund_id: Mapped[int | None] = mapped_column(ForeignKey("funds.id"))
    page_count: Mapped[int | None] = mapped_column(Integer)
    storage_path: Mapped[str | None] = mapped_column(String)
    # Classification (Part 4). doc_type holds a supported type only; a model
    # verdict of "unsupported" leaves doc_type NULL and sets status=rejected.
    classification_confidence: Mapped[float | None] = mapped_column(Float)
    classified_by_model: Mapped[str | None] = mapped_column(Text)
    classification_reason: Mapped[str | None] = mapped_column(Text)
    classified_at = mapped_column(DateTime(timezone=True), nullable=True)  # UTC
    # Extraction (Part 5). extraction_json is the validated model output as
    # JSON text (money still as strings); code converts to cents when it uses it.
    extraction_json: Mapped[str | None] = mapped_column(Text)
    extraction_model: Mapped[str | None] = mapped_column(Text)
    extraction_prompt_version: Mapped[str | None] = mapped_column(Text)
    extracted_at = mapped_column(DateTime(timezone=True), nullable=True)  # UTC
    # Validation (Part 6). validation_json is ValidationReport.to_dict() as JSON text.
    validation_json: Mapped[str | None] = mapped_column(Text)
    validated_at = mapped_column(DateTime(timezone=True), nullable=True)  # UTC
    # Matching (Part 7). fund_id and holding_id above are set when matched;
    # match_json is MatchReport.to_dict() as JSON text.
    round_id: Mapped[int | None] = mapped_column(ForeignKey("rounds.id"))
    match_json: Mapped[str | None] = mapped_column(Text)
    matched_at = mapped_column(DateTime(timezone=True), nullable=True)  # UTC
    # Pipeline (Part 8). pipeline_step is written before each step starts, so
    # after a run it names the last step reached ("finish" on a full run).
    pipeline_step: Mapped[str | None] = mapped_column(Text)
    pipeline_error: Mapped[str | None] = mapped_column(Text)  # uncaught exception message only
    pipeline_stop_reason: Mapped[str | None] = mapped_column(Text)  # why it ended early
    pipeline_finished_at = mapped_column(DateTime(timezone=True), nullable=True)  # UTC
    # Part 15: one JSON entry per model call (usage.UsageRecorder). No message content.
    model_usage_json: Mapped[str | None] = mapped_column(Text)
    created_at = created_at_col()
    updated_at = updated_at_col()


class DocumentPage(Base):
    """Text layer of one PDF page. has_text is False for scanned/image-only pages."""

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number"),
        CheckConstraint("page_number >= 1", name="page_number"),
        Index(None, "document_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    has_text: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at = created_at_col()


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint(_in("type", TXN_TYPES), name="type"),
        CheckConstraint(_in("status", TXN_STATUSES), name="status"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence"),
        Index(None, "holding_id", "type", "effective_date"),
        Index(None, "holding_id", "type", "status"),  # Part 10 ledger aggregates
        Index(None, "document_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    holding_id: Mapped[int | None] = mapped_column(ForeignKey("holdings.id"))
    round_id: Mapped[int | None] = mapped_column(ForeignKey("rounds.id"))
    type: Mapped[str] = mapped_column(String, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    effective_date = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft")
    confidence: Mapped[float | None] = mapped_column(Float)
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)
    # Extraction field the row was built from, e.g. "total_called_amount" or "line_items[1]" (Part 8).
    source_field: Mapped[str | None] = mapped_column(Text)
    posted_at = mapped_column(DateTime(timezone=True), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Review (Part 9): who approved or rejected the row, and why it was rejected.
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = created_at_col()
    updated_at = updated_at_col()


class TransactionEdit(Base):
    """One changed field of a draft transaction (Part 9 audit trail). Values are text:
    amounts as "1234.56", dates as ISO, ids as digits, NULL as NULL."""

    __tablename__ = "transaction_edits"
    __table_args__ = (Index(None, "transaction_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_by: Mapped[str] = mapped_column(Text, nullable=False)
    edited_at = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)  # UTC


class Statement(Base):
    __tablename__ = "statements"
    __table_args__ = (
        UniqueConstraint("holding_id", "as_of_date"),
        CheckConstraint(_in("status", STATEMENT_STATUSES), name="status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL only on a draft from a document that has not matched a holding yet (Part 8).
    holding_id: Mapped[int | None] = mapped_column(ForeignKey("holdings.id"), nullable=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    as_of_date = mapped_column(Date, nullable=False)
    ending_capital_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    contributions_to_date_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    distributions_to_date_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft", server_default="draft")
    # Review (Part 9).
    posted_at = mapped_column(DateTime(timezone=True), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = created_at_col()
    updated_at = updated_at_col()


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (CheckConstraint(_in("severity", SEVERITIES), name="severity"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    severity: Mapped[str] = mapped_column(String, nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at = created_at_col()
    updated_at = updated_at_col()
    resolved_at = mapped_column(DateTime(timezone=True), nullable=True)
    # Part 11: the reviewer who resolved it (X-Reviewer).
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)


class Chunk(Base):
    """A searchable piece of one page's text (Part 12). text is exactly
    document_pages.text[char_start:char_end]; header is the document's metadata
    line (fund, investor, type, date), repeated on each chunk so the external
    content FTS5 table chunks_fts (created in the migration with raw SQL, kept in
    sync by triggers) can read both of its columns from this table."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", "chunk_index"),
        CheckConstraint("page_number >= 1", name="page_number"),
        CheckConstraint("chunk_index >= 0", name="chunk_index"),
        Index(None, "document_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)  # 0-based within the page
    text: Mapped[str] = mapped_column(Text, nullable=False)
    header: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    created_at = created_at_col()


# ---- Chat (Part 13) -------------------------------------------------------------------
CHAT_ROLES = ("user", "assistant")


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at = created_at_col()
    created_by: Mapped[str] = mapped_column(Text, nullable=False)  # X-Reviewer


class ChatMessage(Base):
    """One user question or one assistant answer. JSON columns hold text:
    citations_json (list of {document_id, page}), tool_calls_json (tool calls in
    order, model call count, dropped history turns, prompt caching usage),
    grounding_json (the Step 5 check result, always stored)."""

    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(_in("role", CHAT_ROLES), name="role"),
        Index(None, "session_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id"), nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[str | None] = mapped_column(Text)
    tool_calls_json: Mapped[str | None] = mapped_column(Text)
    grounding_json: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)  # uncached input, summed over the turn's model calls
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    # Beyond the Part 13 column list: needed for the usage endpoint's cost estimate
    # (cache tokens are priced differently) and its per-message tool call count.
    tool_call_count: Mapped[int | None] = mapped_column(Integer)
    cache_creation_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_input_tokens: Mapped[int | None] = mapped_column(Integer)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    created_at = created_at_col()


class ChatEvalRun(Base):
    __tablename__ = "chat_eval_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    run_at = mapped_column(DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
    passed: Mapped[int] = mapped_column(Integer, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
