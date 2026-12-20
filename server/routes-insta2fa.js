/** Create Insta 2FA APIs (/api/insta2fa/*) — PayGo only.
 *
 * Runs insta2fa_worker.py: parallel Telegram worker slots (selected TG pool
 * accounts, tg_manager lease) drive PayGo "📱 Create Inst (2FA)" through the
 * Android Web Engine native signup + bot-coded 2FA flow. Each success is
 * "Account registered" on the bot and counted by tg_stats as well.
 *
 * Stats persistence: Created/Failed are LIFETIME totals stored in
 * data/insta2fa_state.json, so a server restart never zeroes the dashboard.
 * Last worker slots/logs/last target are restored too; slots that were active
 * when the server died are shown as interrupted (never as phantom Active).
 *
 * Status is worker-step aware: every native cycle emits insta2fa_step events
 * (lease → task → creds → browser → signup → 2fa → 2fa_mail → 2fa_key →
 * confirm → register → done / error) which are aggregated per slot here for
 * the dashboard's turbo-style worker cards.
 */
const fs = require('fs');
const path = require('path');

module.exports = function handleInsta2fa(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/insta2fa/') !== 0) return false;

  const ROOT_DIR = ctx.ROOT_DIR;
  const DATA_DIR = path.join(ROOT_DIR, 'data');
  const STATE_FILE = path.join(DATA_DIR, 'insta2fa_state.json');
  const PROXY_PREF_FILE = path.join(DATA_DIR, 'insta2fa_proxy_prefs.json');
  const GLOBAL_PROXY_FILE = path.join(DATA_DIR, 'igv2_proxies.json');
  const PROXY_COUNTRIES = [
    'DEFAULT', 'RANDOM', 'US', 'CA', 'GB', 'DE', 'FR', 'IT',
    'NL', 'ES', 'SG', 'JP', 'AU', 'BD', 'PK', 'IN', 'PH', 'BR',
  ];

  function loadGlobalPoolStats() {
    try {
      if (fs.existsSync(GLOBAL_PROXY_FILE)) {
        const rows = JSON.parse(fs.readFileSync(GLOBAL_PROXY_FILE, 'utf8'));
        if (Array.isArray(rows)) {
          const total = rows.length;
          const usable = rows.filter(r => r && (r.status === 'ok' || r.status === 'unknown')).length;
          return { total, usable };
        }
      }
    } catch (e) {}
    return { total: 0, usable: 0 };
  }

  function loadProxyPrefs() {
    try {
      if (fs.existsSync(PROXY_PREF_FILE)) {
        const j = JSON.parse(fs.readFileSync(PROXY_PREF_FILE, 'utf8')) || {};
        const country = String(j.country || 'DEFAULT').trim().toUpperCase() || 'DEFAULT';
        return { enabled: !!j.enabled, country };
      }
    } catch (e) {}
    return { enabled: false, country: 'DEFAULT' };
  }

  function saveProxyPrefs(cfg) {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    const country = String(cfg.country || 'DEFAULT').trim().toUpperCase() || 'DEFAULT';
    const out = { enabled: !!cfg.enabled, country, updated_at: Date.now() };
    const tmp = PROXY_PREF_FILE + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify(out, null, 2));
    fs.renameSync(tmp, PROXY_PREF_FILE);
    return out;
  }

  function loadState() {
    const s = {
      proc: null, startedAt: 0, config: null, workerPid: 0,
      stats: { done: 0, failed: 0, active: 0, target: 0 },
      slots: {}, logs: [], totals: { done: 0, failed: 0 },
      runDone: 0, runFailed: 0, failReasons: {},
      _stderrSeen: Object.create(null), _saveTimer: null,
    };
    try {
      if (!fs.existsSync(STATE_FILE)) return s;
      const saved = JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) || {};
      const t = saved.totals || {};
      s.totals = { done: Math.max(0, Number(t.done) || 0), failed: Math.max(0, Number(t.failed) || 0) };
      const lastTarget = Math.max(0, Number(saved.lastTarget) || 0);
      s.stats = { done: s.totals.done, failed: s.totals.failed, active: 0, target: lastTarget };
      s.config = saved.config || null;
      s.startedAt = Number(saved.started_at) || 0;
      if (saved.slots && typeof saved.slots === 'object') {
        Object.keys(saved.slots).forEach(k => {
          const sl = saved.slots[k];
          if (!sl || typeof sl !== 'object') return;
          const copy = Object.assign({}, sl);
          if (copy.state === 'active') {
            copy.state = 'error';
            copy.detail = 'Server restarted — previous worker was interrupted';
          }
          s.slots[String(k)] = copy;
        });
      }
      s.logs = Array.isArray(saved.logs) ? saved.logs.slice(-120) : [];
      if (saved.fail_reasons && typeof saved.fail_reasons === 'object') s.failReasons = saved.fail_reasons;
      // Orphan workers from a dead server are reaped centrally by
      // server.js:killOrphanEngines() at startup (its worker.py regex matches
      // insta2fa_worker.py). Do not signal from here — a plain data read must
      // never kill a process.
      s.workerPid = 0;
    } catch (e) {}
    return s;
  }

  const st = (global.__insta2fa = global.__insta2fa || loadState());
  if (!st.slots) st.slots = {};
  if (!Array.isArray(st.logs)) st.logs = [];
  if (!st.totals) st.totals = { done: Number(st.stats && st.stats.done) || 0, failed: Number(st.stats && st.stats.failed) || 0 };
  if (!st.failReasons) st.failReasons = {};
  if (!st.workerPid && st.proc) st.workerPid = st.proc.pid;

  const running = () => !!(st.proc && st.proc.exitCode === null);
  const activeCount = () => Object.values(st.slots || {}).filter(s => s && s.state === 'active').length;
  const emit = (o) => ctx.broadcastEvent(Object.assign(
    { pipeline: 'insta2fa', engine: 'insta2fa', route: 'insta2fa' }, o));
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });
  const newSlot = (sid, detail) => ({
    slot_id: String(sid), state: 'active', stage: 'lease',
    detail: detail || 'Waiting for a free TG profile…',
    tg: '', login: '', email: '', updated_at: Date.now(),
  });

  function persistNow() {
    try {
      fs.mkdirSync(DATA_DIR, { recursive: true });
      const payload = {
        version: 1,
        totals: st.totals,
        lastTarget: Math.max(0, Number(st.stats.target) || 0),
        config: st.config || null,
        started_at: st.startedAt || null,
        slots: st.slots || {},
        logs: (st.logs || []).slice(-120),
        fail_reasons: st.failReasons || {},
        worker_pid: (st.proc && st.proc.exitCode === null) ? st.proc.pid : 0,
        updated_at: Date.now(),
      };
      const tmp = STATE_FILE + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(payload));
      fs.renameSync(tmp, STATE_FILE);
    } catch (e) {}
  }
  function persistSoon() {
    if (st._saveTimer) return;
    st._saveTimer = setTimeout(() => { st._saveTimer = null; persistNow(); }, 250);
    if (st._saveTimer && st._saveTimer.unref) { try { st._saveTimer.unref(); } catch (e) {} }
  }

  if (pathname === '/api/insta2fa/proxies' && req.method === 'GET') {
    const prefs = loadProxyPrefs();
    const pool = loadGlobalPoolStats();
    ctx.sendJson(req, res, {
      ok: true,
      enabled: prefs.enabled,
      country: prefs.country,
      count: pool.total,
      usable: pool.usable,
      countries: PROXY_COUNTRIES,
    });
    return true;
  }

  if (pathname === '/api/insta2fa/proxies' && req.method === 'POST') {
    body().then(opts => {
      const saved = saveProxyPrefs(opts || {});
      const pool = loadGlobalPoolStats();
      ctx.sendJson(req, res, {
        ok: true,
        enabled: saved.enabled,
        country: saved.country,
        count: pool.total,
        usable: pool.usable,
        countries: PROXY_COUNTRIES,
      });
    });
    return true;
  }

  if (pathname === '/api/insta2fa/status' && req.method === 'GET') {
    st.stats.active = activeCount();
    st.stats.done = st.totals.done;
    st.stats.failed = st.totals.failed;
    const slots = Object.values(st.slots || {}).sort((a, b) =>
      parseInt(a.slot_id, 10) - parseInt(b.slot_id, 10));
    ctx.sendJson(req, res, {
      running: running(),
      pid: st.proc ? st.proc.pid : null,
      started_at: st.startedAt || null,
      config: st.config || null,
      stats: st.stats,
      slots,
      logs: (st.logs || []).slice(-100),
      fail_reasons: st.failReasons || {},
    });
    return true;
  }

  if (pathname === '/api/insta2fa/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) {
        ctx.sendJson(req, res, { ok: false, error: 'Create Insta 2FA is already running.' }, 400);
        return;
      }
      const parallel = Math.max(1, Math.min(20, parseInt(opts.parallel, 10) || 2));
      const target = Math.max(0, parseInt(opts.target, 10) || 0);
      const headless = opts.headless === true;
      const nordRotate = opts.nord_rotate === true;
      const useProxy = opts.use_proxy === true;
      const keepProxyFull = opts.keep_proxy_full === true;
      const proxyCountry = String(opts.proxy_country || 'DEFAULT').trim().toUpperCase() || 'DEFAULT';
      let accounts = null;
      if (Array.isArray(opts.accounts)) {
        accounts = opts.accounts.map(x => String(x || '').trim()).filter(Boolean);
        accounts = Array.from(new Set(accounts));
        if (!accounts.length) {
          ctx.sendJson(req, res, { ok: false, error: 'Select at least one TG pool account.' }, 400);
          return;
        }
      }
      const args = [
        ctx.resolveScript ? ctx.resolveScript('insta2fa_worker.py') : ROOT_DIR + '/insta2fa_worker.py',
        '--parallel', String(parallel),
        '--target', String(target),
        '--captcha', 'extension',
      ];
      if (accounts) args.push('--accounts', accounts.join(','));
      if (headless) args.push('--headless');
      if (nordRotate) args.push('--nord-rotate');
      if (useProxy) {
        args.push('--use-proxy', '--proxy-country', proxyCountry);
        if (keepProxyFull) args.push('--keep-proxy-full');
      }

      st.startedAt = Date.now();
      st.config = {
        parallel, target, headless, accounts: accounts || [],
        nord_rotate: nordRotate, use_proxy: useProxy, proxy_country: proxyCountry,
        keep_proxy_full: keepProxyFull,
      };
      // Created/Failed are lifetime totals: starting a new run does NOT zero
      // them. The worker reports its own per-run done/failed; applyEvent adds
      // the deltas seen during this run on top of st.totals.
      st.runDone = 0;
      st.runFailed = 0;
      st.stats = { done: st.totals.done, failed: st.totals.failed, active: parallel, target };
      st.logs = [];
      st.slots = {};
      st.failReasons = {};
      st._stderrSeen = Object.create(null);
      for (let i = 0; i < parallel; i++) st.slots[String(700 + i)] = newSlot(700 + i);

      const env = Object.assign({}, process.env, {
        PYTHONUNBUFFERED: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
        META_BROWSER_ENGINE: process.env.META_BROWSER_ENGINE || 'awe',
        INSTA_NATIVE_FOLLOW: '0',
        META_ENABLE_RUNLOG: process.env.META_ENABLE_RUNLOG || '0',
      });
      try {
        st.proc = ctx.spawn(ctx.PYTHON_BIN, args, {
          cwd: ROOT_DIR, detached: process.platform !== 'win32', windowsHide: true, env,
        });
      } catch (e) {
        st.proc = null;
        persistNow();
        ctx.sendJson(req, res, { ok: false, error: 'spawn failed: ' + e.message }, 500);
        return;
      }
      const procRef = st.proc;
      st.workerPid = procRef.pid;
      if (ctx.engineSlots) {
        ctx.engineSlots.insta2fa = { proc: procRef, inFlight: false, config: st.config, runlog: null };
      }
      persistNow();
      emit({ type: 'status', running: true, config: st.config });
      emit({ type: 'insta2fa_slots', running: true, slots: Object.values(st.slots) });

      let buf = '';
      const pushLog = (line) => {
        if (!line) return;
        st.logs.push(line);
        if (st.logs.length > 260) st.logs.shift();
        emit({ type: 'log', message: line });
        persistSoon();
      };

      const applyEvent = (ev) => {
        if (ev.type === 'insta2fa_step') {
          const sid = String(ev.slot_id || '');
          if (sid) {
            const cur = st.slots[sid] || newSlot(sid);
            if (ev.stage === 'error') {
              cur.state = 'error';
              cur.detail = ev.detail || 'Failed';
            } else {
              cur.stage = ev.stage;
              cur.detail = ev.detail || '';
              cur.state = ev.stage === 'done' ? 'done' : 'active';
              if (ev.stage === 'lease' && !ev.tg) {
                cur.tg = ''; cur.login = ''; cur.email = '';
              }
            }
            if (ev.tg) cur.tg = ev.tg;
            if (ev.login) cur.login = ev.login;
            if (ev.email) cur.email = ev.email;
            cur.updated_at = Date.now();
            st.slots[sid] = cur;
            st.stats.active = activeCount();
            if (ev.stage === 'error') {
              const why = String(ev.detail || 'error').slice(0, 180);
              st.failReasons[why] = (Number(st.failReasons[why]) || 0) + 1;
            }
          }
          persistSoon();
          return;
        }
        if (ev.type === 'insta2fa_stats') {
          const sid = String(ev.slot_id || '');
          if (sid) {
            const cur = st.slots[sid] || newSlot(sid);
            if (ev.last_ok) {
              cur.state = 'done'; cur.stage = 'done';
              cur.detail = ev.last_detail || 'Submitted';
            } else if (ev.last_stopped) {
              cur.state = 'error';
              cur.detail = 'Stopped';
            } else if (cur.state === 'active') {
              cur.state = 'error';
              cur.detail = ev.last_detail || 'Failed';
            }
            cur.updated_at = Date.now();
            st.slots[sid] = cur;
          }
          const runDone = Math.max(0, Number(ev.done) || 0);
          const runFailed = Math.max(0, Number(ev.failed) || 0);
          const dd = Math.max(0, runDone - (Number(st.runDone) || 0));
          const df = Math.max(0, runFailed - (Number(st.runFailed) || 0));
          st.totals.done += dd;
          st.totals.failed += df;
          st.runDone = runDone;
          st.runFailed = runFailed;
          st.stats.done = st.totals.done;
          st.stats.failed = st.totals.failed;
          st.stats.target = Number(ev.target) || target;
          st.stats.active = activeCount();
          // Emit lifetime totals so SSE-driven KPI updates match GET /status.
          ev.done = st.stats.done;
          ev.failed = st.stats.failed;
          ev.active = st.stats.active;
          ev.target = st.stats.target;
          persistSoon();
          return;
        }
        if (ev.type === 'insta2fa_status' && ev.running === false) {
          st.stats.active = activeCount();
          persistSoon();
        }
      };

      const onLine = (line) => {
        if (!line) return;
        if (line.indexOf('__EVENT__') === 0) {
          let ev = null;
          try { ev = JSON.parse(line.slice(9)); } catch (e) {}
          if (!ev) return;
          if (ev.type === 'log' && ev.message) {
            st.logs.push(ev.message);
            if (st.logs.length > 260) st.logs.shift();
          }
          applyEvent(ev);
          if (ev.type === 'account_submitted') {
            ctx.broadcastEvent({ type: 'tg_stats', pipeline: 'tg', engine: 'tg' });
          }
          emit(ev);
          return;
        }
        pushLog(line);
      };
      procRef.stdout.on('data', d => {
        buf += d.toString('utf8');
        const parts = buf.split('\n');
        buf = parts.pop();
        parts.forEach(onLine);
      });
      procRef.stderr.on('data', d => {
        const seen = st._stderrSeen || (st._stderrSeen = Object.create(null));
        d.toString('utf8').split(/\r?\n/).forEach(line => {
          const t = line.trim();
          if (!t) return;
          const key = t.slice(0, 240);
          const n = (Number(seen[key]) || 0) + 1;
          seen[key] = n;
          // Telethon can emit a wrong-session-ID error thousands of times when
          // a session is reused in a bad order. Keep the first 3 and every
          // 100th instead of letting one repeated line wipe the run log.
          if (n <= 3 || n % 100 === 0) {
            pushLog('[stderr' + (n > 1 ? ' x' + n : '') + '] ' + t.slice(-480));
          }
        });
      });
      procRef.on('error', e => pushLog('[insta2fa] ' + e.message));
      procRef.on('close', code => {
        if (buf) onLine(buf);
        if (st.proc !== procRef) {
          pushLog(`[insta2fa] previous worker exited code=${code}`);
          return;
        }
        Object.values(st.slots).forEach(s => {
          if (s && s.state === 'active') {
            s.state = 'error';
            s.detail = 'Worker exited before the cycle completed';
          }
        });
        st.stats.active = 0;
        st.proc = null;
        st.workerPid = 0;
        if (ctx.engineSlots && ctx.engineSlots.insta2fa && ctx.engineSlots.insta2fa.proc === procRef) {
          ctx.engineSlots.insta2fa.proc = null;
        }
        const spent = st.startedAt ? Math.round((Date.now() - st.startedAt) / 1000) : null;
        emit({ type: 'status', running: false, exit_code: code, elapsed_s: spent, stats: st.stats });
        pushLog(`[insta2fa] exited code=${code} done=${st.stats.done} failed=${st.stats.failed}`);
        persistNow();
      });

      ctx.sendJson(req, res, {
        ok: true, status: 'SUCCESS', pid: st.proc.pid, config: st.config,
        message: 'Create Insta 2FA started.',
      });
    });
    return true;
  }

  if (pathname === '/api/insta2fa/stop' && req.method === 'POST') {
    body().then(() => {
      try {
        if (running()) {
          const procRef = st.proc;
          ctx.killProcessGroup(procRef, 'SIGTERM');
          setTimeout(() => {
            try {
              if (procRef.exitCode === null && procRef.signalCode === null) {
                ctx.killProcessGroup(procRef, 'SIGKILL');
              }
            } catch (e) {}
          }, 12000);
        }
      } catch (e) {}
      ctx.sendJson(req, res, { ok: true, status: 'SUCCESS', message: 'Create Insta 2FA stop requested.' });
    });
    return true;
  }

  return false;
};
