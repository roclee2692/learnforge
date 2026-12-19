"""Run from the project root with PYTHONPATH=desktop python tests/test_cards.py."""
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import serve
from learnforge import mentor
from playwright.sync_api import expect, sync_playwright


essay = "A few months later, I could finally solve these problems on my own, and I were proud of myself."
summary = "译文完整，注意过去时的主谓一致。"
calls = []


def fixture(opts, key, provider, config):
    messages = opts["messages"]
    if len(messages) == 1 and messages[0]["content"] == "只回复 OK":
        text = "OK"
    else:
        calls.append(messages[-1]["content"])
        text = json.dumps(dict(
            segments=[dict(original="I were", replacement="I was", reason="陈述过去的事实，主语 I 搭配 was。")],
            summary=summary,
        ), ensure_ascii=False)
    return dict(message=dict(content=text), finish_reason="stop")


def mobile(page):
    page.set_viewport_size(dict(width=390, height=844))
    assert page.locator(".cards-page").evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


with TemporaryDirectory() as td, patch.object(mentor, "rpc", fixture), \
        serve(Path(td) / "lab") as (url, entry), sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome")
    desktop = dict(width=1180, height=830)
    p = browser.new_page(viewport=desktop, color_scheme="dark")
    p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/") else route.abort())
    p.set_default_timeout(9000)
    errors = []
    p.on("pageerror", lambda e: errors.append(e.name))
    p.goto(url + entry)
    p.click(".cards-entry")
    index = p.locator(".cards-index button")
    expect(index).to_have_count(6)

    def read():
        response = p.request.post(url + "/api/cards", data={"op": "read"})
        assert response.ok, response.status
        return response.json()

    def check_draft(answers):
        state = read()
        assert not state["submitted"] and state["answers"] == answers
        assert not {"score", "gold", "feedback"} & state.keys()
        assert len(state["items"]) == 6
        assert all(set(item) == {"kind", "q", "options"} for item in state["items"])

    check_draft([[] for _ in range(6)])
    expect(p.locator(".cards-explanation")).to_have_count(0)

    for i, letters in enumerate(("A", "C", "ABC")):
        index.nth(i).click()
        for letter in letters:
            p.click(f".cards-option[data-letter={letter}]")
    for i, word in enumerate(("with", "joined"), start=3):
        index.nth(i).click()
        p.fill("input.cards-fill", word)
    index.last.click()
    p.fill("textarea.cards-open", essay)
    expect(p.locator(".cards-status")).to_contain_text("已暂存")
    p.reload()
    index.last.click()
    expect(p.locator(".cards-open")).to_have_value(essay)
    check_draft([["A"], ["C"], ["A", "B", "C"], ["with"], ["joined"], [essay]])
    mobile(p)
    p.set_viewport_size(desktop)
    assert not calls
    p.click(".cards-submit")
    expect(p.locator(".cards-score")).to_contain_text(re.compile(r"4\s*/\s*5"))
    index.nth(2).click()
    expect(p.locator(".cards-explanation")).to_have_text(re.compile(r"\S"))
    result = read()
    assert result["score"] == 4 and result["items"][2]["key"] == ["A", "C"]
    expect(p.locator(".cards-explanation")).to_contain_text(result["items"][2]["why"])
    p.screenshot(path=os.environ.get("LF_CARDS_SCREENSHOT", "docs/cards.png"), animations="disabled")
    mobile(p)
    p.set_viewport_size(desktop)
    index.last.click()
    expect(p.locator(".cards-explanation")).to_contain_text(result["gold"])
    assert not calls
    p.click(".cards-review")
    p.click(".provider-choices button:first-child")
    p.fill("dialog[open] input", "fixture-only")
    p.get_by_role("button", name="测试并连接 River").click()
    expect(p.locator(".cards-review")).to_contain_text("已连接")
    assert not calls
    p.click(".cards-review")
    expect(p.locator(".cards-feedback")).to_contain_text(summary)
    expect(p.locator(".cards-feedback del")).to_have_text("I were")
    expect(p.locator(".cards-feedback ins")).to_have_text("I was")
    assert len(calls) == 1 and json.loads(calls[0]) == {"translation": essay}
    mobile(p)
    p.reload()
    index.last.click()
    expect(p.locator(".cards-feedback")).to_contain_text(summary)
    p.click(".cards-reset")
    expect(p.locator(".cards-submit")).to_be_visible()
    check_draft([[] for _ in range(6)])
    saved_state = json.loads((Path(td) / "lab" / "learner" / "english-cards-v1.json").read_text(encoding="utf-8"))
    assert len(saved_state["history"]) == 1
    assert saved_state["history"][0]["submitted"] is True
    assert saved_state["history"][0]["answers"][-1] == [essay]
    assert saved_state["history"][0]["feedback"]["summary"] == summary
    expect(p.locator(".cards-option[aria-pressed=true]")).to_have_count(0)
    assert not errors and not p.locator("[role=alert]").count()
    browser.close()
    print("PASS hidden answers, draft restore, 4/5, explanations, mock feedback, mobile, reset")
