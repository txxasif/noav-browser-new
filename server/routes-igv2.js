/** IG Creator v2 APIs (/api/igv2/*) — Meta list -> emulator onboarding -> cookies.
 *
 * One engine slot (`igv2`, see server/context.js) running run_igv2.py:
 * pop a Meta-list account -> native-app onboarding on Redroid (no phone wall)
 * -> host-browser cookie mint -> banked for the TG cookie tasks (pool drain).
 */
module.exports = function handleIgV2(req, res, urlObj, pathname, ctx) {
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const PYTHON_BIN = ctx.PYTHON_BIN;
  const slot = ctx.slot('igv2');

  // GET /api/igv2/status
  if (pathname === '/api/igv2/status' && req.method === 'GET') {
    ctx.reapDeadEngine('igv2');
    let accounts = [];
    try { accounts = ctx.getAccounts() || []; } catch (e) {}
    let metaList = 0, igPool = 0;
    try {
      for (const a of accounts) {
        if ((a.target || '') === 'telegram') continue;
        const st = String(a.status || '');
        if (st === 'MetaCreated') metaList++;
        if ((a.platform || '') === 'Meta+Instagram'
            && (a.cookies || '') !== ''
            && (st === 'Created' || st === '')) igPool++;
      }
    } catch (e) {}
    return (ctx.sendJson(req, res, {
      running: !!(slot.proc && slot.proc.exitCode === null) || !!slot.inFlight,
      mode: (slot.config && slot.config.mode) || 'ar',
      engine: slot.config || null,
      meta_list_available: metaList,
      ig_pool_available: igPool,
    }), true);
  }

  // ---- proxy pool (data/igv2_proxies.json, managed by emu/proxy_pool.py) ----------------
  // GET  /api/igv2/zenex-key         -> { set, hint }   (key never leaves the server)
  // POST /api/igv2/zenex-key {key}   -> save (empty clears); passed to workers as IGV2_ZENEX_KEY
  if (pathname === '/api/igv2/zenex-key') {
    const keyFile = path.join(ROOT_DIR, 'data', 'igv2_zenex.json');
    const readKey = () => { try { return String(JSON.parse(fs.readFileSync(keyFile, 'utf8')).key || ''); } catch (e) { return ''; } };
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
      return true;                      // handled — without this the next handler also answers and the server crashes
    }
  }

  // GET  /api/igv2/proxies               -> { proxies:[{id,host,port,user(masked),status,stats,...}], summary }
  // POST /api/igv2/proxies  {text}       -> add "host:port:user:pass" lines (h14x style, one per line)
  // POST /api/igv2/proxies/remove {id}   -> delete one
  // POST /api/igv2/proxies/probe {id|'all'} -> re-test (status ok|balance|auth|down)
  if (pathname.startsWith('/api/igv2/proxies')) {
    const { execFile } = require('child_process');
    const runPool = (args, stdin) => new Promise((resolve) => {
      const child = execFile(PYTHON_BIN, ['-m', 'emu.proxy_pool', ...args],
        { cwd: ROOT_DIR, timeout: 120000, maxBuffer: 4 * 1024 * 1024, env: Object.assign({}, process.env, { PYTHONPATH: ROOT_DIR }) },
        (err, stdout) => {
          try { resolve(JSON.parse(String(stdout || '').trim().split('\n').pop())); }
          catch (e) { resolve({ error: (err && err.message) || 'proxy pool call failed' }); }
        });
      if (stdin !== undefined) { child.stdin.end(stdin); }
    });
    const readBody = () => new Promise((resolve) => {
      let b = '';
      req.on('data', c => { b += c; });
      req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
    });
    (async () => {
      if (pathname === '/api/igv2/proxies' && req.method === 'GET') {
        return ctx.sendJson(req, res, await runPool(['list']));
      }
      const body = req.method === 'POST' ? await readBody() : {};
      if (pathname === '/api/igv2/proxies' && req.method === 'POST') {
        const out = await runPool(['add'], String(body.text || ''));
        const probed = out.added ? await runPool(['probe', 'all']) : null;   // new rows start 'unknown'
        return ctx.sendJson(req, res, Object.assign(out, { probed }));
      }
      if (pathname === '/api/igv2/proxies/remove' && req.method === 'POST') {
        return ctx.sendJson(req, res, await runPool(['remove', String(body.id || '')]));
      }
      if (pathname === '/api/igv2/proxies/probe' && req.method === 'POST') {
        return ctx.sendJson(req, res, await runPool(['probe', String(body.id || 'all')]));
      }
      res.writeHead(404, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'not found' }));
    })();
    return true;
  }

  // POST /api/igv2/start
  if (pathname === '/api/igv2/start' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', async () => {
      let opts = { target: 0, serial: '', serials: '', headless: true, delay: 4, mode: 'ar' };
      try {
        if (body) opts = Object.assign(opts, JSON.parse(body));
      } catch (e) {}
      const targetSlot = 'igv2';
      if (ctx.reapDeadEngine(targetSlot) || slot.inFlight) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'IG Creator v2 is already running.' }));
        return;
      }
      slot.inFlight = true;
      const releaseStart = () => { slot.inFlight = false; };

      let licCheck;
      try {
        licCheck = await ctx.licenseMgr.validateOrActivateLicense(null, false);
      } catch (licenseErr) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'License validation failed: ' + licenseErr.message }));
        releaseStart();
        return;
      }
      if (!licCheck.isValid) {
        res.writeHead(403, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'UNLICENSED', error: 'Active license required to start IG Creator v2.' }));
        releaseStart();
        return;
      }

      const target = Math.max(0, parseInt(opts.target || 0, 10) || 0);
      const serials = String(opts.serials || opts.serial || process.env.IGV2_SERIALS || process.env.IGV2_SERIAL || 'localhost:5555');
      const headless = opts.headless !== false;
      const delay = Math.max(0, parseInt(opts.delay || 4, 10) || 0);
      const concurrency = Math.max(1, Math.min(10, parseInt(opts.concurrency || 1, 10) || 1));
      // Creation mode (switchable from the panel at any time):
      //   ru     = Russian app signup (email only) -> human check -> logout -> Via web login -> cookie
      //   ar     = Arabic app signup (email only) -> human check -> cookie from
      //            the app session token            (CURRENT DEFAULT, 2026-10-25)
      //   app    = legacy: Meta-list account -> app onboarding (no cookies)
      //   both   = legacy: app onboarding, then browser login to mint cookies
      //   web    = legacy: browser-only join + cookies (email-OTP path)
      const mode = ['ar', 'ru', 'es', 'mix', 'app', 'both', 'web'].includes(String(opts.mode)) ? String(opts.mode) : 'ar';
      const useProxy = opts.proxy === true || String(opts.proxy) === 'on';   // Off by default; emulator proxy is only attached when user connects from UI
      const mail = ['priyo', 'grabmail', 'mailtm'].includes(String(opts.mail)) ? String(opts.mail) : 'priyo';
      slot.config = { target, serials, headless, delay, concurrency, mode, mail, proxy: useProxy };

      const isWin = process.platform === 'win32';
      const defaultBrowsersPath = fs.existsSync(path.join(ROOT_DIR, '_internal', 'ms-playwright'))
        ? path.join(ROOT_DIR, '_internal', 'ms-playwright')
        : path.join(ROOT_DIR, 'engine', 'ms-playwright');
      const args = [
        ctx.resolveScript(path.join(ROOT_DIR, 'run_igv2.py')),
        '--serials', serials,
        '--target', String(target),
        '--delay', String(delay),
        '--concurrency', String(concurrency),
        '--mode', mode,
      ];
      if (headless) args.push('--headless');

      console.log(`[MetaCreator] Starting igv2 worker: ${PYTHON_BIN} ${args.join(' ')}`);
      try {
        ctx.resetWorkerBuffer(targetSlot);
        slot.proc = spawn(PYTHON_BIN, args, {
          cwd: ROOT_DIR,
          detached: !isWin,
          windowsHide: true,
          env: Object.assign({}, process.env, {
            IGV2_MAIL: mail,
            ...(useProxy ? {} : { IGV2_NO_PROXY: '1' }),
            ...(() => { try { const k = JSON.parse(fs.readFileSync(path.join(ROOT_DIR, 'data', 'igv2_zenex.json'), 'utf8')).key; return k ? { IGV2_ZENEX_KEY: String(k) } : {}; } catch (e) { return {}; } })(),
            PYTHONUNBUFFERED: '1',
            PYTHONUTF8: '1',
            PYTHONIOENCODING: 'utf-8',
            PLAYWRIGHT_BROWSERS_PATH: process.env.PLAYWRIGHT_BROWSERS_PATH || defaultBrowsersPath,
          })
        });
      } catch (spawnErr) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'Failed to spawn igv2 worker: ' + spawnErr.message }));
        releaseStart();
        return;
      }

      ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: targetSlot, running: true });
      ctx.broadcastEvent({ type: 'loop_started', pipeline: 'meta', engine: targetSlot, mode: 'igv2' });
      const rlHandle = ctx.runlog ? ctx.runlog.start('igv2', { argv: args, route: 'igv2' }) : null;
      slot.runlog = rlHandle;

      slot.proc.stdout.on('data', data => {
        if (rlHandle && ctx.runlog) ctx.runlog.line(rlHandle, data);
        for (const line of ctx.feedWorkerStdout(data, targetSlot)) ctx.consumeWorkerLine(line, targetSlot);
      });
      slot.proc.stderr.on('data', data => {
        if (rlHandle && ctx.runlog) ctx.runlog.line(rlHandle, data);
        const text = data.toString('utf-8').trim();
        if (!text) return;
        if (/socket\.send\(\) raised exception\.?/i.test(text)) return;
        console.error(`[IGV2 STDERR] ${text}`);
        ctx.broadcastEvent({ type: 'log', pipeline: 'meta', engine: targetSlot, route: 'igv2', message: `[STDERR] ${text}` });
      });
      slot.proc.on('error', spawnErr => {
        console.error(`[MetaCreator] igv2 worker process error: ${spawnErr.message}`);
        ctx.broadcastEvent({ type: 'log', pipeline: 'meta', engine: targetSlot, route: 'igv2', message: `[Worker] ${spawnErr.message}` });
        releaseStart();
        if (rlHandle && ctx.runlog) ctx.runlog.end(rlHandle);
        if (slot.proc) slot.proc = null;
      });
      slot.proc.on('close', code => {
        ctx.flushWorkerBuffer(targetSlot);
        if (rlHandle && ctx.runlog) ctx.runlog.end(rlHandle);
        console.log(`[MetaCreator] igv2 loop process exited with code ${code}`);
        ctx.broadcastEvent({ type: 'loop_stopped', pipeline: 'meta', engine: targetSlot, route: 'igv2', exit_code: code });
        ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: targetSlot, running: false });
        slot.proc = null;
        slot.inFlight = false;
      });

      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'SUCCESS', message: 'IG Creator v2 started.' }));
      releaseStart();
    });
    return true;
  }

  // POST /api/igv2/stop
  if (pathname === '/api/igv2/stop' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      try {
        if (slot.proc && slot.proc.exitCode === null) {
          ctx.killProcessGroup(slot.proc, 'SIGTERM');
          slot.stoppedAt = Date.now();
          setTimeout(() => {
            try {
              if (slot.proc && slot.proc.exitCode === null) ctx.killProcessGroup(slot.proc, 'SIGKILL');
            } catch (e) {}
          }, 15000);
        }
      } catch (e) {}
      slot.config = null;
      try {
        if (slot.proc && slot.proc.exitCode !== null) slot.proc = null;
      } catch (e) {}
      slot.inFlight = false;
      ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: 'igv2', running: false });
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'SUCCESS', message: 'IG Creator v2 stop requested.' }));
    });
    return true;
  }

  return false;
};
