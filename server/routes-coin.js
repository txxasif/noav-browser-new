/** Coin Hunter (/api/coin/*) — feeds Instagram Creator v4 accounts into the Coinsta fleet.
 *
 * Spawns `coin_hunter.py` as its own process. The worker owns the ledger
 * (data/coin_hunter.json), the Coinsta DB writes and the app restarts; this route only
 * starts/stops it and reports what it did.
 */
module.exports = function handleCoin(req, res, urlObj, pathname, ctx) {
  if (pathname.indexOf('/api/coin/') !== 0) return false;
  const { fs, spawn } = ctx;
  const path = require('path');
  const ROOT_DIR = ctx.ROOT_DIR;
  const stateFile = path.join(ROOT_DIR, 'data', 'coin_hunter.json');
  const st = (global.__coin = global.__coin || { proc: null, startedAt: 0, log: [] });

  const running = () => !!(st.proc && st.proc.exitCode === null && st.proc.signalCode === null);
  const readState = () => {
    try { return JSON.parse(fs.readFileSync(stateFile, 'utf8')) || {}; } catch (e) { return {}; }
  };
  const body = () => new Promise((resolve) => {
    let b = '';
    req.on('data', c => { b += c; });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch (e) { resolve({}); } });
  });

  // the coin-miner fleet: cm-* containers and the adb port each one exposes
  const devices = () => {
    try {
      const out = require('child_process').execSync(
        'docker ps --filter name=cm- --format "{{.Names}}\\t{{.Ports}}\\t{{.Status}}"',
        { encoding: 'utf8', timeout: 20000 });
      return out.split('\n').filter(Boolean).map(line => {
        const [name, ports, status] = line.split('\t');
        const m = /0\.0\.0\.0:(\d+)->5555/.exec(ports || '');
        return { name, port: m ? m[1] : null, status: status || '', online: !!m };
      }).filter(d => d.port);
    } catch (e) { return []; }
  };

  if (pathname === '/api/coin/status' && req.method === 'GET') {
    const state = readState();
    return ctx.sendJson(req, res, {
      running: running(), started_at: st.startedAt || 0,
      devices: devices(), state,
      assigned: Object.keys(state.assignments || {}).length,
      log: st.log.slice(-120),
    }), true;
  }

  if (pathname === '/api/coin/devices' && req.method === 'GET') {
    return ctx.sendJson(req, res, { devices: devices() }), true;
  }

  if (pathname === '/api/coin/start' && req.method === 'POST') {
    body().then(opts => {
      if (running()) return ctx.sendJson(req, res, { error: 'already running' });
      const ports = Array.isArray(opts.devices) && opts.devices.length
        ? opts.devices.map(String)
        : devices().map(d => d.port);
      if (!ports.length) return ctx.sendJson(req, res, { error: 'no coin-miner devices online' });
      const args = [ctx.resolveScript(path.join(ROOT_DIR, 'coin_hunter.py')),
        '--devices', ports.join(','),
        '--interval', String(Math.max(15, parseInt(opts.interval, 10) || 60))];
      if (opts.once) args.push('--once');
      if (opts.dryRun) args.push('--dry-run');
      st.log = [];
      st.startedAt = Date.now();
      st.proc = spawn(ctx.PYTHON_BIN, args, { cwd: ROOT_DIR, env: process.env });
      const push = (buf) => {
        String(buf).split('\n').filter(Boolean).forEach(l => {
          st.log.push(l);
          if (st.log.length > 400) st.log.shift();
        });
      };
      st.proc.stdout.on('data', push);
      st.proc.stderr.on('data', push);
      st.proc.on('exit', (code, signal) => {
        st.log.push(`[exit] code=${code} signal=${signal}`);
        st.proc = null;
      });
      return ctx.sendJson(req, res, { status: 'SUCCESS', devices: ports });
    });
    return true;
  }

  if (pathname === '/api/coin/stop' && req.method === 'POST') {
    if (st.proc) { try { st.proc.kill('SIGTERM'); } catch (e) {} }
    st.proc = null;
    return ctx.sendJson(req, res, { status: 'SUCCESS' }), true;
  }

  if (pathname === '/api/coin/reset' && req.method === 'POST') {
    try { fs.unlinkSync(stateFile); } catch (e) {}
    return ctx.sendJson(req, res, { status: 'SUCCESS' }), true;
  }

  return false;
};
