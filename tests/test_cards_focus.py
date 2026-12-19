"""Keyboard focus regression. Run with PYTHONPATH=desktop python3.14 tests/test_cards_focus.py."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app import serve
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
PHASE = os.environ.get("LF_CARDS_FOCUS_PHASE", "after")
assert PHASE in ("before", "after")
PROOF = ROOT / "docs" / "focus-proof" / PHASE
PROOF.mkdir(parents=True, exist_ok=True)
records = []
failures = []


def active(page):
    return page.evaluate("""() => {
        const el = document.activeElement;
        const r = el.getBoundingClientRect();
        return {
            tag: el.tagName, id: el.id, text: el.textContent.trim(),
            class: el.className, disabled: Boolean(el.disabled),
            current: el.getAttribute('aria-current'),
            visible: Boolean(r.width && r.height && r.bottom > 0 &&
                r.right > 0 && r.top < innerHeight && r.left < innerWidth)
        };
    }""")


# Same isolated library and installed Chrome setup as test_cards.py.
with TemporaryDirectory() as td, serve(Path(td) / "lab") as (url, entry), sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome")
    p = browser.new_page(viewport=dict(width=1180, height=830), color_scheme="dark")
    p.route("**/*", lambda route: route.continue_()
            if route.request.url.startswith(url + "/") else route.abort())
    p.set_default_timeout(9000)
    errors = []
    p.on("pageerror", lambda e: errors.append(e.name))
    try:
        p.goto(url + entry)
        p.click(".cards-entry")
        index = p.locator(".cards-index button")
        expect(index).to_have_count(6)
        heading = p.locator("#cards-question")
        previous = p.get_by_role("button", name="上一题", exact=True)
        following = p.get_by_role("button", name="下一题", exact=True)

        def capture(name, stage):
            state = active(p)
            screenshot = PROOF / f"{name}-{stage}.png"
            p.screenshot(path=str(screenshot), animations="disabled")
            return dict(activeElement=state, screenshot=str(screenshot.relative_to(ROOT)))

        def check(name, start, end, button, key, boundary=False, direct=False):
            index.nth(start - 1).click()
            expect(index.nth(start - 1)).to_have_attribute("aria-current", "step")
            control = index.nth(end - 1) if direct else button
            control.focus()
            expect(control).to_be_focused()
            record = dict(case=name, key=key, start=start, end=end,
                          before=capture(name, "before"))
            # Native keyboard activation, never dispatchEvent or a scripted click.
            p.keyboard.press(key)
            expect(index.nth(end - 1)).to_have_attribute("aria-current", "step")
            expected = heading if boundary else control
            try:
                expect(expected).to_be_focused(timeout=1200)
                if boundary:
                    expect(control).to_be_disabled()
                    expect(heading).to_be_visible()
                    assert active(p)["visible"], "Focused heading is outside the viewport"
                else:
                    expect(control).to_be_enabled()
                expect(previous).to_be_disabled() if end == 1 else expect(previous).to_be_enabled()
                expect(following).to_be_disabled() if end == 6 else expect(following).to_be_enabled()
                record["passed"] = True
            except AssertionError as exc:
                record["passed"] = False
                record["error"] = str(exc)
                failures.append(name)
            record["after"] = capture(name, "after")
            records.append(record)

        for key in ("Enter", "Space"):
            slug = key.lower()
            check(f"{slug}-next-q5-q6", 5, 6, following, key, boundary=True)
            check(f"{slug}-previous-q2-q1", 2, 1, previous, key, boundary=True)
            check(f"{slug}-next-q3-q4", 3, 4, following, key)
            check(f"{slug}-previous-q4-q3", 4, 3, previous, key)
            check(f"{slug}-leave-first-q1-q2", 1, 2, following, key)
            check(f"{slug}-leave-last-q6-q5", 6, 5, previous, key)
            for start, end in ((3, 1), (1, 6), (6, 3)):
                check(f"{slug}-direct-q{start}-q{end}", start, end, None, key, direct=True)
        assert not errors, errors
        assert not p.locator("[role=alert]").count()
    finally:
        (PROOF / "active-elements.json").write_text(
            json.dumps(dict(phase=PHASE, records=records, failures=failures, pageErrors=errors),
                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        browser.close()

assert not failures, f"Keyboard focus failures: {', '.join(failures)}; proof: {PROOF}"
print(f"PASS {len(records)} Enter/Space boundary, middle and direct-navigation cases; proof: {PROOF}")
