"""Offline Chrome integration through the real mentor handler; synthetic library only."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlparse

from app import serve
from learnforge import mentor
from learnforge.lesson_prompt import LESSON_GUIDE
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PAYLOAD = {"kind": "lesson", "blocks": [
    {"type": "title", "runs": [
        {"text": "Tier", "tone": "key", "size": "xl", "style": "bold"},
        {"text": " / "}, {"text": "Tür", "tone": "warn", "size": "xl"},
        {"text": " · 模拟模型精排回复", "size": "sm"}]},
    {"type": "p", "runs": [
        {"text": "das Tier [tiːɐ̯] · 动物", "tone": "key", "size": "lg"},
        {"text": "；die Tür [tyːɐ̯] · 门。"},
        {"text": "只改唇形", "tone": "info", "style": "mark"}]},
    {"type": "example", "runs": [
        {"text": "[tiːɐ̯]", "tone": "bad", "style": "del"},
        {"text": " → "},
        {"text": "[tyːɐ̯]", "tone": "good", "style": "ins"}]},
    {"type": "note", "runs": [{"text": "保持 i 的舌位，双唇收圆。", "size": "sm"}]},
    {"type": "quote", "runs": [{"text": "先定舌位，再改唇形。", "tone": "info"}]},
]}
RECORDS = []


def test_prompt_isolation():
    cases = [
        ({}, True), ({"world_prompt": "SPECIAL"}, False),
        ({"life_json": True}, False),
    ]
    for extra, enabled in cases:
        with patch.object(mentor, "rpc", return_value={
            "message": {"content": "OK"}, "finish_reason": "stop"
        }) as rpc:
            mentor.handle({"provider": "river", "guide": "normal"},
                          [{"role": "user", "content": "请精排"}], "synthetic-fixture", **extra)
            system = rpc.call_args.args[0]["messages"][0]["content"]
            assert (LESSON_GUIDE in system) == enabled
    for mode in ("socratic", "debate"):
        with patch.object(mentor, "rpc", return_value={
            "message": {"content": "OK"}, "finish_reason": "stop"
        }) as rpc:
            mentor.handle({"provider": "river", "guide": mode},
                          [{"role": "user", "content": "请精排"}], "synthetic-fixture")
            assert LESSON_GUIDE not in rpc.call_args.args[0]["messages"][0]["content"]
    with patch.object(mentor, "rpc", return_value={
        "message": {"content": json.dumps(mentor.SAMPLE, ensure_ascii=False)}, "finish_reason": "stop"
    }) as rpc:
        assert "lab" in mentor.handle({"provider": "river", "guide": "lab"},
                                     [{"role": "user", "content": "实验"}], "synthetic-fixture")
        assert LESSON_GUIDE not in rpc.call_args.args[0]["messages"][0]["content"]
    RECORDS.append("PASS real mentor.handle prompt: normal only; world/life/socratic/debate/lab excluded")


def test_parser():
    script = r"""
const ts = require('typescript'), fs = require('fs'), vm = require('vm'), assert = require('assert');
const src = fs.readFileSync('src/lib/lesson.ts','utf8');
const js = ts.transpileModule(src,{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
const context={exports:{}}; vm.runInNewContext(js,context);
const {parseLesson:p,LESSON_DEMO:d,lessonText:t}=context.exports;
assert(p(JSON.stringify(d))); assert(p('```json\n'+JSON.stringify(d)+'\n```'));
assert(t(p(JSON.stringify(d))).includes('[tyːɐ̯]'));
for(const bad of ['plain', '{', '{"kind":"lesson","blocks":[]}',JSON.stringify({...d,html:'x'}),
JSON.stringify({...d,blocks:Array(65).fill(d.blocks[0])}),
JSON.stringify({kind:'lesson',blocks:[{type:'p',runs:[{text:'x',tone:'url(evil)'}]}]}),
JSON.stringify({kind:'lesson',blocks:[{type:'p',runs:[{text:'x',__proto__:null,style:'evil'}]}]}),
'{"kind":"lesson","blocks":[],"__proto__":{}}',
JSON.stringify({kind:'lesson',blocks:[{type:'p',runs:[{text:'x'.repeat(4001)}]}]})]) assert.strictEqual(p(bad),null);
console.log('PASS parser fences, malformed, unknown fields, prototype field, enums and bounds');
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT / "web", text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    RECORDS.append(result.stdout.strip())


def assert_layout(page):
    root = page.locator(".lf-lesson").last
    expect(root).to_be_visible()
    result = root.evaluate("""el => {
      const style = s => getComputedStyle(el.querySelector(s));
      return {
        sizes:[parseFloat(style('.s-xl').fontSize),parseFloat(style('.s-sm').fontSize)],
        colors:[style('.t-good').color,style('.t-bad').color],
        del:style('del').textDecorationLine, ins:style('ins').textDecorationLine,
        mark:style('mark').backgroundColor,
        overflow:el.scrollWidth-el.clientWidth,
        documentOverflow:document.documentElement.scrollWidth-innerWidth
      };
    }""")
    assert result["sizes"][0] > result["sizes"][1]
    assert result["colors"][0] != result["colors"][1]
    assert "line-through" in result["del"] and "underline" in result["ins"]
    assert result["mark"] != "rgba(0, 0, 0, 0)"
    assert result["overflow"] <= 1 and result["documentOverflow"] <= 1, result
    RECORDS.append({"layout": result, "viewport": page.viewport_size})


def test_chrome():
    DOCS.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="lesson-", dir=ROOT / "desktop/.build") as td:
        with serve(Path(td) / "library") as (url, entry), sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            context = browser.new_context(viewport={"width": 1280, "height": 900}, color_scheme="light")
            context.route("**/*", lambda route: route.continue_()
                          if urlparse(route.request.url).netloc == urlparse(url).netloc else route.abort())
            p = context.new_page()
            p.set_default_timeout(7000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            reply = [json.dumps(PAYLOAD, ensure_ascii=False)]
            calls = []

            def fake_rpc(opts, *_):
                calls.append(opts)
                return {"message": {"content": "OK" if opts["max_tokens"] == 64 else reply[0]},
                        "finish_reason": "stop"}

            with patch.object(mentor, "rpc", side_effect=fake_rpc):
                p.goto(url + entry)
                p.locator(".direct-chat").first.click()
                expect(p.locator(".lesson-demo")).to_be_visible()
                p.locator(".composer-input").fill("用关系代数讲清自然连接")
                p.locator(".composer-input").press("Enter")
                expect(p.locator(".msg-cards").first).to_be_visible()
                expect(p.locator(".d-bar")).to_have_count(1)
                RECORDS.append("PASS ordinary simulated streaming retains GenUI cards")
                # Connect using a synthetic fixture, no real key or keychain.
                p.locator(".connect-api").click()
                p.locator('dialog[open] input[type="password"]').fill("synthetic-fixture")
                p.get_by_role("button", name="测试并连接 River", exact=True).click()
                expect(p.locator("dialog[open]")).to_have_count(0)
                composer = p.locator(".composer-input")

                def send(text):
                    count = p.locator(".is-assistant .d-bar").count()
                    composer.fill(text)
                    composer.press("Enter")
                    expect(p.locator(".is-assistant .d-bar")).to_have_count(count + 1)

                send("请用精排讲解德语 Tier 和 Tür")
                assert LESSON_GUIDE in calls[-1]["messages"][0]["content"]
                assert_layout(p)
                bubble = p.locator(".is-assistant .msg-bubble").last
                assert '"kind"' not in bubble.inner_text()
                # Whole-message quote and critique use visible prose, not protocol JSON.
                p.get_by_role("button", name="引用", exact=True).last.click()
                assert "Tier" in composer.input_value() and '"blocks"' not in composer.input_value()
                composer.fill("")
                p.get_by_role("button", name="质疑", exact=True).last.click()
                expect(p.locator("dialog[open] blockquote")).to_contain_text("Tier")
                assert '"kind"' not in p.locator("dialog[open] blockquote").inner_text()
                p.get_by_role("button", name="关闭", exact=True).last.click()
                # Actual DOM selection remains intact through toolbar activation.
                composer.fill("已有草稿")
                composer.blur()
                selected = bubble.locator(".lf-p .lf-run").first.evaluate("""el => {
                  const r=document.createRange();r.selectNodeContents(el);
                  const s=getSelection();s.removeAllRanges();s.addRange(r);return s.toString();
                }""")
                p.get_by_role("button", name="引用", exact=True).last.click()
                assert composer.input_value() == "已有草稿\n\n> " + selected.strip() + "\n"
                composer.fill("")
                # Invalid lesson recovers literal text; ordinary Markdown remains unchanged.
                reply[0] = '{"kind":"lesson","blocks":[{"type":"p","runs":[{"text":"坏格式仍可阅读"}]}'
                send("坏 JSON")
                expect(p.locator(".is-assistant .msg-bubble").last).to_have_text("坏格式仍可阅读")
                p.get_by_role("button", name="引用", exact=True).last.click()
                assert '"kind"' not in composer.input_value()
                reply[0] = "## 普通 Markdown\n**重点** 与 `code`\n> 引文\n- 例子"
                send("普通文本回退")
                expect(p.locator(".is-assistant .md strong").last).to_have_text("重点")
                expect(p.locator(".is-assistant .md blockquote").last).to_have_text("引文")
                malicious = json.loads(json.dumps(PAYLOAD))
                malicious["blocks"][1]["runs"][0]["text"] = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>'
                reply[0] = json.dumps(malicious)
                send("安全性测试")
                assert p.locator(".lf-lesson img, .lf-lesson script").count() == 0
                assert not p.evaluate("window.__xss")
                expect(p.locator(".lf-lesson").last).to_contain_text("<img")
                # Offline demo: disable every API request after the shell has loaded.
                p.get_by_role("button", name="新会话", exact=True).first.click()
                before = len(calls)
                context.route("**/api/**", lambda route: route.abort())
                p.locator(".lesson-demo").click()
                root = p.locator(".lf-lesson").last
                expect(root).to_contain_text("离线精排示例")
                expect(root).to_contain_text("[tiːɐ̯]")
                expect(root).to_contain_text("[tyːɐ̯]")
                assert "ˈ" not in root.inner_text()
                assert len(calls) == before
                for theme, width, filename in [
                    ("light", 1280, "lesson.png"), ("dark", 1280, "lesson-dark.png"),
                    ("light", 390, "lesson-mobile.png"),
                ]:
                    p.set_viewport_size({"width": width, "height": 900 if width > 400 else 844})
                    p.evaluate("theme=>document.documentElement.dataset.theme=theme", theme)
                    assert_layout(p)
                    p.screenshot(path=str(DOCS / filename), animations="disabled")
                assert not errors, errors
                RECORDS.append("PASS Chrome: real chat → real mentor.handle/mock rpc; quote/critique/selection; malformed/Markdown/XSS; zero-API demo; light/dark/390px")
            browser.close()


def test_stream_renderer():
    script = r"""
const ts=require('typescript'), fs=require('fs'), vm=require('vm'), assert=require('assert');
const React=require('react'), {renderToStaticMarkup:render}=require('react-dom/server');
const cache={};
function load(name) {
  if(cache[name]) return cache[name];
  const source=fs.readFileSync('src/lib/'+name+(name==='lesson'?'.ts':'.tsx'),'utf8');
  const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,esModuleInterop:true}}).outputText;
  const context={exports:{},require:n=>n.endsWith('.css')?{}:n.startsWith('./')?load(n.slice(2)):require(n)};
  vm.runInNewContext(js,context);return cache[name]=context.exports;
}
const {LessonText}=load('LessonText'), {LESSON_DEMO}=load('lesson');
const raw=JSON.stringify(LESSON_DEMO);
const reordered=JSON.stringify({blocks:LESSON_DEMO.blocks,kind:'lesson'});
for(const wire of [raw,reordered]) for(let i=1;i<wire.length;i++){
  const html=render(React.createElement(LessonText,{text:wire.slice(0,i),streaming:true}));
  assert(html.includes('正在排版'), 'partial lesson leaked at '+i);
  assert(!html.includes('&quot;blocks&quot;'));
}
assert(render(React.createElement(LessonText,{text:raw,streaming:true})).includes('lf-title'));
for(const text of ['普通文字','**流式重点**','```python\nprint(1)']){
 const html=render(React.createElement(LessonText,{text,streaming:true}));
 assert(!html.includes('正在排版'));
}
const fenced='```json\n'+raw+'\n```';
assert(render(React.createElement(LessonText,{text:fenced,streaming:false})).includes('lf-title'));
const prose='这里是协议说明：\n```json\n'+raw+'\n```';
assert.strictEqual(load('LessonText').readableText(prose),prose);
console.log('PASS every stream prefix in both key orders, final/fenced render, Markdown/code streaming and embedded JSON prose');
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT / "web", text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    RECORDS.append(result.stdout.strip())


if __name__ == "__main__":
    test_prompt_isolation()
    test_parser()
    test_stream_renderer()
    test_chrome()
    (DOCS / "lesson-test-results.json").write_text(json.dumps(RECORDS, ensure_ascii=False, indent=2))
    print("\n".join(x for x in RECORDS if isinstance(x, str)))
