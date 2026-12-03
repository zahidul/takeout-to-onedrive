/* Takeout to OneDrive: connects the page to server.py on this computer.
   Gives the page the same small set of calls it uses inside the Claude desktop app
   (files, running the engine, opening folders), sent to the local server with its one-time key. */
(() => {
  const q = new URLSearchParams(location.search);
  let token = q.get('t');
  try {
    if (token) { sessionStorage.setItem('tto-token', token); history.replaceState(null, '', location.pathname + location.hash); }
    else token = sessionStorage.getItem('tto-token');
  } catch (e) {}
  if (!token) return;
  const call = async (op, args = {}) => {
    const r = await fetch('/api/' + op, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Token': token }, body: JSON.stringify(args) });
    if (r.status === 403) throw new Error('EPERM: the app was opened without its key. Close this tab and run start.command again.');
    const j = await r.json();
    if (!j.ok) throw new Error(j.error);
    return j.result;
  };
  let info = null;
  const getInfo = async () => info || (info = await call('info'));
  const spawn = (cmd, args = [], opts = {}) => {
    const L = { out: [], err: [], exit: [], error: [] };
    const pid = call('spawn', { cmd, args, cwd: opts.cwd });
    const tick = async () => {
      let r;
      try { r = await call('poll', { pid: (await pid).pid }); }
      catch (e) { L.error.forEach(f => f(e)); L.exit.forEach(f => f(null, null)); return; }
      if (r.out) L.out.forEach(f => f(r.out));
      if (r.err) L.err.forEach(f => f(r.err));
      if (r.exit) L.exit.forEach(f => f(r.code === null || r.code < 0 ? null : r.code, r.code < 0 ? 'SIGINT' : null));
      else tick();
    };
    pid.then(tick, e => { L.error.forEach(f => f(e)); L.exit.forEach(f => f(null, null)); });
    return {
      pid: pid.then(p => +p.pid, () => null),
      stdout: { on: (e, f) => L.out.push(f) }, stderr: { on: (e, f) => L.err.push(f) },
      on: (e, f) => (L[e] || []).push(f),
      stdin: { write: async d => call('stdin', { pid: (await pid).pid, data: d }), end: async () => {} },
      kill: async s => call('kill', { pid: (await pid).pid, signal: s || 'SIGTERM' })
    };
  };
  const desktop = Object.freeze({
    local: true,
    install: { state: async () => 'installed', request: async () => 'installed' },
    permissions: { state: async () => 'granted', request: async () => ({ 'full-access': 'granted' }), manage: async () => {} },
    window: { setOptions: async () => ({ applied: 'now', reloading: false, options: {} }) },
    app: { dock: { setIcon: async () => ({ written: false }) } },
    os: { platform: async () => (await getInfo()).platform, homedir: async () => (await getInfo()).home },
    fs: {
      readFile: p => call('fs', { op: 'readFile', path: p }),
      writeFile: (p, d) => call('fs', { op: 'writeFile', path: p, data: d }),
      exists: p => call('fs', { op: 'exists', path: p }),
      mkdir: p => call('fs', { op: 'mkdir', path: p })
    },
    childProcess: { exec: (cmd, o = {}) => call('exec', { cmd, timeout: o.timeout, input: o.input }), spawn },
    shell: { openPath: p => call('open', { path: p }) }
  });
  window.claude = { use: async n => (n === 'desktop' ? desktop : null) };
})();
