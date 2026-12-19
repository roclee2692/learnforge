from tempfile import TemporaryDirectory
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from learnforge import connection,mentor,life
from learnforge.store import LFError
import app
class Fake:
    kSecClass,kSecClassGenericPassword,kSecAttrService,kSecAttrAccount,kSecReturnData,kSecMatchLimit,kSecMatchLimitOne,kSecValueData=range(8)
    errSecItemNotFound=-25300
    data=None
    def SecItemCopyMatching(self,q,unused):return (0,self.data) if self.data else (self.errSecItemNotFound,None)
    def SecItemUpdate(self,q,d):
        if not self.data:return self.errSecItemNotFound
        self.data=d[self.kSecValueData]
        return 0
    def SecItemAdd(self,q,unused):
        self.data=q[self.kSecValueData]
        return 0,None
    def SecItemDelete(self,q):
        self.data=None
        return 0
fake=Fake()
app.LoopbackServer.connection=connection.Connection(fake)
def remote(opts,key,provider,config):
    assert key=='fixture-only' and provider=='river'
    return dict(message=dict(content='OK'),finish_reason='stop')
mentor.rpc=remote
with TemporaryDirectory() as tmp,sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome')
 for run in range(2):
  with app.serve(Path(tmp)/'lab') as (url,entry):
   p=b.new_page(viewport=dict(width=1180,height=840),color_scheme='dark')
   p.set_default_timeout(6000)
   p.goto(url+entry)
   if not run:
    p.click('.life-entry')
    p.click('.connect')
    expect(p.locator('dialog[open] input[type=checkbox]')).to_be_checked()
    p.fill('dialog[open] input[type=password]','fixture-only')
    p.get_by_role('button',name='测试并连接 River').click()
    expect(p.locator('.connect')).to_contain_text('AI 已连接')
    p.screenshot(path='docs/life-dark.png')
    assert 'fixture-only' not in str(app.LoopbackServer.connection.status())
    try:app.LoopbackServer.connection.resolve(dict(provider='official',model='other'))
    except LFError:pass
    else:raise AssertionError('provider mismatch')
   else:
    p.click('.world-entry')
    expect(p.locator('.plug')).to_contain_text('已连接 AI')
    for pick,date in [(1,'2008.07'),(0,'2010.02')]:
     p.locator('.decisions button').nth(pick).click()
     p.click('.commit')
     expect(p.locator('.pw h1')).to_have_text(date)
    expect(p.locator('.dossier')).to_contain_text('再加六个月')
    expect(p.locator('.dossier')).to_contain_text('统一了应用接口')
    p.fill('.board textarea','有什么风险？')
    p.click('.consult')
    expect(p.locator('.exchange')).to_contain_text('OK')
    p.screenshot(path='docs/board-dark.png')
    p.click('.theme-toggle')
    p.screenshot(path='docs/board-light.png')
    p.click('.plug')
    p.get_by_text('移除本机共享连接并断开').click()
    expect(p.locator('dialog input[type=password]')).to_be_visible()
    assert fake.data is None
   p.close()
 b.close()
for text in ('27岁，照旧。','70岁，重复镜头'):
 try:life.check_chapter([dict(scene=text)],[dict(lines=[dict(scene='58岁，重复镜头')])],70)
 except LFError:pass
 else:raise AssertionError('invalid chronology')
print('PASS restart, backend-only connection, wrong provider, forget, night mode, 2010 brief, age and replay')
