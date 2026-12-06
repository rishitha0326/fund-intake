"""Part 12 chunking tests (1-6 plus overlap and boundary rules). Pure functions."""
import re
from types import SimpleNamespace

import pytest

from retrieval.chunking import build_header, chunk_page

SENTENCE = "The General Partner hereby calls capital from each Limited Partner in proportion to its Commitment."


def long_page() -> str:
    """Several paragraphs; the third is one paragraph far over 800 characters."""
    para1 = "Granite Peak Capital Partners III, L.P.\nCAPITAL CALL NOTICE No. 4"
    para2 = "\n".join(f"Line {i}: Management fee for quarter {i} is payable on the due date." for i in range(8))
    para3 = " ".join([SENTENCE] * 20)  # about 2000 characters, no line breaks
    para4 = "Please contact investor relations with any questions about this notice."
    return "\n\n".join([para1, para2, para3, para4])


def assert_word_boundaries(text, chunks):
    for c in chunks:
        assert c.char_start == 0 or text[c.char_start - 1].isspace(), c
        assert c.char_end == len(text) or text[c.char_end].isspace(), c
        assert not c.text[0].isspace() and not c.text[-1].isspace()


def test_1_short_page_is_one_chunk_with_the_full_text():
    text = "Wire Instructions\nBank: Example National Bank\nAccount Number: XXXXXX0000"
    chunks = chunk_page(2, text)
    assert len(chunks) == 1
    c = chunks[0]
    assert (c.page_number, c.chunk_index, c.text, c.char_start, c.char_end) == (2, 0, text, 0, len(text))


def test_2_long_page_splits_under_max_chars_at_word_boundaries_covering_the_page_in_order():
    text = long_page()
    chunks = chunk_page(1, text, max_chars=800, overlap=120)
    assert len(chunks) > 3
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(len(c.text) <= 800 for c in chunks)
    assert_word_boundaries(text, chunks)
    # In order, and every non-space character is inside some chunk.
    assert [c.char_start for c in chunks] == sorted(c.char_start for c in chunks)
    assert [c.char_end for c in chunks] == sorted(c.char_end for c in chunks)
    covered = [False] * len(text)
    for c in chunks:
        for i in range(c.char_start, c.char_end):
            covered[i] = True
    assert all(covered[i] or text[i].isspace() for i in range(len(text)))


def test_3_offsets_slice_the_page_back_to_the_chunk_text():
    text = long_page()
    for c in chunk_page(1, text):
        assert text[c.char_start:c.char_end] == c.text


@pytest.mark.parametrize("text, has_text", [("", True), ("   \n\n \t ", True), ("Some text on a scan", False)])
def test_4_page_with_no_text_gives_zero_chunks(text, has_text):
    assert chunk_page(1, text, has_text=has_text) == []


def test_5_a_word_longer_than_max_chars_is_kept_whole():
    word = "X" * 900
    text = f"Reference before it.\n{word}\nReference after it."
    chunks = chunk_page(1, text, max_chars=200, overlap=40)
    assert word in [c.text for c in chunks]
    assert all(c.text == word or len(c.text) <= 200 for c in chunks)
    assert all(word in c.text or "X" not in c.text for c in chunks)  # never a piece of the word
    assert_word_boundaries(text, chunks)


def test_6_header_omits_missing_fund_and_investor():
    doc = SimpleNamespace(doc_type="capital_call", extraction_json='{"notice_date": {"value": "2026-11-14"}}')
    fund = SimpleNamespace(name="Granite Peak Capital Partners III")
    investor = SimpleNamespace(name="Alder Family Trust")
    assert build_header(doc, fund, investor, None) == (
        "Fund: Granite Peak Capital Partners III | Investor: Alder Family Trust | "
        "Type: capital_call | Notice: 2026-11-14")
    assert build_header(doc, None, investor, None) == "Investor: Alder Family Trust | Type: capital_call | Notice: 2026-11-14"
    assert build_header(doc, fund, None, None) == "Fund: Granite Peak Capital Partners III | Type: capital_call | Notice: 2026-11-14"
    assert build_header(doc, None, None, None) == "Type: capital_call | Notice: 2026-11-14"
    statement = SimpleNamespace(doc_type="capital_account_statement",
                                extraction_json='{"as_of_date": {"value": "2026-09-30"}}')
    assert build_header(statement, fund, None, None).endswith("As of: 2026-09-30")
    assert build_header(SimpleNamespace(doc_type=None, extraction_json=None)) == ""


def test_short_paragraphs_are_packed_without_overlap():
    paras = [f"Paragraph {i} " + "word " * 30 for i in range(10)]  # about 165 characters each
    text = "\n\n".join(p.strip() for p in paras)
    chunks = chunk_page(1, text, max_chars=400, overlap=100)
    assert len(chunks) > 1
    for a, b in zip(chunks, chunks[1:]):
        assert a.char_end <= b.char_start  # no overlap between whole paragraphs
    assert all(re.match(r"Paragraph \d", c.text) for c in chunks)  # never splits a paragraph that fits


def test_overlap_only_inside_a_split_paragraph():
    text = long_page()
    chunks = chunk_page(1, text, max_chars=800, overlap=120)
    para3_start = text.index(SENTENCE)
    para3_end = para3_start + len(" ".join([SENTENCE] * 20))
    inside = [c for c in chunks if para3_start <= c.char_start < para3_end]
    assert len(inside) >= 3
    for a, b in zip(inside, inside[1:]):
        assert b.char_start < a.char_end  # continuation repeats the end of the previous chunk
        assert a.char_end - b.char_start <= 120
    outside = [c for c in chunks if c not in inside]
    for a, b in zip(outside, outside[1:]):
        assert a.char_end <= b.char_start


def test_lines_that_fit_are_never_split():
    lines = [f"Line {i}: " + "amount due " * 6 for i in range(30)]
    text = "\n".join(l.strip() for l in lines)  # one paragraph of 30 lines, about 2000 characters
    for c in chunk_page(1, text, max_chars=300, overlap=0):
        assert all(line in lines or line.strip() in [l.strip() for l in lines] for line in c.text.split("\n"))


def test_bad_parameters_raise():
    with pytest.raises(ValueError):
        chunk_page(1, "text", max_chars=100, overlap=100)
