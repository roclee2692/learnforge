"""One LearnForge-only macOS generic password. The API never returns the password."""
import json
from . import mentor
from .store import LFError

SERVICE='studio.learnforge.connection'
ACCOUNT='active-provider-v1'

class Connection:
    def __init__(self,security):
        self.sec=security
        self.query={security.kSecClass:security.kSecClassGenericPassword,
                    security.kSecAttrService:SERVICE,security.kSecAttrAccount:ACCOUNT}

    def load(self):
        s=self.sec
        status,data=s.SecItemCopyMatching({**self.query,s.kSecReturnData:True,s.kSecMatchLimit:s.kSecMatchLimitOne},None)
        if status==s.errSecItemNotFound:return None
        if status:raise LFError('无法访问 LearnForge 钥匙串项目，原连接未修改。')
        try:
            record=json.loads(bytes(data))
            if set(record)!=set(('provider','config','model','key')):raise ValueError
            if record['model']!=mentor.route(record['provider'],record['config'])[2]:raise ValueError
            return record
        except Exception:
            raise LFError('已保存的连接配置需要重新验证。') from None

    def status(self):
        item=self.load()
        return dict(available=True,profile={k:item[k] for k in ('provider','model','config')} if item else None)

    def save(self,b,key):
        s=self.sec
        provider=b['provider']
        cfg=b['config'] if provider=='custom' else None
        model=mentor.route(provider,cfg)[2]
        if provider=='custom':
            import re
            if not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::443)?(?:/[a-zA-Z0-9._~/-]*)?',cfg['source']):raise LFError('来源地址无效。')
        data=json.dumps(dict(provider=provider,model=model,config=cfg,key=key)).encode()
        values={s.kSecValueData:data}
        status=s.SecItemUpdate(self.query,values)
        if status==s.errSecItemNotFound:
            status,_=s.SecItemAdd({**self.query,**values},None)
        if status:raise LFError('无法保存连接。')

    def forget(self):
        s=self.sec
        status=s.SecItemDelete(self.query)
        if status not in (0,s.errSecItemNotFound):raise LFError('无法移除 LearnForge 已存连接。')
        return dict(available=True,profile=None)

    def resolve(self,b):
        item=self.load()
        if not item or b.get('provider')!=item['provider'] or b.get('model')!=item['model'] or (
            item['provider']=='custom' and b.get('config')!=item['config']):
            raise LFError('共享连接已改变，请重新载入或连接。')
        return item['key']
