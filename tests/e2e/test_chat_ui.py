"""End-to-end: the chat screen (Part 14).

Uses the Part 11 harness (tests/e2e/conftest.py): the real backend on a
temporary database with the chat model replaced by
tests/fakes_chat.SearchAndCiteChatClient (serve_backend.py), so the chat
endpoints, SSE stream, tools, grounding check and history are real and no
model is called. The fake searches documents for "capital" and cites the first
page found, so a document must exist: these tests run after test_full_flow
(conftest sorts them last); run alone, test 9 uploads the Granite capital call.
"""
from __future__ import annotations

import re
import urllib.request

from playwright.sync_api import Page, expect

from fixtures import GOLDEN_FIXTURES

from .conftest import API_URL

PIPELINE_TIMEOUT = 60_000
REPLY_TIMEOUT = 20_000
QUESTION = "Where is the capital call notice?"


def ensure_document(page: Page, api, fixture_dir) -> None:
    """At least one indexed document (uploaded through the Upload page, as staff would)."""
    if api("/documents"):
        return
    pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
    path = fixture_dir / "chat_capital_call_granite.pdf"
    path.write_bytes(pdf)
    page.goto("/#/upload")
    page.get_by_test_id("file-input").set_input_files(str(path))
    row = page.get_by_test_id("upload-row").first
    expect(row.get_by_test_id("upload-result-text")).to_be_visible(timeout=PIPELINE_TIMEOUT)


def last_reply(page: Page):
    return page.locator("[data-testid=chat-message][data-role=assistant]").last


def wait_for_reply(page: Page):
    reply = last_reply(page)
    expect(reply).to_have_attribute("data-streaming", "false", timeout=REPLY_TIMEOUT)
    return reply


def chips_of(reply) -> list[tuple[str, str]]:
    chips = reply.get_by_test_id("citation-chip")
    return [(chips.nth(i).get_attribute("data-doc-id"), chips.nth(i).get_attribute("data-page"))
            for i in range(chips.count())]


def ask(page: Page, question: str = QUESTION):
    box = page.get_by_test_id("chat-input")
    box.fill(question)
    box.press("Enter")


# ---- 9 ---------------------------------------------------------------------------

def test_9_new_chat_streams_an_answer_with_a_citation_chip(reviewer_page: Page, api, fixture_dir):
    page = reviewer_page
    ensure_document(page, api, fixture_dir)
    page.goto("/#/chat")
    expect(page.get_by_test_id("chat-empty")).to_be_visible()
    page.get_by_test_id("chat-new").click()
    ask(page)

    # The question shows at once and becomes the session's title.
    expect(page.locator("[data-testid=chat-message][data-role=user]").last).to_have_text(re.compile(QUESTION))
    expect(page.get_by_test_id("chat-session").first).to_have_text(QUESTION)
    reply = wait_for_reply(page)
    expect(reply.get_by_test_id("answer-text")).to_contain_text("The capital call notice is on page")
    chip = reply.get_by_test_id("citation-chip").first
    expect(chip).to_be_visible()
    expect(chip).to_have_attribute("data-verified", "true")
    expect(chip).to_have_text(re.compile(r"· p\.\d+$"))
    expect(reply.get_by_test_id("chat-grounding-banner")).to_have_count(0)
    expect(page.get_by_test_id("chat-tool-status")).to_have_count(0)
    expect(page.get_by_test_id("chat-input")).to_have_value("")

    # The stored history agrees with what streamed.
    session_id = page.get_by_test_id("chat-session").first.get_attribute("data-session-id")
    history = api(f"/chat/sessions/{session_id}/messages")
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[1]["grounding"]["status"] == "answered"
    assert history[1]["citations"], history[1]


# ---- 10 --------------------------------------------------------------------------

def test_10_citation_chip_opens_the_page_in_a_new_tab(reviewer_page: Page):
    page = reviewer_page
    page.goto("/#/chat")
    ask(page)
    chip = wait_for_reply(page).get_by_test_id("citation-chip").first
    doc_id, page_no = chip.get_attribute("data-doc-id"), chip.get_attribute("data-page")
    assert chip.get_attribute("target") == "_blank"
    # Headless Chromium downloads a PDF instead of showing it, which leaves the new
    # tab at about:blank. Serve a stand-in page for the file URL inside this browser
    # context only, so the tab's URL shows exactly where the link went; the real
    # endpoint is checked to serve the PDF below.
    page.context.route(re.compile(r"/documents/\d+/file$"),
                       lambda route: route.fulfill(status=200, content_type="text/html", body="<p>pdf</p>"))
    with page.expect_popup() as popup_info:
        chip.click()
    popup = popup_info.value
    expect(popup).to_have_url(re.compile(rf"/documents/{doc_id}/file#page={page_no}$"))
    assert "#page=" in popup.url
    popup.close()
    with urllib.request.urlopen(f"{API_URL}/documents/{doc_id}/file", timeout=5) as r:
        assert r.headers["content-type"].startswith("application/pdf")


# ---- 11 --------------------------------------------------------------------------

def test_11_reload_restores_history_with_the_same_citations(reviewer_page: Page):
    page = reviewer_page
    page.goto("/#/chat")
    ask(page)
    before = chips_of(wait_for_reply(page))
    texts_before = page.get_by_test_id("chat-message").get_by_test_id("answer-text").all_inner_texts() \
        + page.locator("[data-testid=chat-message][data-role=user]").all_inner_texts()
    assert before

    page.reload()
    reply = wait_for_reply(page)
    expect(page.get_by_test_id("chat-message")).to_have_count(2)
    assert chips_of(reply) == before
    texts_after = page.get_by_test_id("chat-message").get_by_test_id("answer-text").all_inner_texts() \
        + page.locator("[data-testid=chat-message][data-role=user]").all_inner_texts()
    assert texts_after == texts_before
    # Only the session id is stored; no message text in localStorage.
    stored = page.evaluate("JSON.stringify(Object.assign({}, localStorage))")
    assert QUESTION not in stored


# ---- 12 --------------------------------------------------------------------------

def test_12_dropped_connection_shows_the_message_and_keeps_the_text(reviewer_page: Page, api):
    page = reviewer_page
    posts = []

    def drop_mid_stream(route):
        # A stream that starts (tool, first token) and ends without `done`: the
        # connection dropped mid-reply.
        posts.append(route.request.url)
        route.fulfill(status=200, headers={"Content-Type": "text/event-stream",
                                           "Access-Control-Allow-Origin": "*"},
                      body='event: tool\ndata: {"name": "search_documents"}\n\n'
                           'event: token\ndata: {"text": "The capital "}\n\n')

    page.route(re.compile(r"/chat/sessions/\d+/messages\?stream=true$"), drop_mid_stream)
    page.goto("/#/chat")
    question = "Will this one drop?"
    ask(page, question)
    lost = page.get_by_test_id("chat-lost")
    expect(lost).to_be_visible(timeout=REPLY_TIMEOUT)
    expect(lost).to_contain_text("The connection was lost. Your message was saved; reload to see the reply.")
    expect(page.get_by_test_id("chat-input")).to_have_value(question)
    expect(page.get_by_test_id("chat-tool-status")).to_have_count(0)
    page.wait_for_timeout(500)
    assert len(posts) == 1, "the UI must not resend on its own"


# ---- 13 --------------------------------------------------------------------------

def test_13_keyboard_only_tab_type_and_enter(reviewer_page: Page):
    page = reviewer_page
    page.goto("/#/chat")
    expect(page.get_by_test_id("chat-empty")).to_be_visible()
    seen = []
    for _ in range(40):
        page.keyboard.press("Tab")
        testid = page.evaluate("document.activeElement?.dataset?.testid || ''")
        seen.append(testid)
        if testid == "chat-input":
            break
    assert seen[-1] == "chat-input", seen
    # Tab order: session list (New chat), then the message list, then the input.
    assert seen.index("chat-new") < seen.index("chat-messages") < seen.index("chat-input"), seen

    page.keyboard.type("Line one")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("Where is the capital call notice?")
    expect(page.get_by_test_id("chat-input")).to_have_value("Line one\nWhere is the capital call notice?")
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("chat-input")).to_have_value("")
    page.keyboard.type(QUESTION)
    page.keyboard.press("Enter")
    reply = wait_for_reply(page)
    expect(reply.get_by_test_id("citation-chip").first).to_be_visible()
    expect(page.get_by_test_id("chat-input")).to_be_focused()
