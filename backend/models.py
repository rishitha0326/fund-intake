from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def utcnow():
    return datetime.now(timezone.utc)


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
    commitment_amount = mapped_column(Numeric(18, 2), nullable=False)


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (
        CheckConstraint("round_type IN ('capital_call', 'distribution')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    fund_id: Mapped[int] = mapped_column(ForeignKey("funds.id"), nullable=False)
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    round_type: Mapped[str] = mapped_column(String, nullable=False)
    notice_date = mapped_column(Date, nullable=False)
    due_date = mapped_column(Date, nullable=True)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    doc_type: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, nullable=False, default="uploaded")
    holding_id: Mapped[int | None] = mapped_column(ForeignKey("holdings.id"))
    fund_id: Mapped[int | None] = mapped_column(ForeignKey("funds.id"))
    page_count: Mapped[int | None] = mapped_column(Integer)
    storage_path: Mapped[str | None] = mapped_column(String)
    created_at = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint(
            "type IN ('capital_call', 'distribution', 'fee', 'return_of_capital')"
        ),
        CheckConstraint("status IN ('draft', 'posted', 'rejected')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    holding_id: Mapped[int | None] = mapped_column(ForeignKey("holdings.id"))
    round_id: Mapped[int | None] = mapped_column(ForeignKey("rounds.id"))
    type: Mapped[str] = mapped_column(String, nullable=False)
    amount = mapped_column(Numeric(18, 2), nullable=False)
    effective_date = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft")
    confidence: Mapped[float | None] = mapped_column(Float)
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)


class Statement(Base):
    __tablename__ = "statements"
    id: Mapped[int] = mapped_column(primary_key=True)
    holding_id: Mapped[int] = mapped_column(ForeignKey("holdings.id"), nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    as_of_date = mapped_column(Date, nullable=False)
    ending_capital = mapped_column(Numeric(18, 2), nullable=False)
    contributions_to_date = mapped_column(Numeric(18, 2), nullable=True)
    distributions_to_date = mapped_column(Numeric(18, 2), nullable=True)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (CheckConstraint("severity IN ('info', 'warning', 'error')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    severity: Mapped[str] = mapped_column(String, nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at = mapped_column(DateTime(timezone=True), nullable=True)
