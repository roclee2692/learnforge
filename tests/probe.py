"""Offline contract and browser test. The network call is replaced before launch."""
from pathlib import Path
from tempfile import TemporaryDirectory
from app import serve
from learnforge import mentor
from learnforge.labgrid import grid
from learnforge.store import LFError
from playwright.sync_api import sync_playwright,expect
import json
lab=dict(title='灯离纸面越远，照度如何变化？',question='距离翻倍后，你预测照度变为多少？',assumptions='理想点光源，垂直照射，不考虑环境光。',xLabel='距离 (m)',aLabel='光强 (cd)',yLabel='照度 (lx)',formula='a/x**2',xMin=1,xMax=5,aMin=50,aMax=150)
for f in ['x','a/0','x.__class__','open(x)','a**(10**60)','x+a+foo']:
 try:grid(dict(lab,formula=f))
 except LFError:continue
 else:raise AssertionError(f)
assert grid(lab)['ys'][20][20]==25
calls=[]
def fixture(payload,key,provider,config):
 assert provider=='river' and payload['model']=='deepseek-ai/DeepSeek-V4.1-Flash'
 assert 'thinking' not in payload
 calls.append(payload)
 if len(calls)==1:raise LFError('测试拒绝')
 if 'response_format' in payload:
  text=json.dumps(lab,ensure_ascii=False)
 elif len(calls)==2:text='OK'
 elif len(calls)==3:text='如果光均匀散开，距离翻倍后，光摊开的面积会怎样变？'
 elif len(calls)==4:text='只沿一个方向扩展才会翻倍。球面有两个方向，你如何检验它？'
 else:text='你观察到照度只剩四分之一。若换成面光源，哪条假设需要调整？'
 return dict(message={'content':text},finish_reason='stop')
mentor.rpc=fixture
with TemporaryDirectory() as tmp,serve(Path(tmp)/'lab') as (url,entry),sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome')
 p=b.new_page(viewport={'width':1370,'height':930},color_scheme='light')
 p.set_default_timeout(4500)
 errors=[]
 p.on('pageerror',lambda e:errors.append(e.name))
 def click(t):p.get_by_role('button',name=t,exact=True).first.click()
 p.goto(url+entry)
 click('连接 API')
 p.locator('.provider-choices button').last.click()
 p.locator('.api-dialog input').first.fill('River')
 assert 'River' in p.locator('.api-dialog textarea').first.input_value()
 field=p.locator('.api-dialog textarea').last
 field.fill('{"key":"not-a-key"}')
 click('检查配置 · 暂不联网')
 expect(p.locator('.api-dialog [role=alert]')).to_contain_text('五个字段')
 field.fill('```json\n'+json.dumps(dict(protocol='chat_completions',base_url='https://api.river.ai/v1/chat/completions',model='deepseek-ai/DeepSeek-V4.1-Flash',source='https://docs.river.ai/guides/inference/',json_mode=True))+'\n```')
 click('检查配置 · 暂不联网')
 expect(p.locator('.api-dialog input[type=password]')).to_be_disabled()
 p.locator('.api-dialog input[type=checkbox]').check()
 expect(p.locator('.api-dialog input[type=password]')).to_be_enabled()
 assert not calls
 p.click('.provider-choices button:first-child')
 p.fill('dialog[open] input[type=password]','sample-secret')
 p.click('.provider-choices button:nth-child(2)')
 assert not p.input_value('dialog[open] input')
 p.click('.provider-choices button:first-child')
 p.locator('dialog[open]').screenshot(path='docs/river.png')
 click('关闭')
 p.fill('#inquiry','初始问题')
 p.click('.direct-chat')
 expect(p.locator('.composer-input')).to_have_value('初始问题')
 click('连接 API · River / DeepSeek')
 p.fill('dialog[open] input','fixture-only')
 click('测试并连接 River')
 expect(p.locator('dialog[open] [role=alert]')).to_contain_text('测试拒绝')
 click('测试并连接 River')
 expect(p.locator('.mentor-bar')).to_contain_text('辩论')
 c=p.locator('.composer-input')
 normal=p.get_by_role('button',name='普通对话',exact=True)
 expect(normal).to_have_attribute('aria-pressed','true')
 click('苏格拉底追问')
 c.fill('距离翻倍照度会减半吗？')
 c.press('Enter')
 expect(p.locator('.d-bar')).to_have_count(1)
 click('给点提示')
 assert '具体例子' in c.input_value()
 click('辩论')
 c.fill('我认为面积会翻倍')
 c.press('Enter')
 expect(p.locator('.d-bar')).to_have_count(2)
 assert len(calls[-1]['messages'])==4 and '辩论' in calls[-1]['messages'][0]['content']
 click('生成实验 ↗')
 p.fill('.live-lab textarea','固定光强，距离翻倍时，照度减半。')
 assert lab['assumptions'] not in p.locator('.live-lab').inner_text()
 click('开始验证 →')
 sliders=p.locator('.live-lab input[type=range]')
 sliders.first.press('Home')
 click('设为基准')
 sliders.first.focus()
 for i in range(2):sliders.first.press('PageUp')
 sliders.first.press('End')
 expect(p.locator('.lab-read b')).to_have_text('4')
 sliders.first.press('Home')
 for i in range(20):sliders.first.press('ArrowRight')
 expect(p.locator('.lab-read b')).to_have_text('25')
 exact=p.locator('.live-lab input[type=number]').first
 exact.fill('3')
 exact.press('Enter')
 expect(p.locator('.lab-read b')).to_have_text('11.111')
 exact.fill('2')
 exact.press('Enter')
 click('设为基准')
 click('x 翻倍，保持 a 不变')
 expect(p.locator('.lab-read b')).to_have_text('6.25')
 expect(p.locator('.compare-live')).to_contain_text('0.25 倍')
 p.locator('.live-lab').scroll_into_view_if_needed()
 p.locator('.live-lab').screenshot(path='docs/fixture-lab.png')
 click('引用结果追问 ↗')
 assert 'y=25' in c.input_value() and 'y=6.25' in c.input_value()
 c.press('Enter')
 expect(p.locator('.d-bar')).to_have_count(4)
 assert '尚未直接检验' in calls[-1]['messages'][0]['content']
 assert 'y=25' in calls[-1]['messages'][-1]['content']
 assert p.evaluate("!JSON.stringify(localStorage).includes('fixture-only')")
 click('辩论')
 expect(normal).to_have_attribute('aria-pressed','true')
 click('苏格拉底追问')
 click('普通对话')
 c.fill('小于 A 吗？')
 c.press('Enter')
 expect(p.locator('.d-bar')).to_have_count(5)
 assert calls[-1]['messages'][0]['content']==mentor.GUIDES['normal']+'\n'+mentor.LESSON_GUIDE
 expect(p.locator('.is-assistant').last.locator('.help-turn')).to_have_count(0)
 p.click('.composer-modes button:last-child')
 click('断开并更换密钥')
 click('关闭')
 expect(p.locator('.mentor-bar')).to_contain_text('连接 API')
 p.goto(url+'/studio#goals')
 p.reload()
 p.fill('textarea[aria-label="学习目标"]','逐步读懂反证法')
 p.get_by_text('自定第一步、原始资料与经验匹配（可选）').click()
 p.fill('input[aria-label="第一步"]','上界何时不成立？')
 p.locator('.goals footer .lf-btn-primary').first.click()
 expect(p.locator('#note')).not_to_be_visible()
 p.get_by_text('自己练习（可选）').click()
 p.fill('#note','小于 A 吗？')
 click('保存并继续')
 expect(p.locator('.goals article')).to_contain_text('小于 A 吗？')
 before=len(calls)
 click('普通对话 · 继续聊这个问题')
 draft=c.input_value()
 assert '上界何时不成立' in draft and '小于 A' in draft and '脱离示例' not in draft
 assert len(calls)==before
 assert not errors,errors
 b.close()
print('PASS offline contract and UI, 6 invalid expressions, three modes, goal draft, hypothesis and measurements, disconnect')
