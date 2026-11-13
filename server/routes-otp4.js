/** OTP Lab v4 APIs (/api/otp4/*) — TG bot numbers -> Facebook Lite *on the emulator* -> OTP.
 *
 * One device slot per worker; no browser, no VPN swap. Start wipes the previous run
 * (rows + number ledger) so the panel always reflects the current batch, then each number
 * is taken straight to the code screen, the OTP is recorded, and the flow is abandoned —
 * no password reset, no account recovery.
 */
module.exports = function handleOtp4(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/otp4/') !== 0) return false;
  const { path, fs, spawn, execSync } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const resFile = path.join(ROOT_DIR, 'data', 'otp_v4.json');
  const usedFile = path.join(ROOT_DIR, 'data', 'otp_v4_used.json');
  const savedFile = path.join(ROOT_DIR, 'data', 'otp_v4_accounts.json');
  const leaseFile = path.join(ROOT_DIR, 'data', 'otp_v4_leases.json');
  const codesFile = path.join(ROOT_DIR, 'data', 'otp_v4_codes.json');
  const stopFile = path.join(ROOT_DIR, 'data', 'otp_v4.stop');
  const st = (global.__otpLab4 = global.__otpLab4 || { proc: null, startedAt: 0, config: null });

  const readRes = () => {
    try { const d = JSON.parse(fs.readFileSync(resFile, 'utf8')); return d || {}; }
    catch (e) { return { status: 'idle', rows: [] }; }
  };
  const running = () => !!(st.proc && st.proc.exitCode === null && st.proc.signalCode === null);
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'otp4', route: 'otp4' }, o));

  if (pathname === '/api/otp4/status' && req.method === 'GET') {
    const d = readRes();
    if (!running() && d.status === 'running') {
      d.status = 'stopped';
      try { fs.writeFileSync(resFile, JSON.stringify(d, null, 1)); } catch (e) {}
    }
    const rows = d.rows || [];
    return ctx.sendJson(req, res, {
      running: running(),
      status: d.status || 'idle',
      started_at: d.started_at || 0,
      rows: rows.slice(-400),
      ok: rows.filter(r => r.status === 'ok').length,
      tried: rows.length,
      devices: d.devices || [],
      sessions: d.sessions || [],
      creators: (st.config && st.config.creators) || 0,
      otpOnly: !!(st.config && st.config.otpOnly),
      broker: !!(st.config && st.config.broker),
      leases: (() => { try { return JSON.parse(fs.readFileSync(leaseFile, 'utf8')) || {}; } catch (e) { return {}; } })(),
      config: st.config || null,
    }), true;
  }

  if (pathname === '/api/otp4/devices' && req.method === 'GET') {
    const sh = (cmd, t) => { try { return execSync(cmd, { timeout: t || 8000 }).toString('utf8'); } catch (e) { return ''; } };

    // redroid containers are reachable only after an explicit `adb connect`
    const targets = new Set();
    const ps = sh("docker ps --format '{{.Names}}|{{.Ports}}'", 8000);
    ps.split('\n').filter(Boolean).forEach(line => {
      const ports = (line.split('|')[1] || '');
      const m = ports.match(/:([0-9]{4,5})->5555\/tcp/);
      if (m) targets.add('127.0.0.1:' + m[1]);
    });
    const ips = sh("docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' $(docker ps -q)", 8000);
    ips.split(/\s+/).filter(Boolean).forEach(ip => targets.add(ip + ':5555'));
    targets.forEach(t => sh('adb connect ' + t, 6000));

    const out = sh('adb devices -l', 8000);
    const serials = out.split('\n').slice(1)
      .filter(l => /\bdevice\b/.test(l) && !/offline/.test(l))
      .map(l => l.split(/\s+/)[0]).filter(Boolean);
    const seen = new Set();
    const devices = [];
    serials.forEach(serial => {
      let model = '', hw = serial;
      try { model = execSync(`adb -s ${serial} shell getprop ro.product.model`, { timeout: 6000 }).toString('utf8').trim(); } catch (e) {}
      try { hw = execSync(`adb -s ${serial} shell getprop ro.serialno`, { timeout: 6000 }).toString('utf8').trim() || serial; } catch (e) {}
      if (seen.has(hw)) return;                 // 127.0.0.1:5557 and 172.17.0.4:5555 are the same phone
      seen.add(hw);
      devices.push({ serial, model: model || '?', online: true });
    });
    return ctx.sendJson(req, res, { devices }), true;
  }

  if (pathname === '/api/otp4/accounts' && req.method === 'GET') {
    let accs = [];
    try {
      const dir = path.join(ROOT_DIR, 'data', 'tg_sessions');
      accs = fs.readdirSync(dir).filter(f => /^tg_.*\.session$/.test(f)).map(f => f.replace(/\.session$/, ''));
    } catch (e) {}
    return ctx.sendJson(req, res, { accounts: accs.map(id => ({ id, name: id })) }), true;
  }

  if (pathname === '/api/otp4/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      try { if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile); } catch (e) {}
      // kill anything left over from a previous run (server restart, crashed parent, …)
      try { execSync("pkill -f 'otp_v4\\.py' || true", { timeout: 5000 }); } catch (e) {}
      try { fs.writeFileSync(path.join(ROOT_DIR, 'data', 'otp_v4_leases.json'), '{}'); } catch (e) {}

      const num = (v, d, lo, hi) => Math.max(lo, Math.min(hi, parseInt(v, 10) || d));
      const devices = Array.isArray(opts.devices) ? opts.devices.map(String).filter(Boolean) : [];
      const accounts = Array.isArray(opts.accounts) ? opts.accounts.map(String).filter(Boolean) : [];
      if (!devices.length) return ctx.sendJson(req, res, { error: 'pick at least one emulator' });

      // creators = parallel slots; bounded by BOTH devices and TG sessions, because one worker
      // needs one of each (two workers on one session locks the telethon SQLite file).
      const useBroker = !!opts.broker;
      const sessionCount = accounts.length || devices.length;
      // with the TG broker one session serves many workers, so the cap is only the device count
      const limit = useBroker ? devices.length : Math.min(devices.length, sessionCount);
      const creators = Math.max(1, Math.min(num(opts.creators, limit, 1, 64), limit));
      const usedDevices = devices.slice(0, creators);
      const warn = (parseInt(opts.creators, 10) || 0) > limit
        ? 'creators clamped to ' + limit + ' (emulators=' + devices.length +
          ', sessions=' + sessionCount + ')' : '';

      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'otp_v4.py')),
        '--devices', usedDevices.join(','),
        '--creators', String(creators),
        '--accounts', accounts.length ? accounts.join(',') : 'all',
        '--service', String(opts.service || 'FB NEW CREATE'),
        '--country', String(opts.country || 'Italy New Create'),
        '--first-wait', String(num(opts.firstWait, 35, 5, 120)),
        '--resend-every', String(num(opts.resendEvery, 40, 5, 180)),
        '--max-wait', String(num(opts.maxWait, 150, 20, 600)),
        '--max-resends', String(num(opts.maxResends, 3, 0, 8)),
        '--pacing', String(num(opts.pacing, 4, 0, 60)),
        '--reset', opts.reset === 'device' ? 'device' : (opts.reset === 'none' ? 'none' : 'app')];

      args.push('--parent-pid', String(process.pid));   // workers die with the dashboard
      if (useBroker) args.push('--broker', String(opts.brokerUrl || 'http://127.0.0.1:8099'));
      if (opts.rotateEvery) args.push('--rotate-every', String(num(opts.rotateEvery, 0, 0, 200)));
      if (opts.otpOnly) {
        // OTP-only: forgot → number → code screen → resend burst → store number+OTP. No account work.
        args.push('--otp-only',
          '--burst', String(num(opts.burst, 2, 0, 8)),
          '--burst-gap', String(num(opts.burstGap, 3, 1, 60)),
          '--tail-wait', String(num(opts.tailWait, 12, 5, 300)));
      } else {
        if (opts.recover !== false) args.push('--recover');
        if (opts.fallback === 'signup') args.push('--fallback', 'signup');
      }
      if (opts.proxyPool) args.push('--proxy-pool');
      if (opts.maxOtp) args.push('--max-otp', String(num(opts.maxOtp, 0, 0, 500)));
      if (opts.numbers) args.push('--numbers', String(opts.numbers).slice(0, 4000));
      // Start always begins from a clean slate
      args.push('--fresh');

      try {
        st.proc = spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true,
          env: Object.assign({}, process.env, {
            PYTHONUNBUFFERED: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
          }),
        });
      } catch (e) { return ctx.sendJson(req, res, { error: 'spawn failed: ' + e.message }); }

      st.startedAt = Date.now();
      st.config = { devices: usedDevices, accounts, creators, broker: useBroker,
                    maxOtp: opts.maxOtp || 0,
                    reset: opts.reset || 'app', otpOnly: !!opts.otpOnly };
      emit({ type: 'status', running: true });

      let buf = '';
      const procLog = path.join(ROOT_DIR, 'data', 'otp_v4.proc.log');
      try { fs.writeFileSync(procLog, '--- start ' + new Date().toISOString() + ' ' + args.slice(1).join(' ') + '\n'); } catch (e) {}
      const plog = (t) => { try { fs.appendFileSync(procLog, t); } catch (e) {} };
      const line = (l) => {
        if (!l) return;
        try { const o = JSON.parse(l); if (o && o.msg) { emit({ type: 'log', message: o.msg }); return; } } catch (e) {}
        emit({ type: 'log', message: l });
      };
      st.proc.on('error', (e) => { plog('[spawn error] ' + e.message + '\n'); emit({ type: 'log', message: '[spawn error] ' + e.message }); });
      st.proc.stdout.on('data', d => { plog(d.toString('utf8')); buf += d.toString('utf8'); const p = buf.split('\n'); buf = p.pop(); p.forEach(line); });
      st.proc.stderr.on('data', d => { const t = d.toString('utf8').trim(); plog('[stderr] ' + d.toString('utf8')); if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-400) }); });
      st.proc.on('exit', (code, signal) => {
        plog('--- exit code=' + code + ' signal=' + signal + '\n');
        try {
          const d = readRes();
          if (d.status === 'running') {
            // a Stop press kills the child before python can write "stopped"
            d.status = fs.existsSync(stopFile) ? 'stopped' : 'crashed';
            d.exit = { code, signal };
            fs.writeFileSync(resFile, JSON.stringify(d, null, 1));
          }
        } catch (e) {}
        emit({ type: 'status', running: false, code, signal });
      });
      return ctx.sendJson(req, res, { status: 'SUCCESS', devices: usedDevices, accounts,
                                      creators, warning: warn });
    });
    return true;
  }

  if (pathname === '/api/otp4/stop' && req.method === 'POST') {
    body().then(() => {
      try { fs.writeFileSync(stopFile, '1'); } catch (e) {}
      try {
        const proc = st.proc;                     // pin it: a fast restart must not be killed
        if (running()) {
          ctx.killProcessGroup(proc, 'SIGTERM');
          setTimeout(() => {
            try {
              // only escalate on the *same* process — a Start pressed in the meantime has a new one
              if (proc && proc.exitCode === null && st.proc === proc) {
                ctx.killProcessGroup(proc, 'SIGKILL');
              }
            } catch (e) {}
          }, 12000);
        }
      } catch (e) {}
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  if (pathname === '/api/otp4/results' && req.method === 'GET') {
    const d = readRes();
    return ctx.sendJson(req, res, { rows: d.rows || [], status: d.status || 'idle' }), true;
  }

  if (pathname === '/api/otp4/clear' && req.method === 'POST') {
    body().then(opts => {
      const what = String(opts.what || 'both');
      if (what === 'rows' || what === 'both') {
        try { fs.writeFileSync(resFile, JSON.stringify({ status: 'idle', rows: [] }, null, 1)); } catch (e) {}
        try { if (fs.existsSync(usedFile)) fs.unlinkSync(usedFile); } catch (e) {}
      }
      ctx.sendJson(req, res, { status: 'SUCCESS', cleared: what });
    });
    return true;
  }

  if (pathname === '/api/otp4/codes' && req.method === 'GET') {
    let rows = [];
    try { rows = JSON.parse(fs.readFileSync(codesFile, 'utf8')) || []; } catch (e) { rows = []; }
    return ctx.sendJson(req, res, { codes: rows, count: rows.length }), true;
  }

  if (pathname === '/api/otp4/codes/csv' && req.method === 'GET') {
    let rows = [];
    try { rows = JSON.parse(fs.readFileSync(codesFile, 'utf8')) || []; } catch (e) { rows = []; }
    const csv = rows.map(r => [r.number || '', r.otp || '', r.session || '', r.device || ''].join(',')).join('\n');
    res.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename="otp_v4_codes.csv"' });
    res.end(csv);
    return true;
  }

  if (pathname === '/api/otp4/leases' && req.method === 'GET') {
    let leases = {};
    try { leases = JSON.parse(fs.readFileSync(leaseFile, 'utf8')) || {}; } catch (e) { leases = {}; }
    return ctx.sendJson(req, res, { leases, running: running() }), true;
  }

  if (pathname === '/api/otp4/saved' && req.method === 'GET') {
    let rows = [];
    try { rows = JSON.parse(fs.readFileSync(savedFile, 'utf8')) || []; } catch (e) { rows = []; }
    return ctx.sendJson(req, res, {
      accounts: rows.map(r => ({
        uid: r.uid, name: r.name, phone: r.phone, password: r.password, otp: r.otp,
        cookies: Object.keys(r.cookies || {}), cookie_header: r.cookie_header || '',
        has_token: !!r.access_token, uuid: r.uuid, device: r.device, created_at: r.created_at,
        state: r.state || 'unverified',
      })),
      count: rows.length,
    }), true;
  }

  if (pathname === '/api/otp4/open' && req.method === 'POST') {
    body().then(opts => {
      const uid = String(opts.uid || '');
      if (!uid) return ctx.sendJson(req, res, { error: 'uid required' });
      try {
        const child = spawn(ctx.PYTHON_BIN,
          [ctx.resolveScript(path.join(ROOT_DIR, 'tools', 'inject_fb_session.py')), '--uid', uid],
          { cwd: ROOT_DIR, detached: true, windowsHide: true, stdio: 'ignore',
            env: Object.assign({}, process.env, { DISPLAY: process.env.DISPLAY || ':0',
              PLAYWRIGHT_BROWSERS_PATH: path.join(ROOT_DIR, 'engine', 'ms-playwright') }) });
        child.unref();
        return ctx.sendJson(req, res, { status: 'SUCCESS', uid, launched: true });
      } catch (e) { return ctx.sendJson(req, res, { error: e.message }); }
    });
    return true;
  }

  if (pathname === '/api/otp4/saved/csv' && req.method === 'GET') {
    let rows = [];
    try { rows = JSON.parse(fs.readFileSync(savedFile, 'utf8')) || []; } catch (e) { rows = []; }
    const csv = rows.map(r => [r.uid || '', r.phone || '', r.name || '', r.password || '',
      r.otp || '', r.cookie_header || '', r.access_token || '', r.uuid || ''].join(',')).join('\n');
    res.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename="otp_v4_accounts.csv"' });
    res.end(csv);
    return true;
  }

  if (pathname === '/api/otp4/csv' && req.method === 'GET') {
    const rows = readRes().rows || [];
    const csv = rows.map(r => [r.phone || '', r.otp || '', r.account || '', r.device || '',
      r.state || '', r.status || '', new Date((r.ts || 0) * 1000).toISOString()].join(',')).join('\n');
    res.writeHead(200, {
      'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename="otp_v4.csv"',
    });
    res.end(csv);
    return true;
  }

  return false;
};
