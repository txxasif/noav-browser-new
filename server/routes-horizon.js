/** Horizon APIs (/api/horizon/*) — turn EXISTING Meta-list accounts into Meta Horizon profiles.
 *
 * Runs horizon_lab.py as its own process (no engine slot). Each account is logged in from its saved session
 * (no password typed) and flagged horizon_connected in the store on success.
 */
module.exports = function handleHorizon(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/horizon/') !== 0) return false;
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const st = (global.__horizonLab = global.__horizonLab || { proc: null, startedAt: 0 });
  const running = () => !!(st.proc && st.proc.exitCode === null);
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'horizon', route: 'horizon' }, o));

  // Meta-list accounts that can be turned (saved session on disk, no Horizon yet).
  const eligible = () => {
    let rows = [];
    try { rows = ctx.getAccounts() || []; } catch (e) {}
    return rows.filter(a => String(a.status || '') === 'MetaCreated' && a.email && !a.horizon_connected
      && a.session_file && fs.existsSync(a.session_file));
  };

  if (pathname === '/api/horizon/status' && req.method === 'GET') {
    let rows = [];
    try { rows = ctx.getAccounts() || []; } catch (e) {}
    ctx.sendJson(req, res, {
      running: running(), eligible: eligible().length,
      connected: rows.filter(a => a.horizon_connected).length,
    });
    return true;
  }

  // Every Meta-list account with its Horizon state (the panel's table).
  if (pathname === '/api/horizon/accounts' && req.method === 'GET') {
    let rows = [];
    try { rows = ctx.getAccounts() || []; } catch (e) {}
    ctx.sendJson(req, res, {
      accounts: rows.filter(a => String(a.status || '') === 'MetaCreated' && a.email && a.session_file && fs.existsSync(a.session_file))
        .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
        .map(a => ({
          id: a.id, name: a.name || '', email: a.email, created_at: a.created_at || '',
          has_session: !!(a.session_file && fs.existsSync(a.session_file)),
          horizon_connected: !!a.horizon_connected, horizon_username: a.horizon_username || '',
          horizon_status: a.horizon_connected ? '' : (a.horizon_status || ''),
        })),
    });
    return true;
  }

  if (pathname === '/api/horizon/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      const ids = (Array.isArray(opts.ids) ? opts.ids : []).map(String).filter(Boolean);
      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'horizon_lab.py'))];
      if (ids.length) args.push('--ids', ids.join(','));
      args.push('--workers', String(Math.max(1, Math.min(10, parseInt(opts.workers, 10) || 5))));
      if (opts.headless) args.push('--headless');
      const defaultBrowsersPath = fs.existsSync(path.join(ROOT_DIR, '_internal', 'ms-playwright'))
        ? path.join(ROOT_DIR, '_internal', 'ms-playwright') : path.join(ROOT_DIR, 'engine', 'ms-playwright');
      try {
        st.proc = spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true,
          env: Object.assign({}, process.env, {
            PYTHONUNBUFFERED: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
            PLAYWRIGHT_BROWSERS_PATH: process.env.PLAYWRIGHT_BROWSERS_PATH || defaultBrowsersPath,
          }),
        });
      } catch (e) { return ctx.sendJson(req, res, { error: 'spawn failed: ' + e.message }); }
      st.startedAt = Date.now();
      emit({ type: 'status', running: true });
      let buf = '';
      const line = (l) => {
        if (!l) return;
        if (l.indexOf('__EVENT__') === 0) { try { emit(JSON.parse(l.slice(9))); } catch (e) {} return; }
        emit({ type: 'log', message: l });
      };
      st.proc.stdout.on('data', d => { buf += d.toString('utf8'); const p = buf.split('\n'); buf = p.pop(); p.forEach(line); });
      st.proc.stderr.on('data', d => { const t = d.toString('utf8').trim(); if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-400) }); });
      st.proc.on('error', e => emit({ type: 'log', message: '[horizon] ' + e.message }));
      st.proc.on('close', code => {
        if (buf) line(buf);
        emit({ type: 'status', running: false, exit_code: code });
        st.proc = null;
      });
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  if (pathname === '/api/horizon/stop' && req.method === 'POST') {
    body().then(() => {
      try {
        if (running()) {
          ctx.killProcessGroup(st.proc, 'SIGTERM');
          setTimeout(() => { try { if (st.proc && st.proc.exitCode === null) ctx.killProcessGroup(st.proc, 'SIGKILL'); } catch (e) {} }, 15000);
        }
      } catch (e) {}
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  return false;
};
