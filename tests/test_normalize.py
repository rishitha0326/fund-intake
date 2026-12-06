"""Part 7 normalization (tests 1-5), plus the apostrophe and entity-comma rules."""
from matching.normalize import normalize_account, normalize_fund_name, normalize_name


def test_1_last_comma_first():
    assert normalize_name("Doe, John") == normalize_name("John Doe") == "john doe"


def test_2_honorific_initial_and_suffix():
    assert normalize_name("Mr. John Q. Doe Jr.") == "john q doe"


def test_3_fund_name_trailing_tokens():
    assert normalize_fund_name("Acme Growth Fund, L.P.") == normalize_fund_name("ACME GROWTH FUND") == "acme growth"


def test_4_account_number():
    assert normalize_account("1234-5678") == normalize_account("12345678") == "12345678"
    assert normalize_account("acc 1001") == normalize_account("ACC-1001")


def test_5_unicode_composed_and_decomposed():
    assert normalize_name("Jöhn") == normalize_name("Jöhn")


def test_apostrophes_become_spaces_consistently():
    assert normalize_name("O'Brien") == normalize_name("O’Brien") == normalize_name("O Brien") == "o brien"


def test_entity_suffix_after_comma_is_not_swapped():
    assert normalize_name("Birch Street Holdings, LLC") == "birch street holdings llc"
    assert normalize_name("Doe, John Jr.") == "john doe"


def test_fund_roman_numerals_are_kept():
    assert normalize_fund_name("Growth Fund II") == "growth fund ii"
    assert normalize_fund_name("Granite Peak Capital Partners III, L.P.") == "granite peak capital partners iii"
