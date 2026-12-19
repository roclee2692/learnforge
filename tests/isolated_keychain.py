"""Exercise only a disposable, randomly named macOS test item; never use the real app selector."""
import uuid,secrets
import Security
from learnforge.connection import Connection
from learnforge.mentor import ROUTES
service='studio.learnforge.fixture.'+uuid.uuid4().hex
def scoped():
    c=Connection(Security)
    c.query[Security.kSecAttrService]=service
    c.query[Security.kSecAttrAccount]='disposable-test'
    return c
c=scoped()
assert not c.status()['profile']
try:
    for provider in ('river','official'):
        key=secrets.token_hex(18)
        body=dict(provider=provider,model=ROUTES[provider][2])
        c.save(body,key)
        other=scoped()
        assert key not in str(other.status()) and other.resolve(body)==key
finally:
    c.forget()
assert not scoped().status()['profile']
print('PASS macOS Security isolated dummy add, restore, replace and forget')
