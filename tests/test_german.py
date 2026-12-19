from pathlib import Path
from tempfile import TemporaryDirectory
from app import serve
from playwright.sync_api import sync_playwright,expect
import json
credits=json.loads(Path('web/src/components/deCredits.json').read_text())
with TemporaryDirectory() as td,serve(Path(td)/'lab') as (url,entry),sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome')
    p=b.new_page(viewport=dict(width=1180,height=810))
    p.set_default_timeout(9000)
    errors=[]
    p.on('pageerror',lambda e:errors.append(e.name))
    p.add_init_script("""window.played=[];window.ended=[];const A=window.Audio;window.Audio=class extends A{
     constructor(...args){super(...args);this.addEventListener('playing',()=>played.push(this.src));this.addEventListener('ended',()=>ended.push(this.src))}
    }""")
    def until(expr):
        for _ in range(125):
            if p.evaluate(expr):return
            p.wait_for_timeout(60)
        raise AssertionError(expr)
    p.goto(url+entry)
    p.click('.de-entry')
    p.wait_for_selector('.de-voice[data-ready=yes]')
    p.screenshot(path='docs/german.png')
    actual=p.evaluate("""async keys=>{
     const ctx=new AudioContext()
     return await Promise.all(keys.map(async k=>{
       const r=await fetch('/studio/assets/de-'+k+'.mp3')
       const data=await ctx.decodeAudioData(await r.arrayBuffer())
       return [data.duration,data.getChannelData(0).some(v=>Math.abs(v)>.01)]
     }))
    }""",list(credits))
    assert all(.1<d<10 and loud for d,loud in actual),actual
    p.click('.de-voice')
    until("ended.length===2")
    p.get_by_text('原速 1×').click()
    p.get_by_text('随机辨音').click()
    until("ended.length===3")
    p.locator('.de-blind button').first.click()
    p.get_by_text('看口型',exact=True).click()
    for unit in p.locator('.de-unit').all():
        unit.click()
        for btn in p.locator('.de-pair button').all():
            before=p.evaluate('played.length')
            btn.click()
            until('played.length>'+str(before))
            assert p.locator('.de-letter em').inner_text()
    assert len(set(p.evaluate('played')))==len(credits)
    p.locator('.de-pair button').first.click()
    p.locator('.de-sketch input').press('End')
    p.locator('.de-unit').nth(5).click()
    p.locator('.de-pair button').last.click()
    p.set_viewport_size(dict(width=390,height=844))
    p.get_by_text('切换主题',exact=True).click()
    assert p.locator('.de').evaluate('e=>e.scrollWidth<=e.clientWidth')
    p.screenshot(path='docs/german-mobile.png')
    assert not errors and not p.locator('[role=alert]').count()
    p.reload()
    expect(p.locator('.de-unit')).to_have_count(11)
    print('PASS',len(actual),'decoded & played, pair ended, blind, mobile, reload')
    b.close()
