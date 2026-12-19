"""LearnForge desktop. No shared browser profile, public listener or shell bridge."""
import contextlib
import json
import os
import secrets
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

from init_library import prepare
from learnforge import web

_SERVE_SET_ENV = {
    'LF_PREVIEW_ONLY': '1',
    'LF_DESKTOP': '1',
    'LF_MCP_NO_LOG': '1',
    'LF_MCP_NO_WEB': '1',
}
_SERVE_POP_ENV = ('LF_PROVIDER_KEY', 'DEEPSEEK_API_KEY', 'LF_DISABLED_PREVIEW', 'LF_PROVIDER_URL')


class LoopbackServer(web.Server):
    def server_bind(self):
        # The host is a fixed loopback literal. No network name lookup needed.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class DesktopHandler(web.Handler):
    def parse_request(self):
        if not super().parse_request():
            return False
        host = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != host or self.headers.get('Origin', 'http://'+host) != 'http://'+host:
            self.send_error(403)
            return False
        if self.command == 'GET' and secrets.compare_digest(self.path.encode(), self.server.entry.encode()):
            self.send_response(303)
            self.send_header('Set-Cookie', f'{self.server.cookie}; HttpOnly; SameSite=Strict; Path=/')
            self.send_header('Location', '/studio?connect=river#chat' if '--connect-river' in sys.argv else '/studio#cards' if '--cards' in sys.argv else '/studio#german' if '--german' in sys.argv else '/studio#lenses' if '--lenses' in sys.argv else '/studio#life' if '--life' in sys.argv else '/studio#world' if '--world' in sys.argv else '/studio#explore')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return False
        cookies = [part.strip() for part in self.headers.get('Cookie', '').split(';') if part.strip()]
        expected = self.server.cookie.encode('utf-8')
        if not any(secrets.compare_digest(part.encode('utf-8'), expected) for part in cookies):
            self.send_error(403)
            return False
        return True


@contextlib.contextmanager
def serve(root):
    touched = ('LF_DATA', *_SERVE_SET_ENV.keys(), *_SERVE_POP_ENV)
    saved_env = {name: os.environ.get(name) for name in touched}
    try:
        os.environ['LF_DATA'] = str(root)
        os.environ.update(_SERVE_SET_ENV)
        for name in _SERVE_POP_ENV:
            os.environ.pop(name, None)
        prepare(root)
        with LoopbackServer(('127.0.0.1', 0), DesktopHandler) as srv:
            if sys.platform == 'darwin' and root == Path.home() / 'LearnForge-3.1-RC':
                try:
                    import Security
                    from learnforge.connection import Connection
                    srv.connection = Connection(Security)
                except ImportError:
                    srv.connection = None
            srv.entry = '/launch/' + secrets.token_urlsafe(32)
            srv.cookie = 'lf' + str(srv.server_port) + '=' + secrets.token_urlsafe(32)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                yield f'http://127.0.0.1:{srv.server_port}', srv.entry
            finally:
                srv.shutdown()
                thread.join(timeout=3)
    finally:
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def check():
    cards_draft = [
        ['A'],
        ['C'],
        ['C', 'A'],
        ['with'],
        ['joined'],
        ['A few months later, I was finally able to solve these problems on my own, and I was proud of myself.'],
    ]
    cards_expected = [
        ['A'],
        ['C'],
        ['A', 'C'],
        ['with'],
        ['joined'],
        cards_draft[5],
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / '新学习库'
        for i in range(2):
            with serve(root) as (base, entry):
                client = build_opener(ProxyHandler({}), HTTPCookieProcessor())

                def get(url, body=None):
                    with client.open(Request(base + url, body, headers={'Content-Type': 'application/json'}), timeout=6) as response:
                        return response.read()

                try:
                    get('/api/overview')
                    raise RuntimeError('unauthenticated request accepted')
                except HTTPError as e:
                    if e.code != 403:
                        raise
                if b'/studio/assets/' not in get(entry):
                    raise RuntimeError('UI missing')
                if len(json.loads(get('/api/lenses', b'{"op":"list"}'))['catalog']) != 4:
                    raise RuntimeError('Lenses unavailable')
                life = json.loads(get('/api/life', b'{"op":"read"}'))
                if life['active'] != i or len(life['axes']) != 10:
                    raise RuntimeError('Life resume failed')
                if not i:
                    get('/api/life', b'{"op":"demo","k":1,"rev":0}')
                frame = json.loads(get('/api/world', b'{"op":"read"}'))
                if frame['active'] != i or not frame['skill']:
                    raise RuntimeError('World resume failed')
                if not i:
                    get('/api/world', b'{"op":"choose","rev":0,"pick":1}')

                # /api/cards: anti-spoiler -> save -> restart restore -> submit -> reset
                sheet = json.loads(get('/api/cards', b'{"op":"read"}'))
                if sheet['submitted'] or len(sheet['items']) != 6:
                    raise RuntimeError('Cards initial state invalid')
                if ({'score', 'gold', 'feedback'} & sheet.keys()
                        or any(set(item) != {'kind', 'q', 'options'} for item in sheet['items'])):
                    raise RuntimeError('Cards answer exposed before submit')
                if not i:
                    saved = json.loads(get('/api/cards', json.dumps(
                        {'op': 'save', 'rev': sheet['rev'], 'answers': cards_draft}
                    ).encode('utf-8')))
                    if (saved['submitted'] or saved['answers'] != cards_expected
                            or {'score', 'gold', 'feedback'} & saved.keys()
                            or any('key' in item or 'why' in item for item in saved['items'])):
                        raise RuntimeError('Cards save failed or leaked keys')
                else:
                    if sheet['answers'] != cards_expected:
                        raise RuntimeError('Cards draft not restored after restart')
                    graded = json.loads(get('/api/cards', json.dumps(
                        {'op': 'submit', 'rev': sheet['rev'], 'answers': sheet['answers']}
                    ).encode('utf-8')))
                    if (not graded['submitted'] or graded.get('score') != 5
                            or not graded.get('gold')
                            or any('key' not in item or 'why' not in item for item in graded['items'])):
                        raise RuntimeError('Cards submit grading failed')
                    cleared = json.loads(get('/api/cards', json.dumps(
                        {'op': 'reset', 'rev': graded['rev']}
                    ).encode('utf-8')))
                    if (cleared['submitted'] or cleared['answers'] != [[] for _ in range(6)]
                            or {'score', 'gold', 'feedback'} & cleared.keys()):
                        raise RuntimeError('Cards reset failed')
                    disk = json.loads((root / 'learner' / 'english-cards-v1.json').read_text(encoding='utf-8'))
                    if len(disk.get('history', [])) != 1 or not disk['history'][0].get('submitted'):
                        raise RuntimeError('Cards history not preserved on reset')

                def call(op, **args):
                    return json.loads(get('/api/call', json.dumps({'name': 'lf_' + op, 'arguments': args}).encode()))['data']

                if not i:
                    g = call('goal_start', goal='静物摄影', equipment='eyes', request_id='app')
                    call('goal_observe', goal_id=g['id'], revision=0, note='左侧暗', request_id='1')
                    q = call('quiz', pack='os', ids=['os-seed-0001'])['questions'][0]
                    if 'answer' in q:
                        raise RuntimeError('answer exposed')
                    call('submit', answers=[{'q': q['id'], 'given': 'A'}], idempotency_key='check-1')
                if call('goal_resume')['revision'] != 1:
                    raise RuntimeError('progress missing')
                if len(json.loads(get('/api/overview'))['packs']) != 9:
                    raise RuntimeError('pack missing')
    if sys.stdout:
        print('PASS cards, life and world resume, desktop startup, local access, 9 packs, quiz, saved progress after restart')


def main():
    if '--check' in sys.argv:
        check()
        return
    import webview
    testing = '--window-check' in sys.argv
    with contextlib.ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())) / 'test' if testing else Path.home() / 'LearnForge-3.1-RC'
        try:
            base, entry = stack.enter_context(serve(root))
        except Exception:
            if testing:
                raise
            webview.create_window('LearnForge', html='<meta charset="utf-8"><h2>学习库无法打开</h2><p>请检查主目录中 LearnForge-3.1-RC 的写入权限与学习库标记。请先备份，勿删除原有记录。</p>', width=510, height=230)
            webview.start()
            return
        window = webview.create_window('LearnForge 3.8.1', base + entry, width=1180, height=800, min_size=(760, 520),
                                       background_color='#FAF9F5', text_select=True, zoomable=True, focus=not testing)
        verified = threading.Event()
        failure = []

        def inspect():
            try:
                for _ in range(120):
                    time.sleep(.25)
                    try:
                        if '--cards' in sys.argv:
                            window.run_js("""(() => {
                                const page=document.querySelector('.cards-page')
                                if(location.hash!=='#cards' || !page)return
                                const alert=page.querySelector('[role="alert"]')
                                if(alert && alert.textContent && alert.textContent.trim()){
                                    location.hash='cards-err:' + encodeURIComponent(alert.textContent.trim().slice(0, 160))
                                    return
                                }
                                const title=page.querySelector('h1')
                                const option=page.querySelector('.cards-option[data-letter="A"]')
                                const index=page.querySelector('.cards-index button')
                                if(title?.textContent.includes('互动答题卡') && option?.getClientRects().length
                                   && option.textContent.trim() && index?.getClientRects().length)location.hash='cards-ok'
                            })()""")
                            url = window.get_current_url() or ''
                            if '#cards-err' in url:
                                detail = unquote(url.split('#cards-err:', 1)[1]) if '#cards-err:' in url else 'alert visible'
                                failure.append(f'Cards window reported alert: {detail}')
                                return
                            if url.endswith('#cards-ok'):
                                verified.set()
                                return
                            continue
                        if '--german' in sys.argv:
                            window.run_js("""(() => {
                              if(document.querySelectorAll('.de-unit').length>=9 && document.querySelector('.de-voice[data-ready="yes"]'))location.hash='de-ok'
                            })()""")
                            if (window.get_current_url() or '').endswith('#de-ok'):
                                verified.set()
                                return
                            continue
                        if '--lenses' in sys.argv:
                            window.run_js("""(() => {
                                if(document.querySelectorAll('.lens-cases button').length!==4)return
                                const sample=document.querySelector('.lens section details')
                                if(sample && !sample.open)sample.querySelector('summary').click()
                                if(document.querySelectorAll('.lens details[open] article').length===3)location.hash='lenses-verified'
                            })()""")
                            if (window.get_current_url() or '').endswith('#lenses-verified'):
                                verified.set()
                                return
                            continue
                        if '--life' in sys.argv:
                            if (root / 'learner/life-branches-v1.json').is_file():
                                verified.set()
                                return
                            window.run_js("""(() => {
                              const demo=document.querySelector('.lives .demo')
                              if(demo){if(!demo.disabled)demo.click()}
                              else document.querySelector('.lives .samples button')?.click()
                            })()""")
                            continue
                        if (root / 'learner/inquiries-v1.json').is_file():
                            verified.set()
                            return
                        window.run_js("""(() => {
                          if(document.readyState!=='complete'||document.querySelector('.paper'))return
                          const e=document.querySelector('.launchbox textarea')
                          const go=document.querySelector('.launchbox .go')
                          if(!e||!go||go.disabled)return
                          if(e.value!=='窗边静物摄影'){
                            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'窗边静物摄影')
                            e.dispatchEvent(new Event('input',{bubbles:true}))
                          }else if(!go.dataset.tested){
                            go.dataset.tested='yes'
                            go.click()
                          }
                        })()""")
                    except Exception:
                        # Retry transient WebView JS / URL bridge failures during startup.
                        continue
            finally:
                try:
                    window.destroy()
                except Exception:
                    pass

        webview.start(inspect if testing else None, private_mode=True)
        if testing:
            if failure:
                raise RuntimeError(failure[0])
            if not verified.is_set():
                raise RuntimeError('Window check failed')
            if sys.stdout:
                print('PASS native cards window' if '--cards' in sys.argv else 'PASS German phonetics window' if '--german' in sys.argv else 'PASS native lenses' if '--lenses' in sys.argv else 'PASS native life window and first decision' if '--life' in sys.argv else 'PASS native window and create inquiry')


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        main()
    except Exception:
        if '--check' in sys.argv or '--window-check' in sys.argv:
            import traceback
            tb = traceback.format_exc()
            if sys.stderr:
                try:
                    print(tb, file=sys.stderr, end='', flush=True)
                except Exception:
                    pass
            try:
                log_path = Path(tempfile.gettempdir()) / 'learnforge-check-failure.txt'
                with log_path.open('w', encoding='utf-8') as f:
                    f.write(tb)
            except Exception as log_exc:
                if sys.stderr:
                    try:
                        print(f'Warning: failed to write failure log: {log_exc}', file=sys.stderr, flush=True)
                    except Exception:
                        pass
            sys.exit(1)
        raise
