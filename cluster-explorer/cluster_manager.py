import atexit
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser

from flask import Flask, jsonify, request, Response
from waitress import create_server

ROOT = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
ASSETS = Path(getattr(sys, '_MEIPASS', ROOT))
DATA = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Rancher-Lite' / 'Cluster-Explorer'
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'connections.dat'
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.RLock()
SESSIONS = {}
STATE = {'configs': [], 'selected': ''}
ORIGIN = ''
app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024


class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def crypt(data, decrypt=False):
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dest = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(dest.data)


def save():
    temp = DB.with_suffix('.tmp')
    temp.write_bytes(crypt(json.dumps(STATE, ensure_ascii=False).encode()))
    os.replace(temp, DB)


def kubectl(path, *args):
    env = dict(os.environ, KUBECONFIG=str(path))
    result = subprocess.run([str(ROOT / 'kubectl.exe'), '--kubeconfig', str(path), *args],
                            env=env, capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError('配置解析失败，请检查格式；通过网页上传时，证书和密钥需内嵌在 kubeconfig 中。')
    return json.loads(result.stdout.decode('utf-8-sig'))


def add_config(name, path, uploaded=False):
    if uploaded:
        # Inspect references before flattening: an uploaded file must not read arbitrary local files.
        raw = kubectl(path, 'config', 'view', '--raw', '-o', 'json')
        for entry in raw.get('clusters', []):
            if entry.get('cluster', {}).get('certificate-authority'):
                raise ValueError('请使用内嵌 certificate-authority-data 的 kubeconfig。')
        for entry in raw.get('users', []):
            if any(entry.get('user', {}).get(k) for k in ('client-certificate', 'client-key', 'tokenFile')):
                raise ValueError('请使用内嵌证书、密钥和 token 的 kubeconfig。')
    obj = kubectl(path, 'config', 'view', '--raw', '--flatten', '-o', 'json')
    contexts = obj.get('contexts') or []
    if not contexts:
        raise ValueError('文件中没有可用的 context。')
    clusters = {x['name'] for x in obj.get('clusters', [])}
    if any(x.get('context', {}).get('cluster') not in clusters for x in contexts):
        raise ValueError('context 引用的 cluster 不存在。')
    content = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    ident = hashlib.sha256(content.encode()).hexdigest()[:20]
    if not any(x['id'] == ident for x in STATE['configs']):
        STATE['configs'].append({'id': ident, 'name': name, 'config': obj})
    return ident


def entries():
    result = []
    for cfg in STATE['configs']:
        for ctx in cfg['config']['contexts']:
            ident = cfg['id'] + ':' + ctx['name']
            result.append({'id': ident, 'file': cfg['name'], 'context': ctx['name'],
                           'namespace': ctx['context'].get('namespace', 'default'),
                           'connected': ident in SESSIONS and SESSIONS[ident]['process'].poll() is None})
    return result


def stop_session(session):
    p = session['process']
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    session['temp'].cleanup()


def cleanup():
    for session in list(SESSIONS.values()):
        try:
            stop_session(session)
        except OSError:
            pass


atexit.register(cleanup)


def connect(ident):
    if ident in SESSIONS:
        if SESSIONS[ident]['process'].poll() is None:
            return SESSIONS[ident]['url']
        stop_session(SESSIONS.pop(ident))
    cfg_id, ctx = ident.split(':', 1)
    cfg = next((x for x in STATE['configs'] if x['id'] == cfg_id), None)
    if not cfg or ctx not in [x['name'] for x in cfg['config']['contexts']]:
        raise ValueError('连接不存在，请重新选择环境。')
    temp = tempfile.TemporaryDirectory(prefix='session-', dir=DATA)
    path = Path(temp.name) / 'kubeconfig'
    path.write_text(json.dumps(cfg['config']), encoding='utf-8')
    try:
        probe = subprocess.run([str(ROOT / 'kubectl.exe'), '--kubeconfig', str(path),
                                '--context', ctx, '--request-timeout=8s', 'get', '--raw=/version'],
                               capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
        if probe.returncode:
            raise ValueError('无法访问 Kubernetes API，请检查网络、凭据及认证插件。')
    except Exception:
        temp.cleanup()
        raise
    p = subprocess.Popen([str(ROOT / 'steve.exe'), '--kubeconfig', str(path), '--context', ctx],
                         cwd=ROOT, env=dict(os.environ, KUBECONFIG=str(path)),
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    session = {'process': p, 'temp': temp}
    try:
        port_result = []
        reader = threading.Thread(target=lambda: port_result.append(p.stdout.readline()), daemon=True)
        reader.start()
        reader.join(30)
        if not port_result or not port_result[0].strip().isdigit():
            raise ValueError('集群连接启动失败或超时，请检查网络、kubeconfig 和认证插件。')
        port = int(port_result[0].strip())
        url = 'http://127.0.0.1:' + str(port) + '/'
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=10) as response:
            if response.status != 200:
                raise ValueError('Dashboard 未就绪。')
        session['url'] = url
        SESSIONS[ident] = session
        return url
    except Exception:
        stop_session(session)
        raise


@app.before_request
def guard():
    if request.host_url.rstrip('/') != ORIGIN:
        return jsonify(error='无效的访问地址'), 403
    if request.path.startswith('/api/') and request.headers.get('X-Cluster-Token') != TOKEN:
        return jsonify(error='请刷新页面后重试'), 403
    if request.method != 'GET' and request.headers.get('Origin') != ORIGIN:
        return jsonify(error='禁止跨站请求'), 403


@app.after_request
def headers(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.get('/')
def index():
    return Response((ASSETS / 'clusters.html').read_text(encoding='utf-8').replace('__TOKEN__', TOKEN), mimetype='text/html')


@app.get('/api/clusters')
def list_clusters():
    with LOCK:
        return jsonify(items=entries(), selected=STATE['selected'])


@app.post('/api/import')
def import_configs():
    results = []
    with LOCK:
        for upload in request.files.getlist('files'):
            name = upload.filename.replace('\\', '/').split('/')[-1]
            try:
                with tempfile.TemporaryDirectory(dir=DATA) as directory:
                    path = Path(directory) / 'config'
                    upload.save(path)
                    add_config(name, path, uploaded=True)
                results.append({'name': name, 'ok': True})
            except Exception as e:
                results.append({'name': name, 'ok': False, 'error': str(e)})
        save()
        return jsonify(results=results, items=entries(), selected=STATE['selected'])


@app.post('/api/connect')
def select_cluster():
    try:
        ident = request.get_json()['id']
        with LOCK:
            url = connect(ident)
            if request.get_json().get('activate', True):
                STATE['selected'] = ident
                save()
        return jsonify(url=url, id=ident)
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.post('/api/shutdown')
def shutdown():
    def finish():
        time.sleep(.3)
        try:
            cleanup()
        finally:
            os._exit(0)
    threading.Thread(target=finish, daemon=True).start()
    return jsonify(ok=True)


def main():
    global STATE, ORIGIN
    # A fixed local port lets a second double-click reuse the running page.
    port = int(os.environ.get('RANCHER_LITE_PORT', '17864'))
    ORIGIN = 'http://127.0.0.1:' + str(port)
    try:
        server = create_server(app, host='127.0.0.1', port=port, threads=8)
    except OSError:
        webbrowser.open(ORIGIN + '/')
        return
    if DB.exists():
        STATE = json.loads(crypt(DB.read_bytes(), decrypt=True))
    else:
        defaults = [ROOT / 'kubeconfig', Path.home() / '.kube' / 'config']
        for path in defaults:
            if path.exists():
                try:
                    add_config(path.name if path.name != 'kubeconfig' else '本机默认配置', path)
                except Exception:
                    continue
        choices = entries()
        if choices:
            STATE['selected'] = choices[0]['id']
        save()
    if '--no-browser' not in sys.argv:
        webbrowser.open(ORIGIN + '/')
    server.run()


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        ctypes.windll.user32.MessageBoxW(None, str(e), 'Rancher Lite 启动失败', 16)
