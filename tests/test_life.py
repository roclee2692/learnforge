from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app import serve
from learnforge import life,mentor
from playwright.sync_api import sync_playwright,expect

calls=[]
def fixture(opts,key,provider,config):
    if len(opts['messages'])==1:text='OK'
    else:
        assert opts['response_format']=={'type':'json_object'}
        ctx=json.loads(opts['messages'][-1]['content'])
        calls.append(ctx)
        assert len(ctx['worlds'])==3 and len(ctx['axes'])==10
        lines=[dict(id=i,scene=str(ctx['ages'][1])+'岁，第'+str(i)+'个世界，'+chr(0x4e00+ctx['ages'][1])*30+ctx['decision'],cause='环境改变了可用时间。',wonder='地球如何旋转？',shift=[i-1]*10) for i in range(3)]
        text=json.dumps(dict(common=[1]+[0]*9,lines=lines[:2] if len(calls)==1 else lines))
    return dict(message=dict(content=text),finish_reason='stop')
mentor.rpc=fixture
with TemporaryDirectory() as td,serve(Path(td)/'mock') as (url,entry),sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome')
    p=b.new_page(viewport=dict(width=1180,height=820))
    p.set_default_timeout(5500)
    errors=[]
    p.on('pageerror',lambda e:errors.append(e.name))
    p.goto(url+entry)
    p.click('.life-entry')
    p.wait_for_selector('.advance')
    p.screenshot(path='docs/life.png')
    p.set_viewport_size(dict(width=390,height=844))
    assert p.locator('.lives').evaluate('e=>e.scrollWidth<=e.clientWidth')
    p.set_viewport_size(dict(width=1180,height=820))
    p.click('.event summary')
    p.locator('.event textarea').last.fill('了解宇宙')
    p.fill('.write-life textarea','邀请朋友一起观测海岸星空')
    p.click('.advance')
    p.click('.provider-choices button:first-child')
    p.fill('dialog[open] input','fixture-only')
    p.get_by_role('button',name='测试并连接 River').click()
    expect(p.locator('.connect')).to_contain_text('AI 已连接')
    p.click('.advance')
    expect(p.locator('.lives [role=alert]')).to_contain_text('未推进')
    expect(p.locator('.write-life textarea')).to_have_value('邀请朋友一起观测海岸星空')
    assert len(calls)==1
    p.click('.advance')
    expect(p.locator('.story')).to_have_count(3)
    assert calls[1]['history']==[] and calls[1]['wish']=='了解宇宙'
    p.click('.measure summary')
    expect(p.locator('tbody tr')).to_have_count(10)
    for i in range(1,7):
        p.fill('.write-life textarea','我希望继续看星空，写下第'+str(i)+'份观测手记')
        p.click('.advance')
        expect(p.locator('.agebar button[aria-pressed=true]')).to_have_text(str(life.AGES[i+1]))
        assert len(calls[-1]['history'])==i
    assert calls[-1]['last'] and len(calls)==8
    expect(p.locator('.letters section button')).to_have_count(21)
    p.reload()
    expect(p.locator('.letters section button')).to_have_count(21)
    p.get_by_role('button',name='18',exact=True).click()
    expect(p.locator('.opening')).to_be_visible()
    p.get_by_role('button',name='35',exact=True).click()
    p.locator('.replay button').first.click()
    expect(p.locator('.agebar button[aria-pressed=true]')).to_have_text('27')
    p.locator('.samples button').first.click()
    p.click('.demo')
    expect(p.locator('.chosen')).to_contain_text('规则示例')
    p.click('.saves')
    expect(p.locator('.tree button')).to_have_count(9)
    p.locator('.tree button').nth(1).click()
    expect(p.locator('.letters section button')).to_have_count(21)
    assert not errors,errors
    db=(Path(td)/'mock/learner/life-branches-v1.json').read_text()
    assert 'fixture-only' not in db and len(json.loads(db)['nodes'])==9
    b.close()
print('PASS full life, 3 futures, 10 axes, malformed response, branch, restart, privacy')

with TemporaryDirectory() as td:
    from learnforge.store import Data
    data=Data(Path(td))
    f=life.handle(data,dict(op='read'))
    for k in (0,1,2):
        f=life.handle(data,dict(op='demo',rev=f['rev'],k=k))
    discarded=f['path'][2]['choice']
    f=life.handle(data,dict(op='switch',rev=f['rev'],id=1))
    f=life.handle(data,dict(op='live',choice='改学音乐',provider='river',rev=f['rev']),'fixture-only')
    assert len(calls[-1]['history'])==1 and discarded not in str(calls[-1])
    assert len(f['path'])==2 and len(f['archive'])==5
    try:life.handle(data,dict(op='demo',rev=f['rev']-1,k=0))
    except life.Conflict:pass
    else:raise AssertionError('stale overwrite')
    assert life.handle(data,dict(op='read'))==f
print('PASS fork context isolation and stale writes')
