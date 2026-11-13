/** IG Creator v4 (/api/igv4/*) — WEB number signup (AZ bot) -> instagram.com -> cookies.
 *
 * Sibling of routes-igv3 (emulator). Spawns `igv4.py` as its own process; results are
 * read back from data/igv4_runs.json and the cookies land in cookies/igv4_<handle>.header.
 */
module.exports = function handleIgV4(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/igv4/') !== 0) return false;
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const runsFile = path.join(ROOT_DIR, 'data', 'igv4_runs.json');

  const st = (global.__igv4 = global.__igv4 || { proc: null, startedAt: 0 });

  const readRuns = () => {
    try { return JSON.parse(fs.readFileSync(runsFile, 'utf8')) || []; } catch (e) { return []; }
  };
  const running = () => !!(st.proc && st.proc.exitCode === null && st.proc.signalCode === null);
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const emit = (o) => ctx.broadcastEvent(Object.assign({ pipeline: 'meta', engine: 'igv4', route: 'igv4' }, o));

  if (pathname === '/api/igv4/status' && req.method === 'GET') {
    const runs = readRuns();
    (async () => {
      let accounts = null;
      try {
        const all = (ctx.getAccounts ? await ctx.getAccounts() : []) || [];
        accounts = all.filter(a => {
          if (a.source === 'igv4') return !!a.instagram_username;
          try {
            const ex = typeof a.extra === 'string' ? JSON.parse(a.extra || '{}') : (a.extra || {});
            return (!!ex.igv4 || ex.source === 'igv4') && !!a.instagram_username;
          } catch (e) { return false; }
        }).length;
      } catch (e) { accounts = null; }
      ctx.sendJson(req, res, {
        running: running(),
        started_at: st.startedAt || 0,
        runs: runs.slice(-60),
        ok: runs.filter(r => r && r.ok).length,
        accounts,
        total: runs.length,
      });
    })();
    return true;
  }

  if (pathname === '/api/igv4/cookies' && req.method === 'GET') {
    let files = [];
    try {
      files = fs.readdirSync(path.join(ROOT_DIR, 'cookies'))
        .filter(f => /^igv4_.*\.header$/.test(f));
    } catch (e) {}
    return ctx.sendJson(req, res, { files }), true;
  }

  if (pathname === '/api/igv4/accounts' && req.method === 'GET') {
    (async () => {
      try {
        const all = (ctx.getAccounts ? await ctx.getAccounts() : []) || [];
        const rows = all.filter(a => {
          if (a.source === 'igv4') return true;
          try {
            const ex = typeof a.extra === 'string' ? JSON.parse(a.extra || '{}') : (a.extra || {});
            return !!ex.igv4 || ex.source === 'igv4';
          } catch (e) { return false; }
        });
        return ctx.sendJson(req, res, { status: 'SUCCESS', count: rows.length, accounts: rows }), true;
      } catch (e) {
        return ctx.sendJson(req, res, { status: 'ERROR', error: String(e.message || e), accounts: [] }), true;
      }
    })();
    return true;
  }

  if (pathname === '/api/igv4/creds' && req.method === 'GET') {
    try {
      const txt = fs.readFileSync(path.join(ROOT_DIR, 'data', 'igv4_creds.txt'), 'utf8');
      const rows = txt.split('\n').filter(Boolean).map((line) => {
        const i = line.indexOf('|');
        const j = i >= 0 ? line.indexOf('|', i + 1) : -1;
        if (i < 0 || j < 0) return null;
        const cookies = line.slice(j + 1);
        return {
          username: line.slice(0, i),
          password: line.slice(i + 1, j),
          cookies_len: cookies.length,
          has_sessionid: cookies.indexOf('sessionid=') >= 0,
          cookies,
        };
      }).filter(Boolean);
      return ctx.sendJson(req, res, { rows }), true;
    } catch (e) {
      return ctx.sendJson(req, res, { rows: [] }), true;
    }
  }

  if (pathname === '/api/igv4/cookie' && req.method === 'GET') {
    const name = String((urlObj && urlObj.query && urlObj.query.name) || '');
    if (!/^igv4_[A-Za-z0-9._-]+\.header$/.test(name)) return ctx.sendJson(req, res, { error: 'bad name' }), true;
    try {
      const txt = fs.readFileSync(path.join(ROOT_DIR, 'cookies', name), 'utf8');
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(txt);
    } catch (e) { ctx.sendJson(req, res, { error: String(e.message || e) }); }
    return true;
  }

  if (pathname === '/api/igv4/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      // Stale children from a previous dashboard (crash/restart) keep the TG .session sqlite locked,
      // which surfaces as OperationalError -> "TgNumbers: no authorized TG session". Reap them first.
      try {
        const { execSync } = require('child_process');
        const pids = execSync("pgrep -f 'igv4[.]py' || true", { encoding: 'utf8' })
          .split('\n').map(s => parseInt(s, 10)).filter(Boolean);
        pids.forEach(pid => { try { process.kill(pid, 'SIGTERM'); } catch (e) {} });
        if (pids.length) console.log(`[igv4] reaped ${pids.length} stale run(s) before start: ${pids.join(',')}`);
      } catch (e) {}
      const creators = Math.max(1, Math.min(8, parseInt(opts.creators, 10) || 1));
      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'igv4.py')),
        '--creators', String(creators)];
      if (opts.parallel) args.push('--parallel');
      if (opts.headless) args.push('--headless');
      if (opts.numbers) args.push('--numbers', String(opts.numbers).slice(0, 2000));
      if (opts.tg) args.push('--tg', String(opts.tg));
      if (opts.bot) args.push('--bot', String(opts.bot));
      if (opts.country) {
        args.push('--country', String(opts.country));       // FR / IT for the OTP-receiver bot
        args.push('--proxy-country', String(opts.country)); // keep the exit in the same country
      }
      if (opts.signupProxy && opts.signupProxy !== 'off') {
        args.push('--signup-proxy', String(opts.signupProxy));
        // the proxy exit must follow the number's country — `--proxy-country IT` used to be pushed
        // unconditionally here and argparse keeps the LAST value, so "OTP Reciver — France" was
        // silently running FR numbers through an IT exit.
        if (!opts.country) args.push('--proxy-country', 'IT');
      }
      // Meta/IG parity: the run keeps cycling passes until Stop or the target is reached.
      if (opts.forever !== false) args.push('--forever');
      args.push('--target', String(Math.max(0, parseInt(opts.target, 10) || 0)));
      if (opts.protonRotate) {
        args.push('--proton-rotate');
        args.push('--vpn-pair', String(opts.vpnPair || 'IT,FR'));
        if (opts.vpnCountry) args.push('--vpn-country', String(opts.vpnCountry));
        args.push('--rotate-after', String(Math.max(1, Math.min(10, parseInt(opts.rotateAfter, 10) || 3))));
      }
      if (opts.service) args.push('--service', String(opts.service));
      if (opts.device) args.push('--device', String(opts.device));
      if (opts.password) args.push('--password', String(opts.password));
      const env = Object.assign({}, process.env, { PYTHONUNBUFFERED: '1', PYTHONUTF8: '1' });
      if (!env.DISPLAY && process.platform === 'linux') env.DISPLAY = ':0';
      try {
        st.proc = spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true, env,
        });
      } catch (e) { return ctx.sendJson(req, res, { error: 'spawn failed: ' + e.message }); }
      st.startedAt = Date.now();
      emit({ type: 'status', running: true });
      st.proc.stdout.on('data', d => String(d).split('\n').forEach(l => {
        if (l.trim()) emit({ type: 'log', message: l.slice(0, 400) });
      }));
      st.proc.stderr.on('data', d => {
        const t = String(d).trim();
        if (t) emit({ type: 'log', message: '[stderr] ' + t.slice(-300) });
      });
      st.proc.on('exit', (code, signal) => emit({ type: 'status', running: false, code, signal }));
      return ctx.sendJson(req, res, { status: 'SUCCESS', creators });
    });
    return true;
  }

  if (pathname === '/api/igv4/delete' && req.method === 'POST') {
    body().then(async (opts) => {
      const ids = (Array.isArray(opts.ids) ? opts.ids : (opts.id ? [opts.id] : [])).map(String).filter(Boolean);
      const all = opts.all === true;
      if (!ids.length && !all) return ctx.sendJson(req, res, { error: 'id/ids required (or all:true)' });
      let deleted = 0, files = 0;
      const handles = [];
      try {
        const accs = (ctx.getAccounts ? await ctx.getAccounts() : []) || [];
        const targets = all
          ? accs.filter(a => (a.extra && a.extra.igv4) || a.source === 'igv4')
          : accs.filter(a => ids.indexOf(String(a.id)) >= 0);
        for (const a of targets) {
          const safe = String(a.id).replace(/'/g, "''");
          const r = await ctx.runPython(`import store; store.delete_record('${safe}')`);
          if (r && r.ok) deleted += 1;
          const h = String(a.instagram_username || a.username || '');
          if (h) handles.push(h);
        }
      } catch (e) { return ctx.sendJson(req, res, { error: 'delete failed: ' + (e.message || e) }); }
      // cookies + creds lines for the deleted handles
      for (const h of handles) {
        for (const ext of ['.header', '.json']) {
          try { fs.unlinkSync(path.join(ROOT_DIR, 'cookies', `igv4_${h}${ext}`)); files += 1; } catch (e) {}
        }
      }
      try {
        const cf = path.join(ROOT_DIR, 'data', 'igv4_creds.txt');
        if (fs.existsSync(cf) && handles.length) {
          const kept = fs.readFileSync(cf, 'utf8').split('\n')
            .filter(l => l && handles.indexOf(l.split('|')[0]) < 0);
          fs.writeFileSync(cf, kept.join('\n') + (kept.length ? '\n' : ''));
        }
      } catch (e) {}
      emit({ type: 'status', deleted });
      return ctx.sendJson(req, res, { status: 'SUCCESS', deleted, files });
    });
    return true;
  }

  if (pathname === '/api/igv4/stop' && req.method === 'POST') {
    body().then(() => {
      try {
        if (running()) ctx.killProcessGroup(st.proc, 'SIGTERM');
      } catch (e) {}
      ctx.sendJson(req, res, { status: 'SUCCESS' });
    });
    return true;
  }

  return false;
};
