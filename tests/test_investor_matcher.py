"""Part 7 investor matcher (tests 11-16)."""
from matching.investors import match_investor
from matching_helpers import db, fund, investor  # noqa: F401


def test_11_account_number_wins_when_name_differs(db):
    f = fund(db, "Granite Peak Capital Partners III")
    a = investor(db, "Alder Family Trust", "ACC-1001", holds=[f])
    r = match_investor("Alder Fam. Trst (old name)", "acc 1001", f.id, db)
    assert (r.status, r.entity_id, r.method) == ("matched", a.id, "account_number")


def test_12_last_comma_first_matches_in_fund(db):
    f = fund(db, "Granite Peak Capital Partners III")
    j = investor(db, "John Doe", holds=[f])
    r = match_investor("Doe, John", None, f.id, db)
    assert (r.status, r.entity_id, r.method) == ("matched", j.id, "exact_name")


def test_13_two_john_does_in_fund_are_ambiguous(db):
    # investors.name is unique, so the two "John Doe"s are stored as different
    # spellings that normalize to the same name.
    f = fund(db, "Granite Peak Capital Partners III")
    a = investor(db, "John Doe", holds=[f])
    b = investor(db, "Doe, John", holds=[f])
    r = match_investor("JOHN DOE", None, f.id, db)
    assert r.status == "ambiguous" and r.entity_id is None
    assert {c.id for c in r.candidates} == {a.id, b.id}


def test_14_account_and_name_point_to_different_investors(db):
    f = fund(db, "Granite Peak Capital Partners III")
    a = investor(db, "Alder Family Trust", "ACC-1001", holds=[f])
    b = investor(db, "Birchwood Foundation", "ACC-1002", holds=[f])
    r = match_investor("Birchwood Foundation", "ACC-1001", f.id, db)
    assert r.status == "ambiguous" and r.conflict is True and r.entity_id is None
    assert {c.id for c in r.candidates} == {a.id, b.id}
    assert "Alder Family Trust" in r.note and "Birchwood Foundation" in r.note


def test_15_account_owner_does_not_hold_fund(db):
    f = fund(db, "Granite Peak Capital Partners III")
    other = fund(db, "Northbridge Real Assets Fund IV")
    investor(db, "Alder Family Trust", holds=[f])
    c = investor(db, "Cedar Street Holdings LLC", "ACC-1003", holds=[other])
    r = match_investor("Alder Family Trust", "ACC-1003", f.id, db)
    assert r.status == "ambiguous" and r.entity_id is None and r.conflict is False
    assert [x.id for x in r.candidates] == [c.id]
    assert "does not hold" in r.note


def test_16_name_not_in_fund_not_found(db):
    f = fund(db, "Granite Peak Capital Partners III")
    other = fund(db, "Northbridge Real Assets Fund IV")
    investor(db, "Alder Family Trust", holds=[f])
    investor(db, "Foxglove Partners LP", holds=[other])
    r = match_investor("Foxglove Partners LP", None, f.id, db)
    assert (r.status, r.entity_id) == ("not_found", None)
