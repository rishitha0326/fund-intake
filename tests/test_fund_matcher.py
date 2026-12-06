"""Part 7 fund matcher (tests 6-10)."""
from matching.funds import match_fund
from matching_helpers import db, fund  # noqa: F401


def test_6_exact_name(db):
    f = fund(db, "Granite Peak Capital Partners III", "Granite Peak III,GPCP III")
    r = match_fund("Granite Peak Capital Partners III, L.P.", db)
    assert (r.status, r.entity_id, r.method, r.score) == ("matched", f.id, "exact_name", 1.0)


def test_7_alias(db):
    fund(db, "Harborview Growth Equity Fund II", "Harborview II,HGEF II")
    f = fund(db, "Granite Peak Capital Partners III", "Granite Peak III,GPCP III")
    r = match_fund("GPCP III", db)
    assert (r.status, r.entity_id, r.method) == ("matched", f.id, "alias")


def test_8_minor_typo_matches_fuzzy(db):
    f = fund(db, "Granite Peak Capital Partners III")
    fund(db, "Northbridge Real Assets Fund IV")
    r = match_fund("Granite Peak Captial Partners III", db)
    assert (r.status, r.entity_id, r.method) == ("matched", f.id, "fuzzy_name")
    assert r.score >= 0.92


def test_9_names_differing_by_one_word_are_ambiguous(db):
    a = fund(db, "Acme Growth Fund I")
    b = fund(db, "Acme Growth Fund II")
    r = match_fund("Acme Growth Fund", db)
    assert r.status == "ambiguous" and r.entity_id is None
    assert {c.id for c in r.candidates[:2]} == {a.id, b.id}


def test_10_unknown_fund_not_found(db):
    fund(db, "Granite Peak Capital Partners III")
    r = match_fund("Cedar Ridge Infrastructure Fund II LP", db)
    assert (r.status, r.entity_id, r.method) == ("not_found", None, "none")
    assert r.candidates  # still listed for the alert message
