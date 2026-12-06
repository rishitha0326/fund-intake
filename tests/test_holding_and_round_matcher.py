"""Part 7 holding and round matchers (tests 17-22), through match_and_record."""
import json
from datetime import date

from sqlalchemy import func, select

from matching.holdings import match_holding
from matching_helpers import db, document, extraction, fund, investor  # noqa: F401
from models import Alert, Round
from services import match_and_record


def record(db, doc, ext):
    doc.extraction_json = json.dumps({k: {"value": v.isoformat() if isinstance(v, date) else v}
                                      for k, v in ext.items()})
    return match_and_record(db, doc)


def test_17_holding_matched(db):
    f = fund(db, "Granite Peak Capital Partners III")
    a = investor(db, "Alder Family Trust", holds=[f])
    r = match_holding(a.id, f.id, db)
    assert r.status == "matched" and r.entity_id is not None


def test_18_holding_not_found_and_alert(db):
    f = fund(db, "Granite Peak Capital Partners III")
    investor(db, "Alder Family Trust")  # no holding
    doc = document(db)
    report = record(db, doc, extraction())
    assert report.steps["holding"].status == "not_found"
    assert doc.holding_id is None and doc.status == "needs_review"
    alerts = db.scalars(select(Alert).where(Alert.document_id == doc.id)).all()
    assert [(a.type, a.severity) for a in alerts] == [("holding_not_found", "warning")]


def test_19_new_round_is_created(db):
    f = fund(db, "Granite Peak Capital Partners III")
    investor(db, "Alder Family Trust", holds=[f])
    doc = document(db)
    record(db, doc, extraction(round_number=4))
    stored = json.loads(doc.match_json)
    assert stored["round_created"] is True
    rnd = db.get(Round, doc.round_id)
    assert (rnd.fund_id, rnd.round_type, rnd.round_number, rnd.notice_date) == \
        (f.id, "capital_call", 4, date(2026, 11, 14))
    assert doc.status == "processing"


def test_20_same_round_same_date_is_reused(db):
    f = fund(db, "Granite Peak Capital Partners III")
    investor(db, "Alder Family Trust", holds=[f])
    first, second = document(db, n=1), document(db, n=2)
    record(db, first, extraction())
    record(db, second, extraction())
    assert first.round_id == second.round_id
    assert json.loads(second.match_json)["round_created"] is False
    assert db.scalar(select(func.count()).select_from(Round)) == 1


def test_21_same_round_different_date_conflicts(db):
    f = fund(db, "Granite Peak Capital Partners III")
    investor(db, "Alder Family Trust", holds=[f])
    first, second = document(db, n=1), document(db, n=2)
    record(db, first, extraction())
    record(db, second, extraction(notice_date=date(2026, 12, 1)))
    assert second.round_id is None and second.status == "needs_review"
    alerts = db.scalars(select(Alert).where(Alert.document_id == second.id)).all()
    assert [(a.type, a.severity) for a in alerts] == [("round_conflict", "error")]
    assert db.get(Round, first.round_id).notice_date == date(2026, 11, 14)  # unchanged


def test_22_statement_does_not_run_round_matcher(db):
    f = fund(db, "Granite Peak Capital Partners III")
    investor(db, "Alder Family Trust", holds=[f])
    doc = document(db, doc_type="capital_account_statement")
    report = record(db, doc, extraction())
    assert "round" not in report.steps and "round" not in report.skipped
    assert doc.round_id is None and doc.holding_id is not None and doc.status == "processing"
    assert db.scalar(select(func.count()).select_from(Round)) == 0
