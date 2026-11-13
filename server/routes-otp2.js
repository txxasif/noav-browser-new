/** OTP Lab v2 APIs (/api/otp2/*) — TG bot numbers -> Facebook recovery -> OTP.
 *
 * Numbers come ONLY from the AZ TG bot (no Zenex). Runs otp_v2.py as its own process.
 * Everything the panel needs is read back from data/otp_v2.json.
 */
module.exports = function handleOtp2(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/otp2/') !== 0) return false;
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const resFile = path.join(ROOT_DIR, 'data', 'otp_v2.json');
  const stopFile = path.join(ROOT_DIR, 'data', 'otp_v2.stop');
  const st = (global.__otpLab2 = global.__otpLab2 || { proc: null, startedAt: 0, config: null });

  const readRes = () => {
    try { const d = JSON.parse(fs.readFileSync(resFile, 'utf8')); return d || {}; }
    catch (e) { return { status: 'idle', rows: [], log: [] }; }
  };
  const running = () => !!(st.proc && st.proc.exitCode === null && st.proc.signalCode === null);
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'otp2', route: 'otp2' }, o));

  if (pathname === '/api/otp2/status' && req.method === 'GET') {
    const d = readRes();
    // a run left "running" by a server restart / crash must not look live
    if (!running() && d.status === 'running') {
      d.status = 'stopped';
      try { fs.writeFileSync(resFile, JSON.stringify(d, null, 1)); } catch (e) {}
    }
    return ctx.sendJson(req, res, {
      running: running(),
      status: d.status || 'idle',
      started_at: d.started_at || 0,
      rows: (d.rows || []).slice(-300),
      log: (d.log || []).slice(-120),
      ok: (d.rows || []).filter(r => r.status === 'ok').length,
      tried: (d.rows || []).length,
    }), true;
  }

  if (pathname === '/api/otp2/accounts' && req.method === 'GET') {
    let accs = [];
    try {
      const dir = path.join(ROOT_DIR, 'data', 'tg_sessions');
      accs = fs.readdirSync(dir).filter(f => /^tg_.*\.session$/.test(f)).map(f => f.replace(/\.session$/, ''));
    } catch (e) {}
    let meta = {};
    try { meta = JSON.parse(fs.readFileSync(path.join(ROOT_DIR, 'data', 'tg_accounts.json'), 'utf8')); } catch (e) {}
    const byId = {};
    (Array.isArray(meta) ? meta : []).forEach(r => { if (r && r.id) byId[r.id] = r; });
    return ctx.sendJson(req, res, {
      accounts: accs.map(id => ({
        id,
        name: (byId[id] && (byId[id].name || byId[id].label)) || id,
        phone: (byId[id] && byId[id].phone) || '',
      })),
    }), true;
  }

  if (pathname === '/api/otp2/bots' && req.method === 'GET') {
    return ctx.sendJson(req, res, {
      bots: [
        { id: 'az', user: 'aznumber87_bot', menu: 'Get Number',
          services: ['FB NEW CREATE', 'FACEBOOK', 'INSTAGRAM', 'TIKTOK'],
          countries: { INSTAGRAM: ['Italy IG'], 'FB NEW CREATE': ['Italy New Create', 'Italy New D', 'Italy New FB S2', 'Italy New FB S3', 'Ethiopia New Create', 'Germany FB New Create', 'Cambodia New FB'], FACEBOOK: ['Italy Top', 'Italy S1', 'Italy FB', 'Italy HE', 'Ethiopia FB', 'Cambodia FB'], TIKTOK: ['Italy Tiktok'] },
          premium: 'OTP group -1003867639551 (masked 393XXX<last4>)' },
        { id: 'otpreciver', user: 'OtpReciversbot', menu: 'GET NUMBER',
          services: ['Instagram', 'Fb Forget', 'New Create', 'Whatsapp'],
          countries: { Instagram: ['Italy V1', 'Italy V2'], 'Fb Forget': ['Italy V1', 'Italy V2'], 'New Create': ['Italy V1', 'Italy V2'], Whatsapp: ['Italy V1', 'Italy V2'] },
          premium: 'Requires Main Channel + Method Channel + Otp Group join, then Verify' },
      ],
    }), true;
  }

  if (pathname === '/api/otp2/capacity' && req.method === 'GET') {
    let sessions = [];
    try {
      sessions = fs.readdirSync(path.join(ROOT_DIR, 'data', 'tg_sessions'))
        .filter(f => /^tg_.*\.session$/.test(f)).map(f => f.replace(/\.session$/, ''));
    } catch (e) {}
    const PANEL = { az: 3, otpreciver: 2 };
    const bots = Object.keys(PANEL).map(id => ({
      id,
      panel: PANEL[id],
      sessions: sessions.length,
      capacity: sessions.length * PANEL[id],
      perSession: Object.fromEntries(sessions.map(s => [s, PANEL[id]])),
    }));
    return ctx.sendJson(req, res, { sessions, bots }), true;
  }

  if (pathname === '/api/otp2/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      try { if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile); } catch (e) {}
      const num = (v, d, lo, hi) => Math.max(lo, Math.min(hi, parseInt(v, 10) || d));
      const accounts = (Array.isArray(opts.accounts) ? opts.accounts : []).map(String).filter(Boolean);
      const mode = opts.mode === 'bulk' ? 'bulk' : 'get';
      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'otp_v2.py')),
        '--accounts', accounts.length ? accounts.join(',') : 'all',
        '--service', String(opts.service || 'FB NEW CREATE'),
        '--country', String(opts.country || 'Italy New Create'),
        '--bot', String(opts.bot || 'az'),
        '--mode', mode,
        '--count', String(num(opts.count, mode === 'bulk' ? 5 : 3, mode === 'bulk' ? 5 : 1, 20)),   // the bot's bulk minimum is 5
        '--workers', String(num(opts.workers, 2, 1, 60)),
        '--human', opts.human === 'quit' ? 'quit' : 'solve',
        '--vpn-country', String(opts.vpnCountry || 'IT').toUpperCase().slice(0, 2),
        '--first-wait', String(num(opts.firstWait, 5, 1, 30)),
        '--resend-every', String(num(opts.resendEvery, 4, 1, 60)),   // panel field is SECONDS
        '--max-wait', String(num(opts.maxWait, 75, 10, 180)),
        '--max-resends', String(num(opts.maxResends, 3, 0, 10)),
        '--pacing', String(num(opts.pacing, 8, 0, 60)),
        '--record', opts.record === 'ok' ? 'ok' : 'all'];
      if (opts.profileMode) args.push('--profile-mode', String(opts.profileMode));
      args.push('--profile-class', String(opts.profileClass || 'mobile'));
      if (opts.device) args.push('--device', String(opts.device));
      if (opts.total) args.push('--limit', String(num(opts.total, 0, 0, 2000)));      // total numbers to process (default: at least one per creator)
      if (opts.numbers) args.push('--numbers', String(opts.numbers).slice(0, 4000));
      if (opts.consume) args.push('--consume');
      if (opts.maxOtp) args.push('--max-otp', String(num(opts.maxOtp, 0, 0, 500)));
      if (opts.maxFails) args.push('--max-fails', String(num(opts.maxFails, 0, 0, 500)));
      if (opts.headless) args.push('--headless');
      const vpn = String(opts.vpn || (opts.nordRotate ? 'nord' : 'off')).toLowerCase();
      if (vpn === 'nord') args.push('--nord-rotate');
      else if (vpn === 'proton') args.push('--proton-rotate');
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
      st.config = { accounts, mode, count: opts.count || 0, workers: opts.workers || 2, human: opts.human };
      emit({ type: 'status', running: true });
      let buf = '';
      const line = (l) => {
        if (!l) return;
        try { const o = JSON.parse(l); if (o && o.msg) { emit({ type: 'log', message: o.msg }); return; } } catch (e) {}
        emit({ type: 'log', message: l });
      };
      const procLog = path.join(ROOT_DIR, 'data', 'otp_v2.proc.log');
      try { fs.writeFileSync(procLog, '--- start ' + new Date().toISOString() + ' ' + args.slice(1).join(' ') + '\n'); } catch (e) {}
      const plog = (t) => { try { fs.appendFileSync(procLog, t); } catch (e) {} };
      st.proc.on('error', (e) => { plog('[spawn error] ' + e.message + '\n'); emit({ type: 'log', message: '[spawn error] ' + e.message }); });
      st.proc.stdout.on('data', d => { plog(d.toString('utf8')); buf += d.toString('utf8'); const p = buf.split('\n'); buf = p.pop(); p.forEach(line); });
      st.proc.stderr.on('data', d => { const t = d.toString('utf8').trim(); plog('[stderr] ' + d.toString('utf8')); if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-400) }); });
      st.proc.on('exit', (code, signal) => {
        plog('--- exit code=' + code + ' signal=' + signal + '\n');
        // a run that died without writing "done" must not stay RUNNING forever
        try { const d = readRes(); if (d.status === 'running') { d.status = 'crashed'; d.exit = { code, signal }; fs.writeFileSync(resFile, JSON.stringify(d, null, 1)); } } catch (e) {}
        emit({ type: 'status', running: false, code, signal });
      });
      return ctx.sendJson(req, res, { status: 'SUCCESS', mode, accounts });
    });
    return true;
  }

  if (pathname === '/api/otp2/stop' && req.method === 'POST') {
    body().then(() => {
      try { fs.writeFileSync(stopFile, '1'); } catch (e) {}
      try {
        const proc = st.proc;            // pin it: a Start pressed during the 12 s grace must survive
        if (running()) {
          ctx.killProcessGroup(proc, 'SIGTERM');
          setTimeout(() => {
            try {
              if (proc && proc.exitCode === null && st.proc === proc) ctx.killProcessGroup(proc, 'SIGKILL');
            } catch (e) {}
          }, 12000);
        }
      } catch (e) {}
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  if (pathname === '/api/otp2/results' && req.method === 'GET') {
    const d = readRes();
    return ctx.sendJson(req, res, { rows: d.rows || [], log: (d.log || []).slice(-200), status: d.status || 'idle' }), true;
  }

  if (pathname === '/api/otp2/clear' && req.method === 'POST') {
    body().then(opts => {
      const what = String(opts.what || 'log');
      const d = readRes();
      if (what === 'log' || what === 'both') d.log = [];
      if (what === 'rows' || what === 'both') d.rows = [];
      try { fs.writeFileSync(resFile, JSON.stringify(d, null, 1)); } catch (e) {}
      ctx.sendJson(req, res, { status: 'SUCCESS', cleared: what });
    });
    return true;
  }

  if (pathname === '/api/otp2/csv' && req.method === 'GET') {
    const d = readRes();
    const rows = d.rows || [];
    // header-free, number,otp,account,creator,status,ts  (bot uploaders want pure data)
    const csv = rows.map(r => [r.phone || '', r.otp || '', r.account || '', (r.creator || '').replace(/,/g, ' '),
      r.status || '', new Date((r.ts || 0) * 1000).toISOString()].join(',')).join('\n');
    res.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="otp_v2.csv"' });
    res.end(csv);
    return true;
  }

  return false;
};
