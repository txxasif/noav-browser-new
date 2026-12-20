/** Meta Creator v2 (/api/metav2/*) — Meta AI login (phone + password + 2FA TOTP).
 *
 * Spawns `python -m v2.login` as its own process, streams logs via SSE (`route: 'metav2'`),
 * and records run history in `data/metav2_runs.json`.
 */
module.exports = function handleMetaV2(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/metav2/') !== 0) return false;
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const runsFile = path.join(ROOT_DIR, 'data', 'metav2_runs.json');

  const st = (global.__metav2 = global.__metav2 || { proc: null, startedAt: 0 });

  const readRuns = () => {
    try { return JSON.parse(fs.readFileSync(runsFile, 'utf8')) || []; } catch (e) { return []; }
  };
  const writeRuns = (rows) => {
    try {
      fs.mkdirSync(path.dirname(runsFile), { recursive: true });
      fs.writeFileSync(runsFile, JSON.stringify(rows.slice(-200), null, 2));
    } catch (e) {}
  };
  const running = () => !!(st.proc && st.proc.exitCode === null && st.proc.signalCode === null);
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'metav2', route: 'metav2' }, o));

  if (pathname === '/api/metav2/status' && req.method === 'GET') {
    const runs = readRuns().map((r) => {
      const tag = String((r && r.phone) || '').replace(/[^0-9A-Za-z._-]+/g, '');
      const hasCookies = !!(tag && fs.existsSync(path.join(ROOT_DIR, 'cookies', `metav2_${tag}.header`)));
      return Object.assign({}, r, { has_cookies: hasCookies });
    });
    return ctx.sendJson(req, res, {
      running: running(),
      started_at: st.startedAt || 0,
      runs: runs.slice(-60),
      ok: runs.filter(r => r && r.ok).length,
      total: runs.length,
    }), true;
  }

  if (pathname === '/api/metav2/cookie' && req.method === 'GET') {
    const tag = String(urlObj.searchParams.get('phone') || '').replace(/[^0-9A-Za-z._-]+/g, '');
    if (!tag) return ctx.sendJson(req, res, { error: 'bad phone' }), true;
    const headerPath = path.join(ROOT_DIR, 'cookies', `metav2_${tag}.header`);
    try {
      const header = fs.readFileSync(headerPath, 'utf8').trim();
      return ctx.sendJson(req, res, { status: 'SUCCESS', phone: tag, header }), true;
    } catch (e) {
      return ctx.sendJson(req, res, { error: 'no cookie file for ' + tag }), true;
    }
  }

  if (pathname === '/api/metav2/start' && req.method === 'POST') {
    body().then((opts) => {
      if (running()) return ctx.sendJson(req, res, { error: 'Meta Creator v2 is already running' });
      const phone = String(opts.phone || '').trim();
      const password = String(opts.password || '').trim();
      const totp = String(opts.totp || '').trim();
      if (!phone) return ctx.sendJson(req, res, { error: 'Phone number is required' });

      const holdSeconds = Math.max(0, Math.min(300, parseInt(opts.holdSeconds, 10) || 30));
      const args = ['-m', 'v2.login', '--phone', phone];
      if (password) args.push('--password', password);
      if (totp) args.push('--totp', totp);
      if (opts.headless) args.push('--headless');
      if (holdSeconds > 0 && !opts.headless) args.push('--hold-seconds', String(holdSeconds));

      const env = Object.assign({}, process.env, { PYTHONUNBUFFERED: '1', PYTHONUTF8: '1' });
      if (!env.DISPLAY && process.platform === 'linux') env.DISPLAY = ':0';

      try {
        st.proc = spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true, env,
        });
      } catch (e) {
        return ctx.sendJson(req, res, { error: 'spawn failed: ' + e.message });
      }

      st.startedAt = Date.now();
      emit({ type: 'status', running: true });
      let lastEvidence = '';
      const handleLine = (line) => {
        const l = line.trim();
        if (!l) return;
        const m = l.match(/^evidence:\s*(.+)$/);
        if (m) lastEvidence = m[1].trim();
        emit({ type: 'log', message: l.slice(0, 400) });
      };
      st.proc.stdout.on('data', d => String(d).split('\n').forEach(handleLine));
      st.proc.stderr.on('data', d => {
        const t = String(d).trim();
        if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-300) });
      });
      st.proc.on('exit', (code, signal) => {
        const ok = code === 0;
        const runs = readRuns();
        runs.push({
          ts: Math.floor(Date.now() / 1000),
          phone,
          password,
          totp,
          ok,
          code,
          evidence: lastEvidence,
        });
        writeRuns(runs);
        emit({ type: 'status', running: false, code, signal, ok });
      });
      return ctx.sendJson(req, res, { status: 'SUCCESS', phone });
    });
    return true;
  }

  if (pathname === '/api/metav2/stop' && req.method === 'POST') {
    if (!running()) return ctx.sendJson(req, res, { status: 'IDLE' }), true;
    try {
      if (process.platform !== 'win32' && st.proc.pid) {
        try { process.kill(-st.proc.pid, 'SIGTERM'); } catch (e) { st.proc.kill('SIGTERM'); }
      } else {
        st.proc.kill('SIGTERM');
      }
    } catch (e) {}
    emit({ type: 'status', running: false });
    return ctx.sendJson(req, res, { status: 'STOPPED' }), true;
  }

  if (pathname === '/api/metav2/clear' && req.method === 'POST') {
    writeRuns([]);
    emit({ type: 'status', running: running() });
    return ctx.sendJson(req, res, { status: 'CLEARED' }), true;
  }

  return false;
};

