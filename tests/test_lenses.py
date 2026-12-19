from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app import serve
from learnforge import mentor
from playwright.sync_api import sync_playwright,expect

calls=[]
def fixture(opts,key,provider,config):
    if len(opts['messages'])==1:text='OK'
    else:
        ctx=json.loads(opts['messages'][-1]['content'])
        calls.append(ctx)
        voices=[dict(id=i,voice='我看到'+str(i),blind='我尚不知道') for i in range(3)]
        text=json.dumps(dict(event='公共结果'+ctx['action'],voices=voices,link='选择改变了时间',ref=len(ctx['history']))) if len(calls)>1 else '{}'
    return dict(message=dict(content=text),finish_reason='stop')
mentor.rpc=fixture
with TemporaryDirectory() as td,serve(Path(td)/'lab') as (url,entry),sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome')
    p=b.new_page(viewport=dict(width=1180,height=830))
    p.set_default_timeout(6500)
    p.goto(url+entry)
    p.click('.lens-entry')
    p.wait_for_selector('.act')
    p.screenshot(path='docs/lenses.png')
    for i in range(3):
        p.locator('.lens-cases button').nth(i).click()
        p.click('.lens section details:first-of-type summary')
        expect(p.locator('article:visible')).to_have_count(3)
    assert not calls
    p.locator('.lens-cases button').first.click()
    p.fill('.act','每月一次')
    p.click('.play')
    p.click('.provider-choices button:first-child')
    p.fill('dialog[open] input','fixture-only')
    p.get_by_role('button',name='测试并连接 River').click()
    expect(p.locator('.connect')).to_contain_text('AI 已连接')
    p.click('.play')
    expect(p.locator('[role=alert]')).to_be_visible()
    expect(p.locator('.act')).to_have_value('每月一次')
    def play(i,s):
        p.locator('.actors button').nth(i).click()
        p.fill('.act',s)
        p.click('.play')
        expect(p.get_by_text('公共结果'+s,exact=True)).to_be_visible()
        expect(p.locator('article:visible')).to_have_count(3)
    for i,s in enumerate(['每月一次','不替班','整理档案']):play(i,s)
    assert len(calls[-1]['history'])==2
    expect(p.locator('.act')).to_have_count(0)
    p.reload()
    p.select_option('.lens select','1')
    expect(p.get_by_text('公共结果每月一次',exact=True)).to_be_visible()
    if '已连接' not in p.inner_text('.connect'):
        p.click('.connect')
        p.click('.provider-choices button:first-child')
        p.fill('dialog[open] input','fixture-only')
        p.get_by_role('button',name='测试并连接 River').click()
        expect(p.locator('.connect')).to_contain_text('AI 已连接')
    play(2,'保留空白')
    assert [x['action'] for x in calls[-1]['history']]==['每月一次']
    p.set_viewport_size(dict(width=390,height=844))
    p.click('.lens header button:nth-child(3)')
    assert p.locator('.lens').evaluate('e=>e.scrollWidth<=e.clientWidth')
    p.locator('.lens-cases button').last.click()
    p.fill('[aria-label=背景]','海边的课')
    p.fill('[aria-label=身份2]','孩子')
    play(1,'听浪声')
    assert calls[-1]['actor']=='孩子' and not calls[-1]['history']
    p.get_by_role('button',name='平行人生',exact=True).click()
    p.locator('.samples button').first.click()
    p.click('.demo')
    scene=p.locator('.story').nth(1).inner_text()
    p.locator('.revisit').nth(1).click()
    p.wait_for_selector('[aria-label=背景]')
    assert scene in p.input_value('[aria-label=背景]') and len(calls)==6
    b.close()
    print('PASS three scenes, retry, 3 acts, restore, fork, mobile and custom')
