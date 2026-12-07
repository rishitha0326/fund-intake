"""End-to-end: upload, process, review, post, and see the dashboard change (Part 11).

The tests share one backend and database for the session and run in file
order. test_8 (empty state) is defined first because it needs the fresh
database; the others build on each other the way an advisor would work.
Expected amounts come from the fixture's expected dict, never from the page.
"""
from __future__ import annotations

import re
from decimal import Decimal

from playwright.sync_api import Page, expect

from fixtures import GOLDEN_FIXTURES, make_unsupported_letter_fixture

PIPELINE_TIMEOUT = 60_000  # ms; the page itself gives up after 60 s


def usd(amount: Decimal) -> str:
    return f"${amount:,.2f}"


def expected_of(name: str) -> dict:
    return GOLDEN_FIXTURES[name]()[1]


def write_fixture(fixture_dir, name: str) -> tuple:
    pdf, expected = GOLDEN_FIXTURES[name]()
    path = fixture_dir / f"{name}.pdf"
    path.write_bytes(pdf)
    return path, expected


def upload(page: Page, path) -> tuple:
    """Upload one file on the Upload page; returns (row locator, result text) once it finishes."""
    page.goto("/#/upload")
    page.get_by_test_id("file-input").set_input_files(str(path))
    row = page.get_by_test_id("upload-row").first
    expect(row).to_have_attribute("data-filename", path.name)
    expect(row.get_by_test_id("upload-result-text")).to_be_visible(timeout=PIPELINE_TIMEOUT)
    return row, row.get_by_test_id("upload-result-text").inner_text()


def doc_id_from(row) -> int:
    href = row.get_by_test_id("upload-result-link").get_attribute("href")
    return int(re.search(r"(\d+)$", href).group(1))


def open_review(page: Page, doc_id: int) -> None:
    page.goto(f"/#/review/{doc_id}")
    expect(page.get_by_test_id("review-title")).to_be_visible()


def txn_row(page: Page, type_: str):
    return page.locator(f"[data-testid=txn-row][data-type={type_}]")


def tile_value(page: Page, name: str):
    return page.get_by_test_id(f"tile-{name}-value").first


# ---- 8 (runs first: needs the fresh database) ----------------------------------

def test_8_empty_state_on_fresh_database(page: Page, api):
    assert api("/dashboard")["posted_row_count"] == 0
    page.goto("/#/dashboard")
    empty = page.get_by_test_id("dashboard-empty")
    expect(empty).to_be_visible()
    expect(empty).to_contain_text("No posted transactions yet")
    expect(page.get_by_test_id("last-updated")).to_contain_text("never")


# ---- 1 ---------------------------------------------------------------------------

def test_1_upload_flow_and_duplicate(reviewer_page: Page, fixture_dir, api):
    page = reviewer_page
    path, _ = write_fixture(fixture_dir, "capital_call_granite")

    row, result = upload(page, path)
    assert result in ("Ready for review", "Needs review"), result
    assert api(f"/documents/{doc_id_from(row)}")["doc_type"] == "capital_call"

    row, result = upload(page, path)
    assert result == "Already uploaded"
    expect(row.get_by_test_id("upload-result-link")).to_contain_text("Existing document")


# ---- 2 ---------------------------------------------------------------------------

def test_2_unsupported_upload_is_not_imported(reviewer_page: Page, fixture_dir):
    path = fixture_dir / "investor_letter.pdf"
    path.write_bytes(make_unsupported_letter_fixture())
    row, result = upload(reviewer_page, path)
    assert result == "Not imported"
    detail = row.get_by_test_id("upload-result-detail")
    expect(detail).to_be_visible()
    assert len(detail.inner_text().strip(" ·")) > 5  # the reason from the unsupported_document alert


# ---- 3 ---------------------------------------------------------------------------

def test_3_review_and_post(reviewer_page: Page, api):
    page = reviewer_page
    page.goto("/#/review")
    item = page.locator("[data-testid=queue-item][data-filename='capital_call_granite.pdf']")
    expect(item).to_be_visible()
    doc_id = int(item.get_attribute("data-doc-id"))
    item.click()
    expect(page.get_by_test_id("review-title")).to_have_text("capital_call_granite.pdf")

    for type_ in ("capital_call", "fee"):
        row = txn_row(page, type_)
        expect(row).to_have_attribute("data-status", "draft")
        row.get_by_test_id("approve-btn").click()
        expect(page.get_by_test_id("review-message")).to_contain_text("Posted")
        expect(page.get_by_test_id("review-error")).to_have_count(0)

    # The document is now fully reviewed (the page may have moved on); reopen it.
    open_review(page, doc_id)
    for type_ in ("capital_call", "fee"):
        expect(txn_row(page, type_)).to_have_attribute("data-status", "posted")
        expect(txn_row(page, type_).get_by_test_id("txn-status")).to_have_text("Posted")
    rows = api(f"/documents/{doc_id}/transactions")
    assert sorted((t["type"], t["status"], t["posted_by"]) for t in rows) == [
        ("capital_call", "posted", "E2E Reviewer"), ("fee", "posted", "E2E Reviewer")]


# ---- 4 ---------------------------------------------------------------------------

def test_4_dashboard_reflects_the_post(page: Page):
    # docs/metrics.md: Called capital = posted capital_call rows only; fees have their
    # own tile. The capital call row approved in step 3 is total_called_amount less
    # the fee line items (the notice total is fee-inclusive).
    expected = expected_of("capital_call_granite")
    fees = sum(Decimal(i["amount"]) for i in expected["line_items"] if i["item_type"] == "fee")
    called = Decimal(expected["fields"]["total_called_amount"]) - fees
    page.goto("/#/dashboard")
    expect(tile_value(page, "called")).to_have_text(usd(called))   # $100,000.00
    expect(tile_value(page, "fees")).to_have_text(usd(fees))
    expect(page.get_by_test_id("dashboard-empty")).to_have_count(0)
    expect(page.get_by_test_id("last-updated")).not_to_contain_text("never")


# ---- 5 ---------------------------------------------------------------------------

def test_5_rejected_row_does_not_count(reviewer_page: Page, fixture_dir, api):
    page = reviewer_page
    path, expected = write_fixture(fixture_dir, "distribution_granite")
    row, result = upload(page, path)
    assert result in ("Ready for review", "Needs review"), result
    doc_id = doc_id_from(row)

    called_items = expected_of("capital_call_granite")["line_items"]
    fees_before = sum(Decimal(i["amount"]) for i in called_items if i["item_type"] == "fee")
    rejected_fee = sum(Decimal(i["amount"]) for i in expected["line_items"] if i["item_type"] == "fee")
    gross = Decimal(expected["fields"]["gross_distribution_amount"])

    open_review(page, doc_id)
    fee = txn_row(page, "fee")
    fee.get_by_test_id("reject-btn").click()
    fee.get_by_test_id("reject-reason").fill("Fee offset already booked by the administrator")
    fee.get_by_test_id("reject-confirm").click()
    expect(fee).to_have_attribute("data-status", "rejected")
    expect(page.get_by_test_id("review-message")).to_contain_text("Rejected")

    txn_row(page, "distribution").get_by_test_id("approve-btn").click()
    expect(txn_row(page, "distribution")).to_have_attribute("data-status", "posted")

    page.goto("/#/dashboard")
    expect(tile_value(page, "distributed")).to_have_text(usd(gross))
    # The rejected fee is not in the Fees tile: still only the step 3 fee.
    expect(tile_value(page, "fees")).to_have_text(usd(fees_before))
    assert rejected_fee > 0
    assert api("/dashboard")["firm"]["by_currency"]["USD"]["fees"] == f"{fees_before:.2f}"


# ---- 6 ---------------------------------------------------------------------------

def test_6_resolve_unmatched_fund_alert(page: Page, fixture_dir, api):
    # No saved reviewer: every write needs one (Part 15), so the upload asks for the
    # name first; this test enters it in the top bar.
    path, _ = write_fixture(fixture_dir, "capital_call_cedar")  # its fund is not in the seed
    page.goto("/#/upload")
    page.get_by_test_id("file-input").set_input_files(str(path))
    expect(page.get_by_test_id("upload-reviewer-needed")).to_contain_text("Enter your name")
    expect(page.get_by_test_id("upload-row")).to_have_count(0)
    page.get_by_test_id("reviewer-input").fill("Dana Reviewer")
    page.get_by_test_id("reviewer-save").click()
    row, result = upload(page, path)
    assert result == "Needs review"
    expect(row.get_by_test_id("upload-result-detail")).to_contain_text("Fund not recognized")
    doc_id = doc_id_from(row)
    [alert] = [a for a in api(f"/alerts?document_id={doc_id}&type=fund_unmatched")]

    page.goto("/#/alerts")
    alert_row = page.locator(f"[data-testid=alert-row][data-alert-id='{alert['id']}']")
    expect(alert_row.get_by_test_id("alert-type")).to_have_text("Fund not recognized")

    alert_row.get_by_test_id("alert-resolve").click()

    expect(alert_row).to_have_count(0)
    page.get_by_test_id("show-resolved").check()
    resolved = page.locator(f"[data-testid=resolved-alert-row][data-alert-id='{alert['id']}']")
    expect(resolved).to_be_visible()
    expect(resolved.get_by_test_id("alert-resolved-by")).to_contain_text("Dana Reviewer")
    [stored] = [a for a in api(f"/alerts?document_id={doc_id}&include_resolved=true") if a["id"] == alert["id"]]
    assert stored["resolved_by"] == "Dana Reviewer" and stored["resolved_at"]


# ---- 7 ---------------------------------------------------------------------------

def test_7_keyboard_approve_posts_once(reviewer_page: Page, fixture_dir, api):
    page = reviewer_page
    path, expected = write_fixture(fixture_dir, "statement_granite")
    row, _ = upload(page, path)
    doc_id = doc_id_from(row)

    open_review(page, doc_id)
    stmt = page.get_by_test_id("stmt-row").first
    expect(stmt).to_have_attribute("data-status", "draft")
    stmt.click()
    expect(stmt).to_have_attribute("aria-selected", "true")
    page.keyboard.press("a")
    expect(page.get_by_test_id("review-message")).to_contain_text("Posted")

    [posted] = api(f"/documents/{doc_id}/statements")
    assert posted["status"] == "posted" and posted["posted_by"] == "E2E Reviewer"
    assert posted["ending_capital"] == expected["fields"]["ending_capital_amount"]

    # Same row again (reopen: a fully reviewed document moves the page on).
    open_review(page, doc_id)
    stmt = page.get_by_test_id("stmt-row").first
    expect(stmt).to_have_attribute("data-status", "posted")
    stmt.click()
    page.keyboard.press("a")
    expect(page.get_by_test_id("review-message")).to_contain_text("already posted")
    [again] = api(f"/documents/{doc_id}/statements")
    assert again["posted_at"] == posted["posted_at"]
    assert api("/dashboard")["posted_row_count"] == 4  # call + fee + distribution + this statement
