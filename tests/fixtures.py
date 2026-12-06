"""PDF fixtures generated at test time. No binary PDFs are committed.

Each function returns PDF bytes; tests write them under tmp_path when they need a file.
"""
import io

from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

WIDTH, HEIGHT = letter


def _new_canvas(buf: io.BytesIO) -> canvas.Canvas:
    c = canvas.Canvas(buf, pagesize=letter)
    c.setTitle("fixture")  # keeps output deterministic apart from content
    return c


def make_text_pdf(pages: list[str]) -> bytes:
    """One page per string. Newlines in a string start new lines on that page."""
    buf = io.BytesIO()
    c = _new_canvas(buf)
    for content in pages:
        text = c.beginText(72, HEIGHT - 72)
        text.setFont("Helvetica", 11)
        for line in content.split("\n"):
            text.textLine(line)
        c.drawText(text)
        c.showPage()
    c.save()
    return buf.getvalue()


def make_image_only_pdf(pages: int) -> bytes:
    """Each page holds only an embedded image (a blank PNG) and no text layer."""
    png = io.BytesIO()
    Image.new("RGB", (400, 300), "white").save(png, format="PNG")
    image = ImageReader(io.BytesIO(png.getvalue()))

    buf = io.BytesIO()
    c = _new_canvas(buf)
    for _ in range(pages):
        c.drawImage(image, 72, HEIGHT - 72 - 450, width=WIDTH - 144, height=450)
        c.showPage()
    c.save()
    return buf.getvalue()


# Strings the capital call fixture contains, so tests can assert on them.
CAPITAL_CALL = {
    "fund_name": "Granite Peak Capital Partners III, L.P.",
    "investor_name": "Alder Family Trust",
    "notice_date": "November 14, 2026",
    "due_date": "December 1, 2026",
    "capital_call_amount": "$100,000.00",
    "management_fee": "$6,250.00",
    "total_due": "$106,250.00",
}


def _footer(c: canvas.Canvas, page: int, total: int) -> None:
    c.setFont("Helvetica", 8)
    c.drawString(72, 40, f"Notice Date: {CAPITAL_CALL['notice_date']}")
    c.drawRightString(WIDTH - 72, 40, f"Page {page} of {total}")


def make_capital_call_like_pdf() -> bytes:
    """Two-page capital call notice: header, line-item table, wire page, dated footer."""
    cc = CAPITAL_CALL
    buf = io.BytesIO()
    c = _new_canvas(buf)

    # Page 1: header, greeting, line items.
    y = HEIGHT - 72
    c.setFont("Helvetica-Bold", 14)
    c.drawString(72, y, cc["fund_name"])
    y -= 18
    c.setFont("Helvetica", 11)
    c.drawString(72, y, "CAPITAL CALL NOTICE No. 4")
    y -= 36
    for line in (
        f"To: {cc['investor_name']}",
        "Investor ID: ACC-1001",
        "Commitment: $1,000,000.00",
        "",
        "Dear Limited Partner,",
        "Pursuant to Section 4.2 of the Limited Partnership Agreement, the General",
        "Partner hereby calls capital from each Limited Partner in proportion to its",
        f"Commitment. Your contribution is due on or before {cc['due_date']}.",
    ):
        c.drawString(72, y, line)
        y -= 15

    y -= 20
    c.setFont("Helvetica-Bold", 11)
    c.drawString(72, y, "Description")
    c.drawRightString(WIDTH - 72, y, "Amount (USD)")
    y -= 6
    c.line(72, y, WIDTH - 72, y)
    y -= 16
    c.setFont("Helvetica", 11)
    for label, amount in (
        ("Capital Call for Investments (10.00% of Commitment)", cc["capital_call_amount"]),
        ("Management Fee (Q4 2026)", cc["management_fee"]),
    ):
        c.drawString(72, y, label)
        c.drawRightString(WIDTH - 72, y, amount)
        y -= 16
    c.line(72, y + 4, WIDTH - 72, y + 4)
    y -= 12
    c.setFont("Helvetica-Bold", 11)
    c.drawString(72, y, "Total Amount Due")
    c.drawRightString(WIDTH - 72, y, cc["total_due"])
    _footer(c, 1, 2)
    c.showPage()

    # Page 2: wire instructions and summary.
    y = HEIGHT - 72
    c.setFont("Helvetica-Bold", 12)
    c.drawString(72, y, "Wire Instructions")
    y -= 24
    c.setFont("Helvetica", 11)
    for line in (
        "Bank: Example National Bank",
        "Account Name: Granite Peak Capital Partners III, L.P.",
        "Account Number: XXXXXX0000",
        f"Reference: {cc['investor_name']} / Capital Call No. 4",
        "",
        "Unfunded Commitment after this call: $600,000.00",
        "Cumulative Contributions to date: $400,000.00",
        "",
        "Please contact investor relations with any questions about this notice.",
    ):
        c.drawString(72, y, line)
        y -= 15
    _footer(c, 2, 2)
    c.showPage()
    c.save()
    return buf.getvalue()


# ---- Part 4 classification fixtures ------------------------------------------
# One generator per document type. All reuse make_text_pdf / the capital call
# generator above, so they have real text layers with type-typical wording.

def make_capital_call_fixture() -> bytes:
    """A capital call notice (the Part 3 two-page notice)."""
    return make_capital_call_like_pdf()


def make_distribution_fixture() -> bytes:
    return make_text_pdf([
        "\n".join([
            "Granite Peak Capital Partners III, L.P.",
            "DISTRIBUTION NOTICE No. 2",
            "",
            "To: Alder Family Trust",
            "Investor ID: ACC-1001",
            "Distribution Date: October 30, 2026",
            "",
            "Dear Limited Partner,",
            "The General Partner is pleased to announce a distribution to the Limited",
            "Partners following the sale of the Partnership's interest in Northwind Logistics.",
            "Your pro rata share will be wired to the account on file on the distribution date.",
            "",
            "Description                                   Amount (USD)",
            "Return of Capital                               $40,000.00",
            "Realized Gain                                   $22,500.00",
            "Less: Withholding                                ($1,250.00)",
            "Net Distribution to Investor                    $61,250.00",
            "",
            "Cumulative distributions to date: $135,000.00",
            "No action is required on your part.",
        ]),
    ])


def make_capital_account_statement_fixture() -> bytes:
    return make_text_pdf([
        "\n".join([
            "Granite Peak Capital Partners III, L.P.",
            "STATEMENT OF PARTNER'S CAPITAL ACCOUNT",
            "For the quarter ended September 30, 2026",
            "",
            "Partner: Alder Family Trust",
            "Investor ID: ACC-1001",
            "Commitment: $1,000,000.00",
            "",
            "                                    Quarter        Inception to Date",
            "Beginning capital balance       $412,300.00          $0.00",
            "Contributions                    $50,000.00        $400,000.00",
            "Distributions                   ($25,000.00)      ($135,000.00)",
            "Management fees                  ($6,250.00)       ($48,000.00)",
            "Net realized / unrealized gain   $18,950.00        $233,000.00",
            "Ending capital balance          $450,000.00        $450,000.00",
            "",
            "Unfunded commitment: $600,000.00",
            "This statement is for informational purposes. Values are unaudited.",
        ]),
    ])


def make_unsupported_letter_fixture() -> bytes:
    """A general letter to investors: not a call, distribution, or statement."""
    return make_text_pdf([
        "\n".join([
            "Granite Peak Capital Partners",
            "November 2, 2026",
            "",
            "Dear Investors,",
            "We are writing to share some news about our firm. Effective January 1, 2027,",
            "our investor relations team will move to a new office at 200 Market Street.",
            "We are also pleased to welcome two new partners to the investment committee.",
            "",
            "Our annual meeting will take place in Denver on March 12, 2027. Formal",
            "invitations and a registration link will follow in the coming weeks.",
            "",
            "Thank you for your continued partnership.",
            "",
            "Sincerely,",
            "The Granite Peak Team",
        ]),
    ])


CLASSIFICATION_FIXTURES = {
    "capital_call": make_capital_call_fixture,
    "distribution": make_distribution_fixture,
    "capital_account_statement": make_capital_account_statement_fixture,
    "unsupported": make_unsupported_letter_fixture,
}


# ---- Part 5 golden extraction fixtures ----------------------------------------
# Each generator returns (pdf_bytes, expected). `expected` is the exact ground
# truth drawn into the PDF, in the extraction's normalized form: money as plain
# decimal strings, dates as YYYY-MM-DD, names exactly as printed. The same dicts
# are saved as tests/golden/<name>.json; test_golden_files checks they agree.
# Never edit an expected value to match model output.

def golden_capital_call_granite() -> tuple[bytes, dict]:
    """Two-page notice (the Part 3 layout): capital call line item plus a fee."""
    expected = {
        "doc_type": "capital_call",
        "fields": {
            "fund_name": "Granite Peak Capital Partners III, L.P.",
            "investor_name": "Alder Family Trust",
            "account_number": "ACC-1001",
            "notice_date": "2026-11-14",
            "due_date": "2026-12-01",
            "round_number": 4,
            "commitment_amount": "1000000.00",
            "total_called_amount": "106250.00",
            "currency": "USD",
        },
        "line_items": [
            {"item_type": "capital_call",
             "description": "Capital Call for Investments (10.00% of Commitment)", "amount": "100000.00"},
            {"item_type": "fee", "description": "Management Fee (Q4 2026)", "amount": "6250.00"},
        ],
    }
    return make_capital_call_like_pdf(), expected


def golden_capital_call_cedar() -> tuple[bytes, dict]:
    """A different template: two-column header block, day-month-year dates,
    "USD" before whole-dollar amounts, the fee listed first."""
    expected = {
        "doc_type": "capital_call",
        "fields": {
            "fund_name": "Cedar Ridge Infrastructure Fund II LP",
            "investor_name": "Birch Street Holdings, LLC",
            "account_number": "CRI-2207-B",
            "notice_date": "2026-11-20",
            "due_date": "2026-12-11",
            "round_number": 7,
            "commitment_amount": "750000.00",
            "total_called_amount": "48500.00",
            "currency": "USD",
        },
        "line_items": [
            {"item_type": "fee", "description": "Management Fee - Q1 2027", "amount": "3500.00"},
            {"item_type": "capital_call", "description": "Drawdown for Portfolio Investments", "amount": "45000.00"},
        ],
    }
    buf = io.BytesIO()
    c = _new_canvas(buf)
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(WIDTH / 2, HEIGHT - 60, "DRAWDOWN REQUEST")
    c.setFont("Helvetica", 10)
    c.drawCentredString(WIDTH / 2, HEIGHT - 76, "Cedar Ridge Infrastructure Fund II LP")

    left = [("Investor", "Birch Street Holdings, LLC"), ("Investor Account", "CRI-2207-B"),
            ("Total Commitment", "USD 750,000")]
    right = [("Call Number", "7"), ("Date of Notice", "20 November 2026"), ("Payment Due", "11 December 2026")]
    y = HEIGHT - 120
    for (l_label, l_val), (r_label, r_val) in zip(left, right):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(72, y, l_label)
        c.drawString(330, y, r_label)
        c.setFont("Helvetica", 10)
        c.drawString(72, y - 12, l_val)
        c.drawString(330, y - 12, r_val)
        y -= 34

    y -= 10
    c.setFont("Helvetica", 10)
    for line in (
        "The General Partner requests the following contribution from the Investor.",
        "Amounts are stated in United States dollars.",
    ):
        c.drawString(72, y, line)
        y -= 14

    y -= 16
    c.setFont("Helvetica-Bold", 10)
    c.drawString(72, y, "Item")
    c.drawRightString(WIDTH - 72, y, "Amount")
    y -= 16
    c.setFont("Helvetica", 10)
    for label, amount in (("Management Fee - Q1 2027", "USD 3,500"),
                          ("Drawdown for Portfolio Investments", "USD 45,000")):
        c.drawString(72, y, label)
        c.drawRightString(WIDTH - 72, y, amount)
        y -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawString(72, y - 4, "Total Payable by Investor")
    c.drawRightString(WIDTH - 72, y - 4, "USD 48,500")
    c.setFont("Helvetica", 8)
    c.drawString(72, 50, "Remit by wire to the Fund account referenced in your subscription documents.")
    c.showPage()
    c.save()
    return buf.getvalue(), expected


def golden_distribution_granite() -> tuple[bytes, dict]:
    """Distribution with a return_of_capital line, a gain and a fee offset."""
    expected = {
        "doc_type": "distribution",
        "fields": {
            "fund_name": "Granite Peak Capital Partners III, L.P.",
            "investor_name": "Alder Family Trust",
            "account_number": "ACC-1001",
            "notice_date": "2026-10-23",
            "payment_date": "2026-10-30",
            "round_number": 2,
            "gross_distribution_amount": "62500.00",
            "return_of_capital_amount": "40000.00",
            "net_distribution_amount": "61250.00",
            "currency": "USD",
        },
        "line_items": [
            {"item_type": "return_of_capital", "description": "Return of Capital", "amount": "40000.00"},
            {"item_type": "distribution", "description": "Realized Gain", "amount": "22500.00"},
            {"item_type": "fee", "description": "Management Fee Offset", "amount": "1250.00"},
        ],
    }
    pdf = make_text_pdf([
        "\n".join([
            "Granite Peak Capital Partners III, L.P.",
            "DISTRIBUTION NOTICE No. 2",
            "",
            "Notice Date: October 23, 2026",
            "Payment Date: October 30, 2026",
            "To: Alder Family Trust",
            "Investor ID: ACC-1001",
            "All amounts are in U.S. dollars (USD).",
            "",
            "Dear Limited Partner,",
            "Following the sale of the Partnership's interest in Northwind Logistics, the",
            "General Partner will distribute proceeds to the Limited Partners. Your share",
            "will be wired to the account on file on the payment date.",
            "",
            "Gross Distribution: $62,500.00",
            "",
            "Description                                   Amount",
            "Return of Capital                               $40,000.00",
            "Realized Gain                                   $22,500.00",
            "Management Fee Offset                           ($1,250.00)",
            "Net Distribution to Investor                    $61,250.00",
            "",
            "No action is required on your part.",
        ]),
    ])
    return pdf, expected


def golden_statement_granite() -> tuple[bytes, dict]:
    """Quarterly capital account statement with period and inception-to-date columns."""
    expected = {
        "doc_type": "capital_account_statement",
        "fields": {
            "fund_name": "Granite Peak Capital Partners III, L.P.",
            "investor_name": "Alder Family Trust",
            "account_number": "ACC-1001",
            "as_of_date": "2026-09-30",
            "commitment_amount": "1000000.00",
            "ending_capital_amount": "450000.00",
            "contributions_to_date": "400000.00",
            "distributions_to_date": "135000.00",
            "currency": "USD",
        },
        "line_items": [],
    }
    pdf = make_text_pdf([
        "\n".join([
            "Granite Peak Capital Partners III, L.P.",
            "STATEMENT OF PARTNER'S CAPITAL ACCOUNT",
            "As of September 30, 2026",
            "",
            "Partner: Alder Family Trust",
            "Investor ID: ACC-1001",
            "Commitment: $1,000,000.00",
            "Currency: USD",
            "",
            "                                 Quarter        Inception to Date",
            "Beginning capital balance     $412,300.00             $0.00",
            "Contributions                  $50,000.00       $400,000.00",
            "Distributions                  $25,000.00       $135,000.00",
            "Management fees                 $6,250.00        $48,000.00",
            "Net realized / unrealized gain $18,950.00       $233,000.00",
            "Ending capital balance        $450,000.00       $450,000.00",
            "",
            "Distributions and management fees reduce the capital balance.",
            "Unfunded commitment: $600,000.00",
            "This statement is for informational purposes. Values are unaudited.",
        ]),
    ])
    return pdf, expected


GOLDEN_FIXTURES = {
    "capital_call_granite": golden_capital_call_granite,
    "capital_call_cedar": golden_capital_call_cedar,
    "distribution_granite": golden_distribution_granite,
    "statement_granite": golden_statement_granite,
}
