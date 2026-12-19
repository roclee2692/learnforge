"""End-to-end Chrome QA for LearnForge v3.8.2 features; isolated temp library only.

Run from project root:
    PYTHONPATH=desktop python3.14 tests/test_v382_features.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

from app import serve
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
REPORT: dict = {"sections": {}, "console_errors": [], "page_errors": []}


def boxes_overlap(a: dict, b: dict) -> bool:
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


def assert_no_horizontal_overflow(page, label: str, selectors: tuple[str, ...] = ()) -> dict:
    info = page.evaluate(
        """(sels) => {
            const docOverflow = document.documentElement.scrollWidth - window.innerWidth;
            const details = { docOverflow, innerWidth: window.innerWidth, docScrollWidth: document.documentElement.scrollWidth };
            for (const s of sels) {
                const el = document.querySelector(s);
                if (el) {
                    details[s] = el.scrollWidth - el.clientWidth;
                }
            }
            return details;
        }""",
        list(selectors),
    )
    assert info["docOverflow"] <= 1, f"{label}: document horizontal overflow {info}"
    for s in selectors:
        if s in info:
            assert info[s] <= 1, f"{label}: {s} horizontal overflow {info}"
    return info


def assert_toast_above_composer(page, label: str) -> dict:
    toast = page.locator(".toast")
    expect(toast).to_be_visible()
    tbox = toast.bounding_box()
    assert tbox is not None, f"{label}: visible toast has no bounding box"
    vp = page.viewport_size
    assert tbox["y"] >= 0, f"{label}: toast above viewport top: {tbox}"
    assert tbox["y"] + tbox["height"] <= min(160, vp["height"] * 0.25), (
        f"{label}: toast not anchored near top of viewport: {tbox}"
    )

    checked = {}
    for sel in (".composer-bar", ".composer-wrap", ".composer", ".composer-foot"):
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            cbox = loc.first.bounding_box()
            assert cbox is not None
            assert not boxes_overlap(tbox, cbox), f"{label}: toast {tbox} overlaps {sel} {cbox}"
            assert tbox["y"] + tbox["height"] <= cbox["y"], (
                f"{label}: toast {tbox} is not strictly above {sel} {cbox}"
            )
            checked[sel] = cbox
    assert checked, f"{label}: no composer element found to check against toast"
    return {"toast": tbox, "composers": checked}


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def run() -> None:
    DOCS.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="v382-qa-") as td, serve(Path(td) / "lab") as (url, entry):
        target_netloc = urlparse(url).netloc
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            context = browser.new_context(
                viewport={"width": 1280, "height": 900},
                color_scheme="light",
                permissions=["clipboard-read", "clipboard-write"],
            )
            context.route(
                "**/*",
                lambda route: route.continue_()
                if urlparse(route.request.url).netloc == target_netloc
                else route.abort(),
            )
            page = context.new_page()
            page.set_default_timeout(9000)

            console_errors: list[dict] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda msg: console_errors.append(
                    {"text": msg.text, "location": msg.location}
                )
                if msg.type == "error"
                else None,
            )
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            # Spy on Audio & speechSynthesis without suppressing real behavior
            page.add_init_script(
                """
                window.__audioPlayed = [];
                window.__speechCalls = [];
                const _Audio = window.Audio;
                window.Audio = class extends _Audio {
                  constructor(...args) {
                    super(...args);
                    this.addEventListener('playing', () => window.__audioPlayed.push(this.src));
                  }
                };
                if ('speechSynthesis' in window && window.speechSynthesis) {
                  const _speak = window.speechSynthesis.speak.bind(window.speechSynthesis);
                  window.speechSynthesis.speak = (u) => {
                    window.__speechCalls.push({ text: u.text, lang: u.lang, rate: u.rate });
                    return _speak(u);
                  };
                }
                """
            )

            # ------------------------------------------------------------------
            # 1. 德语发音室 + 完整音标拼读总卡
            # ------------------------------------------------------------------
            page.goto(url + entry)
            page.click(".de-entry")
            page.wait_for_selector('.de-voice[data-ready="yes"]')

            active_tab = page.locator('.de-tabs [role="tab"][aria-selected="true"]')
            expect(active_tab).to_have_text("发音室")
            rec_box = page.locator('.de-rec[aria-label="本地录音对比自查"]')
            expect(rec_box).to_be_visible()
            expect(rec_box).to_contain_text("本地录音对比自查")
            assert not page.locator("[role=alert]").count(), "Alert shown in 发音室"
            ov_room = assert_no_horizontal_overflow(page, "german-room-desktop", (".de",))

            # Switch to 音标拼读总卡
            page.get_by_role("tab", name="音标拼读总卡").click()
            expect(page.locator(".de-sheet")).to_be_visible()
            groups = page.locator(".de-pgroup")
            cards = page.locator(".de-pcard")
            expect(groups).to_have_count(5)
            expect(cards).to_have_count(37)

            # Diphthong slider interaction
            glide_slider = page.locator('.de-glide-box input[type="range"][aria-label="滑动发音"]')
            expect(glide_slider).to_be_visible()
            before_svg = page.locator(".de-glide-box svg").nth(1).inner_html()
            glide_slider.evaluate(
                """el => {
                    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                    setter.call(el, '0.85');
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }"""
            )
            after_svg = page.locator(".de-glide-box svg").nth(1).inner_html()
            assert glide_slider.input_value() == "0.85"
            assert before_svg != after_svg, "Diphthong glide SVG did not update when slider moved"
            # Switch diphthong tab to verify interactive selection
            page.locator('.de-glide-tabs button').nth(0).click()
            expect(page.locator('.de-glide-tabs button').nth(0)).to_have_attribute("aria-pressed", "true")

            # Click a real MP3 example word and a TTS example word
            before_audio = page.evaluate("window.__audioPlayed.length")
            page.locator(".de-pcard").first.locator(".de-ex").first.click()
            page.wait_for_function("n => window.__audioPlayed.length > n", arg=before_audio, timeout=5000)
            played_src = page.evaluate("window.__audioPlayed[window.__audioPlayed.length - 1]")
            assert "/studio/assets/de-" in played_src, f"Unexpected audio src: {played_src}"

            # Click a TTS example (Käse - no audioId)
            tts_example = page.locator(".de-ex", has_text="Käse")
            expect(tts_example).to_be_visible()
            tts_example.click()
            page.wait_for_timeout(150)

            # Print button present
            print_btn = page.get_by_role("button", name="打印 / 导出白底速查卡")
            expect(print_btn).to_be_visible()
            assert not page.locator("[role=alert]").count(), "Alert shown in 音标拼读总卡"

            ov_sheet_desktop = assert_no_horizontal_overflow(page, "german-sheet-desktop", (".de", ".de-sheet"))
            page.evaluate("document.documentElement.dataset.theme = 'light'")
            page.screenshot(path=str(DOCS / "v382-german-phonetics.png"), animations="disabled")

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(150)
            ov_sheet_mobile = assert_no_horizontal_overflow(page, "german-sheet-mobile", (".de", ".de-sheet"))
            page.screenshot(path=str(DOCS / "v382-german-phonetics-mobile.png"), animations="disabled")

            REPORT["sections"]["german_phonetics"] = {
                "groups": 5,
                "cards": 37,
                "glide_svg_updated": True,
                "mp3_played": played_src,
                "tts_calls_after_kase": page.evaluate("window.__speechCalls.length"),
                "print_btn_visible": True,
                "overflow": {"room": ov_room, "sheet_desktop": ov_sheet_desktop, "sheet_mobile": ov_sheet_mobile},
            }

            # ------------------------------------------------------------------
            # 2. 德语「边听边默写」+ FSRS 错词闭环
            # ------------------------------------------------------------------
            page.set_viewport_size({"width": 1280, "height": 900})
            page.evaluate("document.documentElement.dataset.theme = 'light'")
            page.get_by_role("tab", name="听写默写").click()
            expect(page.locator('[data-testid="german-dictation"]')).to_be_visible()
            expect(page.locator(".de-dict-card")).to_be_visible()
            # Ensure real backend mode (not offline fallback banner)
            expect(page.locator(".de-dict-banner.is-warn")).to_have_count(0)

            all_chunks_resp = page.request.get(url + "/api/packs/german/chunks")
            assert all_chunks_resp.ok
            chunks_list = all_chunks_resp.json()["chunks"]
            chunks_by_id = {c["id"]: c for c in chunks_list}
            before_review_resp = page.request.post(
                url + "/api/packs/german/chunks/review", data={"count": 30}
            )
            assert before_review_resp.ok
            before_review_data = before_review_resp.json()["data"]
            due_count_before = before_review_data["due_count"]
            assert due_count_before == 24, f"Expected 24 initial due chunks, got {due_count_before}"

            def current_card_meta() -> dict:
                cid = page.locator(".de-dict-progress code").inner_text().strip()
                assert cid in chunks_by_id, f"Unknown chunk id {cid}"
                return chunks_by_id[cid]

            first_card = current_card_meta()
            # Ensure German spelling is hidden in prompt area before answering, and Chinese meaning is shown
            prompt_text = page.locator(".de-dict-prompt").inner_text()
            meaning_text = page.locator(".de-dict-meaning").inner_text().strip()
            assert has_cjk(meaning_text), f"Meaning missing Chinese text: {meaning_text!r}"
            assert first_card["chunk"].lower() not in prompt_text.lower(), (
                f"Spelling leaked in prompt before submit: {first_card['chunk']!r} in {prompt_text!r}"
            )

            # Intentionally submit wrong article + lowercase word (+ wrong/empty plural if shown)
            wrong_article = {"der": "die", "die": "das", "das": "der"}[first_card["article"]]
            expected_word = first_card["chunk"]
            wrong_word = expected_word.lower()

            page.locator(f".de-dict-art-btn.is-{wrong_article}").click()
            page.locator("#de-dict-word-input").fill(wrong_word)

            with page.expect_response(
                lambda r: r.url.endswith("/api/packs/german/chunks/dictation-check") and r.request.method == "POST"
            ) as check_err_info:
                page.get_by_role("button", name="提交检查 (Enter)").click()
            check_err_resp = check_err_info.value
            assert check_err_resp.ok, check_err_resp.status
            err_json = check_err_resp.json()
            assert err_json["ok"] is False
            assert err_json["fields"]["article"]["ok"] is False
            assert "冠词" in err_json["fields"]["article"]["reason"], err_json["fields"]["article"]
            assert err_json["fields"]["word"]["ok"] is False
            if first_card.get("article") and any(ch.isupper() for ch in expected_word):
                assert err_json["fields"]["word"].get("capitalization_error") is True, err_json["fields"]["word"]
                assert "大写" in err_json["fields"]["word"]["reason"], err_json["fields"]["word"]

            # Also verify multi-word noun phrase (de-chunk-0007) and single noun (de-chunk-0009) catch lowercase nouns
            cap_checks = {}
            for cid, art, lower_word in (
                ("de-chunk-0001", "der", "einen kaffee"),
                ("de-chunk-0007", "der", "dem nachbarn"),
                ("de-chunk-0009", "das", "tier"),
            ):
                res = page.request.post(
                    url + "/api/packs/german/chunks/dictation-check",
                    data={"chunk_id": cid, "given_article": art, "given_word": lower_word, "check_plural": False},
                ).json()
                assert res["ok"] is False and res["fields"]["word"]["ok"] is False, (cid, res)
                assert res["fields"]["word"]["capitalization_error"] is True, (cid, res)
                assert "大写" in res["fields"]["word"]["reason"], (cid, res)
                cap_checks[cid] = res["fields"]["word"]["reason"]

            expect(page.locator(".de-dict-result.is-err")).to_be_visible()
            pressed_art_color = page.locator(f".de-dict-art-btn.is-{wrong_article}").evaluate(
                "el => getComputedStyle(el).color"
            )
            assert pressed_art_color != "rgb(255, 255, 255)", (
                f"Pressed article button text overridden to white: {pressed_art_color}"
            )
            expect(page.locator(".de-dict-verdict.is-err")).to_contain_text("本题有误")
            expect(page.locator(".de-dict-pill.is-danger", has_text="待回练错词 1")).to_be_visible()
            expect(page.locator(".de-dict-tab", has_text="仅错词回练")).to_contain_text("1")
            expect(page.locator(".de-dict-fsrs-note")).to_contain_text("FSRS 已记录 Again (1)")

            ov_dict_desktop = assert_no_horizontal_overflow(page, "german-dict-desktop", (".de", ".de-dict"))
            page.screenshot(path=str(DOCS / "v382-german-dictation.png"), animations="disabled")

            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.wait_for_timeout(120)
            ov_dict_dark = assert_no_horizontal_overflow(page, "german-dict-dark", (".de", ".de-dict"))
            page.screenshot(path=str(DOCS / "v382-german-dictation-dark.png"), animations="disabled")

            page.evaluate("document.documentElement.dataset.theme = 'light'")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(120)
            ov_dict_mobile = assert_no_horizontal_overflow(page, "german-dict-mobile", (".de", ".de-dict"))
            page.screenshot(path=str(DOCS / "v382-german-dictation-mobile.png"), animations="disabled")

            # Advance to next card at desktop size
            page.set_viewport_size({"width": 1280, "height": 900})
            page.get_by_role("button", name=re.compile(r"下一题|完成本轮")).click()
            page.wait_for_timeout(150)

            second_card = current_card_meta()
            # Test umlaut soft keyboard insertion without losing focus
            word_input = page.locator("#de-dict-word-input")
            word_input.focus()
            word_input.fill("T")
            page.get_by_role("button", name="插入字符 ü", exact=True).click()
            page.get_by_role("button", name="插入字符 ä", exact=True).click()
            expect(word_input).to_have_value("Tüä")
            expect(word_input).to_be_focused()

            # Test allow_umlaut_fallback toggle in UI and deterministic API behavior on de-chunk-0010 (Tür)
            fallback_cb = page.locator('.de-dict-toggle input[type="checkbox"]')
            assert fallback_cb.is_checked()
            expect(page.locator(".de-dict-progress")).to_contain_text("变音容错：开")
            fallback_cb.uncheck()
            expect(page.locator(".de-dict-progress")).to_contain_text("严格变音：开")
            fallback_cb.check()
            expect(page.locator(".de-dict-progress")).to_contain_text("变音容错：开")

            fb_on = page.request.post(
                url + "/api/packs/german/chunks/dictation-check",
                data={
                    "chunk_id": "de-chunk-0010",
                    "given_article": "die",
                    "given_word": "Tuer",
                    "given_plural": "die Tueren",
                    "allow_umlaut_fallback": True,
                    "check_plural": True,
                },
            ).json()
            fb_off = page.request.post(
                url + "/api/packs/german/chunks/dictation-check",
                data={
                    "chunk_id": "de-chunk-0010",
                    "given_article": "die",
                    "given_word": "Tuer",
                    "given_plural": "die Tueren",
                    "allow_umlaut_fallback": False,
                    "check_plural": True,
                },
            ).json()
            assert fb_on["ok"] is True and fb_on["fields"]["word"]["used_umlaut_fallback"] is True, fb_on
            assert fb_off["ok"] is False and "严格模式" in fb_off["fields"]["word"]["reason"], fb_off

            # Submit a 100% exact correct answer on second_card
            if second_card.get("article"):
                page.locator(f".de-dict-art-btn.is-{second_card['article']}").click()
            word_input.fill(second_card["chunk"])
            plural_input = page.locator("#de-dict-plural-input")
            if second_card.get("plural") and plural_input.count():
                plural_input.fill(second_card["plural"])

            with page.expect_response(
                lambda r: r.url.endswith("/api/packs/german/chunks/dictation-check") and r.request.method == "POST"
            ) as check_ok_info:
                page.get_by_role("button", name="提交检查 (Enter)").click()
            ok_resp = check_ok_info.value
            assert ok_resp.ok, ok_resp.status
            ok_json = ok_resp.json()
            assert ok_json["ok"] is True and ok_json["score"] == 1.0, ok_json
            expect(page.locator(".de-dict-result.is-ok")).to_be_visible()
            expect(page.locator(".de-dict-verdict.is-ok")).to_contain_text("全部正确")
            expect(page.locator(".de-dict-fsrs-note")).to_contain_text("FSRS 已记录 Good (3)")

            # Switch to 仅错词回练 and confirm first_card is queued
            page.locator(".de-dict-tab", has_text="仅错词回练").click()
            expect(page.locator(".de-dict-progress code")).to_have_text(first_card["id"])

            # Refresh page and verify FSRS persistence via backend + clean reload
            page.reload()
            page.get_by_role("tab", name="听写默写").click()
            expect(page.locator(".de-dict-card")).to_be_visible()
            expect(page.locator(".de-dict-banner.is-warn")).to_have_count(0)

            after_review = page.request.post(
                url + "/api/packs/german/chunks/review", data={"count": 30}
            ).json()["data"]
            due_count_after = after_review["due_count"]
            assert due_count_after == due_count_before - 2, (
                f"Expected due_count to drop from {due_count_before} to {due_count_before - 2}, got {due_count_after}"
            )
            expect(page.locator(".de-dict-pill", has_text=f"到期 {due_count_after} 词")).to_be_visible()
            ledger_file = Path(td) / "lab" / "ledger" / "chunk_reviews.jsonl"
            assert ledger_file.is_file(), f"Missing FSRS review ledger: {ledger_file}"
            ledger_rows = [json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            ratings_by_chunk = {row["chunk_id"]: row["rating"] for row in ledger_rows}
            assert ratings_by_chunk.get(first_card["id"]) == 1, f"Expected Again(1) persisted for {first_card['id']}, got {ledger_rows}"
            assert ratings_by_chunk.get(second_card["id"]) == 3, f"Expected Good(3) persisted for {second_card['id']}, got {ledger_rows}"

            REPORT["sections"]["german_dictation"] = {
                "first_card_id": first_card["id"],
                "second_card_id": second_card["id"],
                "err_verdict_article": err_json["fields"]["article"]["reason"],
                "err_verdict_word": err_json["fields"]["word"]["reason"],
                "capitalization_regression_checks": cap_checks,
                "ok_score": ok_json["score"],
                "fallback_on_ok": fb_on["ok"],
                "fallback_off_ok": fb_off["ok"],
                "umlaut_focus_retained": True,
                "due_count_before": due_count_before,
                "due_count_after_reload": due_count_after,
                "persisted_ledger_ratings": ratings_by_chunk,
                "overflow": {"desktop": ov_dict_desktop, "dark": ov_dict_dark, "mobile": ov_dict_mobile},
            }

            # ------------------------------------------------------------------
            # 3. 精排页修复 + 专注阅读 + APS 英文考官预设 + 英文朗读
            # ------------------------------------------------------------------
            page.set_viewport_size({"width": 1280, "height": 900})
            page.evaluate("document.documentElement.dataset.theme = 'light'")
            page.get_by_role("button", name="← 探索台").click()
            page.locator(".direct-chat").first.click()
            expect(page.locator(".lesson-demo")).to_be_visible()

            page.locator(".lesson-demo").click()
            expect(page.locator(".lf-lesson").last).to_be_visible()

            # Check toast geometry if visible immediately, AND trigger a guaranteed toast via 复制提示词
            toast_checks = {}
            if page.locator(".toast").count() and page.locator(".toast").first.is_visible():
                toast_checks["after_demo"] = assert_toast_above_composer(page, "after-demo-desktop")
            page.get_by_role("button", name="复制免费 AI 提示词").click()
            toast_checks["after_copy_desktop"] = assert_toast_above_composer(page, "after-copy-desktop")

            # Wait for toast to clear so screenshot isn't cluttered, or capture normal lesson after measuring
            def measure_reading_widths() -> dict:
                return page.evaluate(
                    """() => {
                        const rect = s => {
                            const el = document.querySelector(s);
                            return el ? el.getBoundingClientRect().width : 0;
                        };
                        const lastLesson = [...document.querySelectorAll('.lf-lesson')].pop();
                        return {
                            chatMain: rect('.chat-main'),
                            msgList: rect('.msg-list'),
                            msgMain: rect('.is-assistant .msg-main'),
                            lesson: lastLesson ? lastLesson.getBoundingClientRect().width : 0,
                            sidebar: rect('.sidebar'),
                        };
                    }"""
                )

            normal_widths = measure_reading_widths()

            # Enter Focus Reading mode
            page.locator('[data-testid="focus-reading-btn"]').click()
            expect(page.locator(".app-root.focus-reading")).to_be_visible()
            expect(page.locator(".sidebar")).to_be_hidden()
            expect(page.locator(".right-rail")).to_be_hidden()

            focus_widths = measure_reading_widths()
            width_ratio_chat = focus_widths["chatMain"] / max(1, normal_widths["chatMain"])
            width_ratio_lesson = focus_widths["lesson"] / max(1, normal_widths["lesson"])
            width_ratio_list = focus_widths["msgList"] / max(1, normal_widths["msgList"])
            assert max(width_ratio_chat, width_ratio_lesson, width_ratio_list) >= 1.30, (
                f"Focus reading width did not expand by >=30%: normal={normal_widths}, focus={focus_widths}"
            )
            # Check composer input still usable in focus mode
            composer = page.locator(".composer-input")
            expect(composer).to_be_visible()
            expect(composer).to_be_enabled()
            ov_focus = assert_no_horizontal_overflow(page, "focus-reading-desktop", (".app-root", ".chat-main", ".lf-lesson"))
            # Wait for toast to disappear before screenshot if needed
            page.wait_for_timeout(150)
            page.screenshot(path=str(DOCS / "v382-focus-reading.png"), animations="disabled")

            # Press Escape to exit Focus Reading
            page.keyboard.press("Escape")
            expect(page.locator(".app-root.focus-reading")).to_have_count(0)
            expect(page.locator(".sidebar")).to_be_visible()

            # Click APS 英文考官 preset
            msg_count_before = page.locator(".msg-row").count()
            page.locator('[data-testid="aps-preset-btn"]').click()
            aps_val = composer.input_value()
            assert "APS (Akademische Prüfstelle)" in aps_val, aps_val
            assert "English-language interviewer" in aps_val, aps_val
            page.wait_for_timeout(200)
            assert page.locator(".msg-row").count() == msg_count_before, "APS preset unexpectedly auto-sent!"

            # Check TTS buttons on assistant message and click both
            tts_bar = page.locator(".is-assistant .tts-bar").last
            expect(tts_bar).to_be_visible()
            btn_normal = tts_bar.get_by_role("button", name="朗读", exact=True)
            btn_slow = tts_bar.get_by_role("button", name="0.8× 慢速", exact=True)
            expect(btn_normal).to_be_visible()
            expect(btn_slow).to_be_visible()
            tts_enabled = btn_normal.is_enabled() and btn_slow.is_enabled()
            if tts_enabled:
                btn_normal.click()
                page.wait_for_timeout(120)
                btn_slow.click()
                page.wait_for_timeout(120)
                # Stop slow playback cleanly
                if tts_bar.get_by_role("button", name="停止").count():
                    tts_bar.get_by_role("button", name="停止").first.click()

            # Clear draft? Wait — keep APS draft visible in screenshot to prove preset worked cleanly!
            # Wait if toast is still up from earlier copy, wait until gone or verify non-overlapping
            if page.locator(".toast").count() and page.locator(".toast").first.is_visible():
                toast_checks["before_lesson_shot"] = assert_toast_above_composer(page, "before-lesson-shot")

            ov_lesson_light = assert_no_horizontal_overflow(page, "lesson-light-desktop", (".app-root", ".lf-lesson"))
            page.screenshot(path=str(DOCS / "v382-lesson-fixed.png"), animations="disabled")

            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.wait_for_timeout(120)
            ov_lesson_dark = assert_no_horizontal_overflow(page, "lesson-dark-desktop", (".app-root", ".lf-lesson"))
            page.screenshot(path=str(DOCS / "v382-lesson-dark-fixed.png"), animations="disabled")

            page.evaluate("document.documentElement.dataset.theme = 'light'")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(150)
            page.get_by_role("button", name="复制免费 AI 提示词").click()
            toast_checks["after_copy_mobile"] = assert_toast_above_composer(page, "after-copy-mobile")
            ov_lesson_mobile = assert_no_horizontal_overflow(page, "lesson-mobile", (".app-root", ".lf-lesson"))
            page.screenshot(path=str(DOCS / "v382-lesson-mobile-fixed.png"), animations="disabled")

            REPORT["sections"]["lesson_and_focus"] = {
                "normal_widths": normal_widths,
                "focus_widths": focus_widths,
                "expansion_ratio": {
                    "chatMain": round(width_ratio_chat, 3),
                    "msgList": round(width_ratio_list, 3),
                    "lesson": round(width_ratio_lesson, 3),
                },
                "toast_checks": toast_checks,
                "aps_preset_len": len(aps_val),
                "aps_not_auto_sent": True,
                "tts_enabled": tts_enabled,
                "speech_calls": page.evaluate("window.__speechCalls"),
                "overflow": {
                    "focus": ov_focus,
                    "light": ov_lesson_light,
                    "dark": ov_lesson_dark,
                    "mobile": ov_lesson_mobile,
                },
            }

            REPORT["console_errors"] = console_errors
            REPORT["page_errors"] = page_errors
            browser.close()

    (DOCS / "v382-qa-results.json").write_text(
        json.dumps(REPORT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(REPORT, ensure_ascii=False, indent=2))
    assert not REPORT["console_errors"], f"Console errors detected: {REPORT['console_errors']}"
    assert not REPORT["page_errors"], f"Page errors detected: {REPORT['page_errors']}"
    print("PASS v3.8.2 full E2E QA: 0 console errors, 0 page errors, 0 horizontal overflow")


if __name__ == "__main__":
    run()
