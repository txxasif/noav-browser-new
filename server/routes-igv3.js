/** IG Creator v3 APIs (/api/igv3/*) — Meta list -> emulator IG login -> logout -> browser login -> cookies.
 *
 * One engine slot (`igv3`, see server/context.js) running run_igv3.py:
 * pop a Meta-list account -> native-app onboarding on Redroid -> app logout ->
 * WebView-shell browser login (same creds, priyo email code) -> banked for
 * the TG cookie tasks (pool drain).
 */
const openBusy = new Set();

module.exports = function handleIgV3(req, res, urlObj, pathname, ctx) {
  const { path, fs, spawn } = ctx;
  const ROOT_DIR = ctx.ROOT_DIR;
  const PYTHON_BIN = ctx.PYTHON_BIN;
  const slot = ctx.slot('igv3');

  // GET /api/igv3/status
  if (pathname === '/api/igv3/status' && req.method === 'GET') {
    ctx.reapDeadEngine('igv3');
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
      engine: slot.config || null,
      meta_list_available: metaList,
      ig_pool_available: igPool,
    }), true);
  }

  // GET /api/igv3/inbox?email=addr  -> { ok, email, code, subject, messages }
  // One-shot inbox read (priyo first, grabmail fallback) for the v3 list
  // "email box": server-side mailbox, works regardless of emulator state.
  if (pathname === '/api/igv3/inbox' && req.method === 'GET') {
    const email = String((urlObj.searchParams && urlObj.searchParams.get('email')) || '').trim().slice(0, 120);
    if (!email || email.indexOf('@') < 0) {
      return (ctx.sendJson(req, res, { ok: false, error: 'email required' }), true);
    }
    const { execFile } = require('child_process');
    execFile(PYTHON_BIN, ['-m', 'emu.mailwatch', email, '--timeout', '20'],
      { cwd: ROOT_DIR, timeout: 60000, maxBuffer: 1024 * 1024, env: Object.assign({}, process.env, { PYTHONPATH: ROOT_DIR }) },
      (err, stdout) => {
        try {
          const last = String(stdout || '').trim().split('\n').pop();
          ctx.sendJson(req, res, JSON.parse(last));
        } catch (e) {
          ctx.sendJson(req, res, { ok: false, email, error: (err && err.message) || 'inbox read failed' });
        }
      });
    return true;
  }

  // POST /api/igv3/start
  if (pathname === '/api/igv3/start' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', async () => {
      let opts = { target: 0, serial: '', serials: '', headless: true, delay: 4 };
      try {
        if (body) opts = Object.assign(opts, JSON.parse(body));
      } catch (e) {}
      const targetSlot = 'igv3';
      if (ctx.reapDeadEngine(targetSlot) || slot.inFlight) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'IG Creator v3 is already running.' }));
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
        res.end(JSON.stringify({ status: 'UNLICENSED', error: 'Active license required to start IG Creator v3.' }));
        releaseStart();
        return;
      }

      // Starting v3 takes over: stop every other running engine first.
      for (const name of Object.keys(ctx.engineSlots)) {
        if (name === 'igv3') continue;
        const other = ctx.engineSlots[name];
        try {
          const victim = other.proc;
          if (victim && victim.exitCode === null) {
            ctx.killProcessGroup(victim, 'SIGTERM');
            other.stoppedAt = Date.now();
            setTimeout(() => { try { if (victim.exitCode === null) ctx.killProcessGroup(victim, 'SIGKILL'); } catch (e) {} }, 15000);
            ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: name, running: false });
          }
        } catch (e) {}
        other.config = null;
        other.inFlight = false;
      }

      const target = Math.max(0, parseInt(opts.target || 0, 10) || 0);
      const serials = String(opts.serials || opts.serial || process.env.IGV3_SERIALS || process.env.IGV3_SERIAL || '').trim();
      if (!serials) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'No IG emulator selected/found — start one (not a cm-* miner) and pick it.' }));
        releaseStart();
        return;
      }
      const headless = opts.headless !== false;
      const delay = Math.max(0, parseInt(opts.delay || 4, 10) || 0);
      const concurrency = Math.max(1, Math.min(10, parseInt(opts.concurrency || 1, 10) || 1));
      // Source tab: 'meta' (Meta-list login chain) | 'direct' (native email
      // signup + human -> selfie -> appeal chain). Provider/display only matter
      // for direct.
      const source = opts.source === 'direct' ? 'direct' : 'meta';
      const provider = opts.provider === 'priyo' ? 'priyo' : 'grabmail';
      const display = String(opts.display || '').slice(0, 60);
      // Opt-in rotation: Proton egress + auto mail-provider switch on the
      // restrict-domain flag. Off by default; same pattern as worker.py.
      // v3 policy: Proton pool is USA-only unless the user types other
      // countries explicitly.
      const protonRotate = opts.proton_rotate === true;
      const rotateMail = opts.rotate_mail === true;
      // SMS window (seconds) — operator-settable from the v3 panel.
      const smsWait = Math.max(10, Math.min(600, parseInt(opts.sms_wait || 40, 10) || 40));
      // Zenex range(s) for the SMS leg — OTP-Lab format, e.g. "393XXX7006".
      const smsRange = String(opts.sms_range || '').split(',').map(x => x.trim())
        .filter(x => /^\d{3,}X*$/i.test(x)).join(',');
      let vpnCountry = String(opts.vpn_country || '').toUpperCase().split(',')
        .map(s => s.trim()).filter(s => /^[A-Z]{2}$/.test(s)).join(',');
      if (protonRotate && !vpnCountry) vpnCountry = 'US';
      slot.config = { target, serials, headless, delay, concurrency, source, provider, display,
                      proton_rotate: protonRotate, rotate_mail: rotateMail, vpn_country: vpnCountry,
                      sms_wait: smsWait, sms_range: smsRange };

      const isWin = process.platform === 'win32';
      const args = [
        ctx.resolveScript(path.join(ROOT_DIR, 'run_igv3.py')),
        '--serials', serials,
        '--target', String(target),
        '--delay', String(delay),
        '--concurrency', String(concurrency),
        '--source', source,
        '--provider', provider,
        '--sms-wait', String(smsWait),
      ];
      if (smsRange) args.push('--sms-range', smsRange);
      if (display) args.push('--display', display);
      if (protonRotate) args.push('--proton-rotate');
      if (rotateMail) args.push('--rotate-mail');
      if (vpnCountry) args.push('--vpn-country', vpnCountry);
      if (headless) args.push('--headless');

      console.log(`[MetaCreator] Starting igv3 worker: ${PYTHON_BIN} ${args.join(' ')}`);
      try {
        ctx.resetWorkerBuffer(targetSlot);
        slot.proc = spawn(PYTHON_BIN, args, {
          cwd: ROOT_DIR,
          detached: !isWin,
          windowsHide: true,
          env: Object.assign({}, process.env, {
            PYTHONUNBUFFERED: '1',
            PYTHONUTF8: '1',
            PYTHONIOENCODING: 'utf-8',
          })
        });
      } catch (spawnErr) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'Failed to spawn igv3 worker: ' + spawnErr.message }));
        releaseStart();
        return;
      }

      ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: targetSlot, running: true });
      ctx.broadcastEvent({ type: 'loop_started', pipeline: 'meta', engine: targetSlot, mode: 'igv3' });
      const rlHandle = ctx.runlog ? ctx.runlog.start('igv3', { argv: args, route: 'igv3' }) : null;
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
        console.error(`[IGV3 STDERR] ${text}`);
        ctx.broadcastEvent({ type: 'log', pipeline: 'meta', engine: targetSlot, route: 'igv3', message: `[STDERR] ${text}` });
      });
      slot.proc.on('error', spawnErr => {
        console.error(`[MetaCreator] igv3 worker process error: ${spawnErr.message}`);
        ctx.broadcastEvent({ type: 'log', pipeline: 'meta', engine: targetSlot, route: 'igv3', message: `[Worker] ${spawnErr.message}` });
        releaseStart();
        if (rlHandle && ctx.runlog) ctx.runlog.end(rlHandle);
        if (slot.proc) slot.proc = null;
      });
      slot.proc.on('close', code => {
        ctx.flushWorkerBuffer(targetSlot);
        if (rlHandle && ctx.runlog) ctx.runlog.end(rlHandle);
        console.log(`[MetaCreator] igv3 loop process exited with code ${code}`);
        ctx.broadcastEvent({ type: 'loop_stopped', pipeline: 'meta', engine: targetSlot, route: 'igv3', exit_code: code });
        ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: targetSlot, running: false });
        slot.proc = null;
        slot.inFlight = false;
      });

      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'SUCCESS', message: 'IG Creator v3 started.' }));
      releaseStart();
    });
    return true;
  }

  // POST /api/igv3/delete {id} — delete a v3 row (record + pin + app snapshot).
  if (pathname === '/api/igv3/delete' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      let id = null;
      try { id = JSON.parse(body || '{}').id; } catch (e) {}
      if (!id) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ERROR', error: 'Account ID is required.' }));
        return;
      }
      const { execFile } = require('child_process');
      const py = 'import store;store.delete_record(' + JSON.stringify(String(id)) + ');print("ok")';
      execFile(PYTHON_BIN, ['-c', py],
        { cwd: ROOT_DIR, timeout: 30000, env: Object.assign({}, process.env, { PYTHONPATH: ROOT_DIR }) },
        (err, stdout) => {
          try {
            const pinsFile = path.join(ROOT_DIR, 'data', 'igv3_pins.json');
            const pins = JSON.parse(fs.readFileSync(pinsFile, 'utf8'));
            let touched = false;
            for (const k of Object.keys(pins)) {
              if (pins[k] && pins[k].account_id === id) { delete pins[k]; touched = true; }
            }
            if (touched) fs.writeFileSync(pinsFile, JSON.stringify(pins));
          } catch (e) {}
          try {
            const sessDir = path.join(ROOT_DIR, 'data', 'app_sessions');
            for (const f of fs.readdirSync(sessDir)) {
              if (f.indexOf(String(id)) >= 0) fs.unlinkSync(path.join(sessDir, f));
            }
          } catch (e) {}
          ctx.broadcastEvent({ type: 'account_deleted', id });
          ctx.sendJson(req, res, { status: 'SUCCESS', deleted: 1 });
        });
    });
    return true;
  }

  // POST /api/igv3/stop
  if (pathname === '/api/igv3/stop' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      try {
        // Capture the proc NOW: the delayed SIGKILL below must hit this run,
        // never a worker started afterwards (that race silently killed fresh
        // runs with "exited with code null").
        const victim = slot.proc;
        if (victim && victim.exitCode === null) {
          ctx.killProcessGroup(victim, 'SIGTERM');
          slot.stoppedAt = Date.now();
          setTimeout(() => {
            try {
              if (victim.exitCode === null) ctx.killProcessGroup(victim, 'SIGKILL');
            } catch (e) {}
          }, 15000);
        }
      } catch (e) {}
      slot.config = null;
      try {
        if (slot.proc && slot.proc.exitCode !== null) slot.proc = null;
      } catch (e) {}
      slot.inFlight = false;
      ctx.broadcastEvent({ type: 'status', pipeline: 'meta', engine: 'igv3', running: false });
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'SUCCESS', message: 'IG Creator v3 stop requested.' }));
    });
    return true;
  }

  // POST /api/igv3/open { id, serial } — log a banked account into the app on a
  // free emulator (open_igv3.py). Logout revokes the old session, so this is a
  // fresh app login with the stored creds (emailed code read server-side).
  if (pathname === '/api/igv3/open' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      let o = {};
      try { o = JSON.parse(body || '{}'); } catch (e) {}
      const id = String(o.id || '').trim();
      const serial = String(o.serial || '').trim();
      const fail = (code, error) => { res.writeHead(code, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ status: 'ERROR', error })); };
      if (!id || !serial) return fail(400, 'id and serial required');
      const busy = String((slot.config && slot.config.serials) || '').split(',').map(x => x.trim());
      if (slot.proc && slot.proc.exitCode === null && busy.indexOf(serial) >= 0) {
        return fail(409, serial + ' is used by the running creator — pick another emulator.');
      }
      if (openBusy.has(serial)) return fail(409, serial + ' is already opening an account.');
      openBusy.add(serial);
      const emit = (message) => ctx.broadcastEvent({ type: 'log', pipeline: 'meta', engine: 'igv3', route: 'igv3', message });
      let proc;
      try {
        proc = spawn(PYTHON_BIN, [ctx.resolveScript(path.join(ROOT_DIR, 'open_igv3.py')), '--id', id, '--serial', serial], {
          cwd: ROOT_DIR, windowsHide: true,
          env: Object.assign({}, process.env, { PYTHONUNBUFFERED: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' })
        });
      } catch (e) { openBusy.delete(serial); return fail(500, 'spawn failed: ' + e.message); }
      const pipe = (d) => String(d).split('\n').forEach(l => { if (l.trim()) emit(l); });
      proc.stdout.on('data', pipe);
      proc.stderr.on('data', d => pipe('[STDERR] ' + d));
      proc.on('error', e => { openBusy.delete(serial); emit('[open] ' + e.message); });
      proc.on('close', code => { openBusy.delete(serial); emit('[open] finished (code ' + code + ')'); });
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'SUCCESS', message: 'opening ' + id + ' on ' + serial }));
    });
    return true;
  }

  return false;
};
