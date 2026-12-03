#!/usr/bin/env python3
"""Local server for the Takeout to OneDrive app.

Serves app/ to your browser and lets the page run the engine on this computer.
It listens on 127.0.0.1 only (never on the network) and answers only the page it
opened, which carries a one-time key. Python standard library only.

  python3 server.py [--port N] [--no-browser]
"""
import json, os, secrets, signal, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app')
TOKEN = secrets.token_urlsafe(24)
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.jpg': 'image/jpeg', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon'}
procs, plock = {}, threading.Lock()

def expand(p): return os.path.expanduser(p) if isinstance(p, str) else p

class Proc:
    def __init__(self, cmd, args, cwd=None):
        env = dict(os.environ, PYTHONUNBUFFERED='1')
        self.p = subprocess.Popen([expand(cmd)] + [expand(a) for a in args], cwd=expand(cwd) or None, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, encoding='utf-8', errors='replace', bufsize=1)
        self.out, self.err, self.cv, self.closed = [], [], threading.Condition(), 0
        for stream, buf in ((self.p.stdout, self.out), (self.p.stderr, self.err)):
            threading.Thread(target=self._read, args=(stream, buf), daemon=True).start()
    def _read(self, stream, buf):
        for line in stream:
            with self.cv: buf.append(line); self.cv.notify_all()
        with self.cv: self.closed += 1; self.cv.notify_all()
    def poll(self, wait=1.0):
        with self.cv:
            if not self.out and not self.err and self.closed < 2: self.cv.wait(wait)
            o, e = ''.join(self.out), ''.join(self.err); self.out.clear(); self.err.clear()
            ended = self.closed == 2
        code = self.p.wait() if ended else self.p.poll()
        # the exit is reported once all output has been handed over
        return {'out': o, 'err': e, 'exit': ended and not o and not e, 'code': code}

def api(op, a):
    if op == 'info':
        return {'home': os.path.expanduser('~'), 'platform': sys.platform}
    if op == 'fs':
        f, p = a['op'], expand(a['path'])
        if f == 'readFile':
            with open(p, encoding='utf-8') as fh: return fh.read()
        if f == 'writeFile':
            with open(p, 'w', encoding='utf-8') as fh: fh.write(a.get('data', '')); return None
        if f == 'exists': return os.path.exists(p)
        if f == 'mkdir': os.makedirs(p, exist_ok=True); return None
        raise ValueError('EINVAL: unknown fs op ' + f)
    if op == 'exec':
        try:
            r = subprocess.run(a['cmd'], shell=True, capture_output=True, text=True, encoding='utf-8', errors='replace',
                               timeout=(a.get('timeout') or 600000) / 1000, input=a.get('input'))
            return {'stdout': r.stdout, 'stderr': r.stderr, 'code': r.returncode, 'signal': None, 'truncated': False}
        except subprocess.TimeoutExpired as e:
            return {'stdout': e.stdout or '', 'stderr': (e.stderr or '') + '\ntimed out', 'code': None, 'signal': 'SIGTERM', 'truncated': False}
    if op == 'spawn':
        pr = Proc(a['cmd'], a.get('args', []), a.get('cwd'))
        pid = str(pr.p.pid)
        with plock: procs[pid] = pr
        return {'pid': pid}
    if op == 'poll':
        with plock: pr = procs.get(a['pid'])
        if not pr: raise ValueError('ESRCH: no such process')
        r = pr.poll()
        if r['exit']:
            with plock: procs.pop(a['pid'], None)
        return r
    if op == 'stdin':
        with plock: pr = procs.get(a['pid'])
        if not pr: raise ValueError('ESRCH: no such process')
        pr.p.stdin.write(a.get('data', '')); pr.p.stdin.flush(); return None
    if op == 'kill':
        with plock: pr = procs.get(a['pid'])
        if pr and pr.p.poll() is None:
            pr.p.send_signal(getattr(signal, a.get('signal') or 'SIGTERM', signal.SIGTERM))
        return None
    if op == 'open':
        subprocess.run(['open', expand(a['path'])] if sys.platform == 'darwin' else ['xdg-open', expand(a['path'])], check=False)
        return None
    raise ValueError('EINVAL: unknown call ' + op)

class Handler(BaseHTTPRequestHandler):
    server_version = 'TakeoutToOneDrive'
    def log_message(self, *a): pass
    def _send(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers(); self.wfile.write(data)
    def _host_ok(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
    def do_GET(self):
        if not self._host_ok(): return self._send(403, {'error': 'EPERM: wrong host'})
        path = urlparse(self.path).path
        name = 'index.html' if path in ('/', '') else path.lstrip('/')
        full = os.path.realpath(os.path.join(APP, name))
        if not full.startswith(os.path.realpath(APP) + os.sep) or not os.path.isfile(full):
            return self._send(404, b'Not found', 'text/plain')
        with open(full, 'rb') as fh:
            self._send(200, fh.read(), TYPES.get(os.path.splitext(full)[1].lower(), 'application/octet-stream'))
    def do_POST(self):
        if not self._host_ok() or self.headers.get('X-Token') != TOKEN or not self.path.startswith('/api/'):
            return self._send(403, {'error': 'EPERM: not allowed'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
            args = json.loads(self.rfile.read(n) or b'{}')
            self._send(200, {'ok': True, 'result': api(self.path[5:], args)})
        except Exception as e:
            msg = str(e)
            if isinstance(e, FileNotFoundError): msg = 'ENOENT: ' + msg
            self._send(200, {'ok': False, 'error': msg})

def main():
    port = 0; browser = True
    argv = sys.argv[1:]
    if '--port' in argv: port = int(argv[argv.index('--port') + 1])
    if '--no-browser' in argv: browser = False
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    url = f'http://127.0.0.1:{srv.server_port}/?t={TOKEN}'
    print(f'Takeout to OneDrive is running at {url}', flush=True)
    print('Keep this window open while you use the app. Press Ctrl+C here to stop it.', flush=True)
    if browser: threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        with plock:
            for pr in procs.values():
                if pr.p.poll() is None: pr.p.send_signal(signal.SIGINT)
        print('\nStopped.', flush=True)

if __name__ == '__main__':
    main()
