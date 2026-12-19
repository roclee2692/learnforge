from pathlib import Path
from itertools import product
from tempfile import TemporaryDirectory
from app import serve
from learnforge import mentor,world
from playwright.sync_api import sync_playwright,expect
outcomes=set()
for picks in product(range(3),repeat=5):
    path=[dict(pick=x,note='') for x in picks]
    s,log=world.play(path)
    assert all(0<=v<=100 for row in log for v in row['state'])
    assert world.play(path)==(s,log)
    outcomes.add(world.ending(path,s))
assert len(outcomes)>=5
print('243 paths, endings',len(outcomes),flush=True)
calls=[]
def model(opts,key,provider,config):
    calls.append(opts['messages'])
    if len(calls)==2:raise world.LFError('模拟限流')
    return dict(message=dict(content='OK' if len(calls)==1 else '先让测试组直接汇报。'),finish_reason='stop')
mentor.rpc=model
with TemporaryDirectory() as td,serve(Path(td)/'test') as (url,entry),sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome')
    p=b.new_page(viewport=dict(width=1180,height=800))
    p.set_default_timeout(5500)
    errors=[]
    p.on('pageerror',lambda e:errors.append(e.name))
    p.goto(url+entry)
    p.click('.world-entry')
    expect(p.locator('.cover h1')).to_have_text('2007.01')
    assert '微软' not in p.locator('.pw').inner_text()
    p.screenshot(path='docs/world.png')
    p.set_viewport_size(dict(width=390,height=844))
    assert p.locator('.pw').evaluate('e=>e.scrollWidth<=e.clientWidth')
    p.screenshot(path='docs/world-mobile.png')
    p.set_viewport_size(dict(width=1180,height=800))
    p.click('.plug')
    p.click('.provider-choices button:first-child')
    p.fill('dialog[open] input','fixture-only')
    p.get_by_role('button',name='测试并连接 River').click()
    expect(p.locator('.plug')).to_contain_text('已连接')
    p.fill('.board textarea','从哪开始？')
    p.click('.consult')
    expect(p.locator('.pw [role=alert]')).to_contain_text('模拟限流')
    p.click('.consult')
    expect(p.locator('.exchange')).to_have_count(1)
    p.locator('.roles button').nth(1).click()
    p.fill('.board textarea','会花多少钱？')
    p.click('.consult')
    expect(p.locator('.exchange')).to_have_count(2)
    assert '财务主管' in calls[-1][0]['content'] and '测试组' in calls[-1][-2]['content']
    assert '微软' not in str(calls[-1])
    def choose(k):
        p.locator('.decisions button').nth(k).click()
        p.click('.commit')
        expect(p.locator('.commit')).not_to_have_text('存档中…')
    p.fill('.copy input','我看好触控')
    for k in (1,0,0,1,2):choose(k)
    expect(p.locator('.review')).to_have_count(5)
    assert '我看好触控' in p.locator('.review').first.inner_text()
    p.fill('.board textarea','我的决策怎么样？')
    p.click('.consult')
    expect(p.locator('.exchange')).to_have_count(1)
    assert '独立复盘员' in calls[-1][0]['content'] and '微软' in calls[-1][1]['content']
    p.screenshot(path='docs/world-end.png')
    p.reload()
    expect(p.locator('.review')).to_have_count(5)
    p.locator('.review button').last.click()
    choose(0)
    expect(p.locator('.cover h2')).to_contain_text('易主')
    p.click('.archive')
    expect(p.locator('.paths>div')).to_have_count(7)
    p.locator('.paths>div').nth(5).locator('button').first.click()
    expect(p.locator('.review')).to_have_count(5)
    expect(p.locator('.exchange')).to_have_count(1)
    assert not errors,errors
    assert 'fixture-only' not in (Path(td)/'test/learner/nokia-world-v1.json').read_text()
    b.close()
print('PASS world, AI retry and context, disclosure, mobile, reload, fork, restore')
