from pathlib import Path
from tempfile import TemporaryDirectory
from app import serve
from playwright.sync_api import sync_playwright, expect
with TemporaryDirectory() as tmp, sync_playwright() as pw:
 root=Path(tmp)/'demo'
 b=pw.chromium.launch(channel='chrome')
 p=b.new_page(viewport=dict(width=1280,height=875),color_scheme='light')
 p.set_default_timeout(4700)
 errors=[]
 p.on('pageerror',lambda e:errors.append(e.name))
 def button(name):return p.get_by_role('button',name=name,exact=True).first
 def chat():
  p.goto(url+entry)
  p.locator('.mast nav button',has_text='AI 会话').click()
  p.locator('.composer-input').wait_for()
 with serve(root) as (url,entry):
  chat()
  c=p.locator('.composer-input')
  c.fill('用关系代数讲清自然连接')
  c.press('Enter')
  p.locator('.d-bar').first.wait_for()
  c.fill('已有草稿')
  def select():
   return p.locator('.is-assistant .msg-bubble').first.evaluate("""el=>{
   const t=document.createTreeWalker(el,NodeFilter.SHOW_TEXT)
   while(t.nextNode()){
    const idx=t.currentNode.data.indexOf("⋈ 是连接");if(idx<0)continue
    const r=new Range()
    r.setStart(t.currentNode,idx)
    r.setEnd(t.currentNode,idx+5)
    const s=getSelection()
    s.removeAllRanges();s.addRange(r)
    return s.toString()
   }}""")
  c.blur()
  q=select()
  button('引用').click()
  assert c.input_value()=='已有草稿\n\n> '+q+'\n',len(c.input_value())
  c.fill('')
  p.wait_for_timeout(150)
  p.locator(".composer-input").blur()
  select()
  button('质疑').click()
  expect(p.locator('dialog[open] blockquote')).to_have_text(q)
  button('假设').click()
  p.fill('[aria-label="我的想法"]','如果两张表恰巧有同名但含义不同的列，自然连接会不会漏掉本应保留的行？')
  p.screenshot(path='docs/dialogue.png')
  button('保存并追问 ↗').click()
  expect(c).to_have_value(__import__('re').compile('.*我的假设.*',__import__('re').S))
  assert p.locator('.is-user.msg-row').count()==1
  c.press('Enter')
  expect(p.locator('.d-bar')).to_have_count(2)
  expect(p.locator('.is-assistant .msg-bubble').last).to_contain_text('预设追问')
  button('批注').click()
  p.fill('[aria-label="我的想法"]','本地批注')
  button('保存笔记').click()
  p.locator('dialog[open]').wait_for(state='hidden')
  assert not c.input_value()
 with serve(root) as (url,entry):
  chat()
  button('思辨笔记').click()
  expect(p.locator('dialog article')).to_have_count(2)
  p.fill('dialog input','同名')
  expect(p.locator('dialog article')).to_have_count(1)
  button('补充反思').click()
  p.fill('[aria-label="反思"]','先列出所有同名列，再看它们是否具有同样的语义。')
  button('保存笔记').click()
  p.locator('dialog[open]').wait_for(state='hidden')
  button('思辨笔记').click()
  expect(p.locator('dialog article')).to_contain_text('先列出')
  p.set_viewport_size(dict(width=390,height=844))
  p.screenshot(path='docs/reflection.png')
  button('引用到当前对话').click()
  assert c.input_value()=='> '+q+'\n'
  assert not errors,errors
 b.close()
 print('PASS selection, draft, note, follow-up, reflection, restart, cross-chat')
