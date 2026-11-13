/** OTP Lab APIs (/api/otp/*) — Meta list -> Account Center -> Zenex number -> SMS code.
 *
 * Runs otp_lab.py as its own process (no engine slot). Accounts are only read from the Meta list.
 * The Zenex key is the one saved from the IG v2 page (data/igv2_zenex.json); it never reaches the browser.
 */
const https = require('https');

module.exports = function handleOtp(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/otp/') !== 0) return false;
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const keyFile = path.join(ROOT_DIR, 'data', 'igv2_zenex.json');
  const resFile = path.join(ROOT_DIR, 'data', 'otp_lab.json');
  const st = (global.__otpLab = global.__otpLab || { proc: null, startedAt: 0, config: null });

  const readKey = () => { try { return String(JSON.parse(fs.readFileSync(keyFile, 'utf8')).key || ''); } catch (e) { return ''; } };
  const readRes = () => {
    try { const d = JSON.parse(fs.readFileSync(resFile, 'utf8')); return { accounts: d.accounts || {}, ranges: d.ranges || {} }; }
    catch (e) { return { accounts: {}, ranges: {} }; }
  };
  const running = () => !!(st.proc && st.proc.exitCode === null);
  // Windows build writes nord_rotate/proton_rotate:false to build_mode.json -> switches hidden.
  const rotateAllowed = (key) => {
    try {
      const f = path.join(ROOT_DIR, 'build_mode.json');
      if (fs.existsSync(f)) return JSON.parse(fs.readFileSync(f, 'utf8'))[key] !== false;
    } catch (e) {}
    return true;
  };
  // Real Edge is only offered when Microsoft Edge is installed (PATH on Linux, Program Files on Windows).
  const edgeInstalled = () => {
    const dirs = String(process.env.PATH || '').split(path.delimiter).filter(Boolean);
    for (const n of ['microsoft-edge', 'microsoft-edge-stable', 'msedge', 'msedge.exe']) {
      for (const d of dirs) { try { if (fs.existsSync(path.join(d, n))) return true; } catch (e) {} }
    }
    for (const p of ['C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe', '/opt/microsoft/msedge/msedge']) {
      try { if (fs.existsSync(p)) return true; } catch (e) {}
    }
    return false;
  };
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'otp', route: 'otp' }, o));

  const metaList = () => {
    let rows = [];
    try { rows = ctx.getAccounts() || []; } catch (e) {}
    const r = readRes().accounts;
    return rows.filter(a => String(a.status || '') === 'MetaCreated' && a.email && (a.meta_password || a.password))
      .map(a => ({ id: a.id, email: a.email, created_at: a.created_at || '', result: r[a.id] || null,
                   connected: !!a.phone_connected, number: a.phone_number || '' }));
  };

  const zenexRanges = () => new Promise((resolve) => {
    const key = readKey();
    if (!key) return resolve({ error: 'no key' });
    const rq = https.get('https://api.zenexnetwork.com/v1/active-ranges', { headers: { mapikey: key }, timeout: 20000 }, (r) => {
      let b = '';
      r.on('data', c => { b += c; });
      r.on('end', () => {
        try { resolve({ rows: (JSON.parse(b).data || {}).active_ranges || [] }); }
        catch (e) { resolve({ error: 'bad response' }); }
      });
    });
    rq.on('error', e => resolve({ error: e.message }));
    rq.on('timeout', () => { rq.destroy(); resolve({ error: 'timeout' }); });
  });

  if (pathname === '/api/otp/status' && req.method === 'GET') {
    const list = metaList();
    const rs = readRes();
    const tested = list.filter(a => a.result && (['otp', 'no_otp', 'connected'].includes(a.result.status))).length;
    const connected = Object.values(rs.accounts).filter(a => a.status === 'connected').length;
    const otps = Object.values(rs.accounts).filter(a => a.status === 'otp' || a.status === 'connected').length;
    return (ctx.sendJson(req, res, {
      running: running(), startedAt: st.startedAt, config: st.config,
      key: !!readKey(), meta_list: list.length, tested, otps, connected, edge: edgeInstalled(),
    }), true);
  }

  if (pathname === '/api/otp/accounts' && req.method === 'GET') {
    return (ctx.sendJson(req, res, { accounts: metaList() }), true);
  }

  if (pathname === '/api/otp/results' && req.method === 'GET') {
    return (ctx.sendJson(req, res, readRes()), true);
  }

  // GET/POST /api/otp/key {key} -> { set, hint } (save; empty clears). The key never leaves the server.
  if (pathname === '/api/otp/key') {
    const view = () => { const k = readKey(); return { set: !!k, hint: k ? '…' + k.slice(-4) : '' }; };
    if (req.method === 'GET') return (ctx.sendJson(req, res, view()), true);
    if (req.method === 'POST') {
      let b = '';
      req.on('data', c => { b += c; });
      req.on('end', () => {
        let key = '';
        try { key = String(JSON.parse(b || '{}').key || '').trim(); } catch (e) {}
        try {
          fs.mkdirSync(path.dirname(keyFile), { recursive: true });
          if (key) fs.writeFileSync(keyFile, JSON.stringify({ key }), { mode: 0o600 });
          else if (fs.existsSync(keyFile)) fs.unlinkSync(keyFile);
        } catch (e) { return ctx.sendJson(req, res, { error: e.message }); }
        ctx.sendJson(req, res, view());
      });
      return true;
    }
  }

  if (pathname === '/api/otp/ranges' && req.method === 'GET') {
    zenexRanges().then(out => {
      if (out.error) return ctx.sendJson(req, res, { error: out.error, rows: [] });
      const stats = readRes().ranges;
      const rows = out.rows.map(x => {
        const s = stats[x.range] || { tries: 0, otps: 0, secs: 0 };
        return { range: x.range, service: x.service, tag: x.tag || '', hits: Number(x.hits) || 0,
                 tries: s.tries, otps: s.otps, avg_secs: s.otps ? Math.round(s.secs / s.otps) : 0 };
      }).sort((a, b) => b.hits - a.hits);
      ctx.sendJson(req, res, { rows });
    });
    return true;
  }

  if (pathname === '/api/otp/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      const dry = !!opts.dry;
      const source = String(opts.source || 'zenex').toLowerCase() === 'tg' ? 'tg' : 'zenex';
      const key = readKey();
      const ranges = (Array.isArray(opts.ranges) ? opts.ranges : []).map(String).filter(Boolean);
      if (source === 'zenex') {
        if (!dry && !key) return ctx.sendJson(req, res, { error: 'Save your Zenex key first (OTP Lab page).' });
        if (!dry && !ranges.length) return ctx.sendJson(req, res, { error: 'Pick at least one range.' });
      }
      const num = (v, d, lo, hi) => Math.max(lo, Math.min(hi, parseInt(v, 10) || d));
      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'otp_lab.py')),
        '--workers', String(num(opts.workers, 1, 1, 10)),
        '--max-resend', String(num(opts.maxResend, 20, 0, 60)),
        '--timeout', String(num(opts.timeout, 240, 30, 900))];
      if (opts.resendFast !== false) args.push('--first-wait', '2', '--resend-every', '2.5');   // fast resend (default): first resend at ~2 s, then every ~2.5 s
      if (source === 'tg') {
        args.push('--source', 'tg',
          '--tg-session', String(opts.tgSession || 'all'),
          '--tg-mode', String(opts.tgMode === 'bulk' ? 'bulk' : 'get'),
          '--tg-count', String(Math.max(1, Math.min(20, parseInt(opts.tgCount, 10) || 1))),
          '--numbers-per-account', String(Math.max(1, Math.min(5, parseInt(opts.numbersPerAccount, 10) || 1))));
      }
      if (ranges.length) args.push('--ranges', ranges.join(','));
      const ids = (Array.isArray(opts.ids) ? opts.ids : []).map(String).filter(Boolean);
      if (ids.length) args.push('--ids', ids.join(','));
      else if (opts.count) args.push('--count', String(num(opts.count, 1, 1, 500)));
      const cc = String(opts.ccStrip || '').replace(/\D/g, '');
      if (cc) args.push('--strip-cc', cc);
      const br = ['solver', 'chrome', 'edge'].includes(String(opts.browser)) ? String(opts.browser) : 'solver';
      if (br === 'edge' && !edgeInstalled()) return ctx.sendJson(req, res, { error: 'Microsoft Edge is not installed on this computer. Install it, or choose Chromium.' });
      args.push('--browser', br);
      if (opts.desktop) args.push('--desktop');          // desktop UA + normal window (OTP Lab v3), like v2
      if (opts.retry) args.push('--retry');
      if (opts.follow) args.push('--follow');
      if (opts.headless) args.push('--headless');
      // VPN rotate on Meta login blocks: one provider at a time (shared system tunnel).
      const wantNord = opts.nord_rotate === true && rotateAllowed('nord_rotate');
      const wantProton = opts.proton_rotate === true && rotateAllowed('proton_rotate');
      if (wantNord && wantProton) {
        return ctx.sendJson(req, res, { error: 'Pick one VPN rotate provider: NordVPN and ProtonVPN share the system tunnel.' });
      }
      if (wantNord) args.push('--nord-rotate');
      else if (wantProton) args.push('--proton-rotate');
      const vpnCountries = Array.from(new Set(
        String(opts.vpn_country || '').toUpperCase().split(',')
          .map(c => c.trim()).filter(c => /^[A-Z]{2}$/.test(c)).slice(0, 8))).join(',');
      if ((wantNord || wantProton) && vpnCountries) args.push('--vpn-country', vpnCountries);
      if (dry) args.push('--dry');
      const defaultBrowsersPath = fs.existsSync(path.join(ROOT_DIR, '_internal', 'ms-playwright'))
        ? path.join(ROOT_DIR, '_internal', 'ms-playwright') : path.join(ROOT_DIR, 'engine', 'ms-playwright');
      try {
        st.proc = spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true,
          env: Object.assign({}, process.env, {
            ZENEX_KEY: key, PYTHONUNBUFFERED: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
            PLAYWRIGHT_BROWSERS_PATH: process.env.PLAYWRIGHT_BROWSERS_PATH || defaultBrowsersPath,
          }),
        });
      } catch (e) { return ctx.sendJson(req, res, { error: 'spawn failed: ' + e.message }); }
      st.startedAt = Date.now();
      st.config = { ranges, workers: num(opts.workers, 1, 1, 10), dry, ids: ids.length, count: opts.count || 0 };
      emit({ type: 'status', running: true });
      let buf = '';
      const line = (l) => {
        if (!l) return;
        if (l.indexOf('__EVENT__') === 0) { try { emit(JSON.parse(l.slice(9))); } catch (e) {} return; }
        emit({ type: 'log', message: l });
      };
      st.proc.stdout.on('data', d => { buf += d.toString('utf8'); const p = buf.split('\n'); buf = p.pop(); p.forEach(line); });
      st.proc.stderr.on('data', d => { const t = d.toString('utf8').trim(); if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-400) }); });
      st.proc.on('error', e => emit({ type: 'log', message: '[worker] ' + e.message }));
      st.proc.on('close', code => {
        if (buf) line(buf);
        emit({ type: 'loop_stopped', exit_code: code });
        emit({ type: 'status', running: false });
        st.proc = null;
      });
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  if (pathname === '/api/otp/stop' && req.method === 'POST') {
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
