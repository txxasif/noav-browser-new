// server/emu/miner.js — "Coin Miner" section of the emulator dashboard.
// Plain Redroid containers (no identity spoof/bake), kept apart from the IG
// Creator fleet: every container is named `cm-<name>` and labelled redroid.miner=1.
// Mounted by dash.js under /api/emu/miner/*.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const fleet = require('./fleet');

const PREFIX = fleet.MINER_PREFIX;
const LABEL = fleet.MINER_LABEL;
const PLAIN_IMAGE = 'redroid/redroid:13.0.0-latest';
const NAME_RE = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,30}$/;
const DEFAULT_APK_RE = /coinsta/i;

module.exports = function createMiner(h) {
  const { run, adb, freePort, requireBinder, installFile, scanLibrary, listImages, waitBoot, json, readBody, DATA_ROOT, LIB_DIRS } = h;
  const tasks = new Map();

  const full = name => PREFIX + name;
  const short = name => name.slice(PREFIX.length);
  const num = (v, d, lo, hi) => Math.min(hi, Math.max(lo, parseInt(v, 10) || d));

  async function list() {
    // by label OR by `cm-` name: a container recreated by another tool (fingerprint/spoof)
    // loses the label, and the name is the only thing that still says "miner".
    // `labelled:false` is surfaced so a half-migrated miner is visible instead of
    // silently drifting into the IG fleet (server/emu/fleet.js).
    const byLabel = await run('docker', ['ps', '-a', '--filter', `label=${LABEL}`, '--format', '{{.Names}}']);
    const byName = await run('docker', ['ps', '-a', '--filter', `name=^${PREFIX}`, '--format', '{{.Names}}']);
    const names = [...new Set((byLabel + '\n' + byName).split('\n').filter(Boolean))];
    if (!names.length) return [];
    const insp = JSON.parse(await run('docker', ['inspect', ...names]));
    const devOut = await run('adb', ['devices']).catch(() => '');
    const online = new Set(devOut.split('\n').slice(1).filter(l => /\tdevice$/.test(l)).map(l => l.split('\t')[0]));
    const stats = {};
    try {
      const s = await run('docker', ['stats', '--no-stream', '--format', '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}', ...names], { timeout: 20000 });
      s.split('\n').filter(Boolean).forEach(l => { const [n, cpu, mem] = l.split('|'); stats[n] = { cpu, mem }; });
    } catch {}
    return insp.map(c => {
      const cname = c.Name.replace(/^\//, '');
      const labels = (c.Config && c.Config.Labels) || {};
      const b = (c.HostConfig.PortBindings['5555/tcp'] || [])[0];
      const port = b ? +b.HostPort : null;
      const serial = port ? `localhost:${port}` : null;
      const cmd = c.Config.Cmd || [];
      const dim = k => (cmd.find(a => a.startsWith(`androidboot.redroid_${k}=`)) || '').split('=')[1] || '';
      return {
        name: short(cname), container: cname, image: c.Config.Image, gapps: /gapps/.test(c.Config.Image),
        status: c.State.Status, running: c.State.Running, serial, adb: serial ? online.has(serial) : false,
        display: [dim('width'), dim('height'), dim('dpi')].filter(Boolean).join(' · '),
        stats: stats[cname] || null, task: tasks.get(cname) || null,
        data: (c.Mounts.find(m => m.Destination === '/data') || {}).Source || '',
        // kept for diagnostics only — the IG fleet is already filtered by both keys
        labelled: fleet.hasMinerLabel(labels),
      };
    });
  }
  async function get(name) {
    if (!NAME_RE.test(name)) throw new Error('bad name');
    const inst = (await list()).find(i => i.name === name);
    if (!inst) throw new Error('instance not found');
    return inst;
  }

  async function options() {
    const imgs = await listImages();
    const gapps = imgs.filter(i => i.gapps);
    const apks = (await scanLibrary()).filter(f => f.compatible !== false);
    const binder = await run('lsmod').then(o => /binder_linux/.test(o)).catch(() => false);
    return {
      binder, plain: imgs.some(i => i.ref === PLAIN_IMAGE) ? PLAIN_IMAGE : null,
      gapps: gapps.map(i => i.ref),
      apks: apks.map(f => ({ path: f.path, name: f.name, dir: f.dir, size: f.size, app: f.app || null, version: f.version || null, preferred: DEFAULT_APK_RE.test(f.name) })),
    };
  }

  async function create(b) {
    await requireBinder();
    const name = String(b.name || '').trim();
    if (!NAME_RE.test(name)) throw new Error('name: letters, digits, _ . - only');
    const cname = full(name);
    if ((await list()).some(i => i.name === name)) throw new Error('name already used');
    const opts = await options();
    let image;
    if (b.gapps) {
      image = opts.gapps.find(r => r === b.image) || opts.gapps[0];
      if (!image) throw new Error('no GApps image yet — build one first (IG Creator → Images & GApps)');
    } else {
      image = opts.plain;
      if (!image) throw new Error(`plain image ${PLAIN_IMAGE} not pulled — run: docker pull ${PLAIN_IMAGE}`);
    }
    const w = num(b.width, 720, 240, 4000), hgt = num(b.height, 1280, 320, 4000), dpi = num(b.dpi, 280, 100, 640);
    const port = await freePort({ start: 5555 });
    const dataDir = path.join(DATA_ROOT, cname);
    fs.mkdirSync(dataDir, { recursive: true });
    const args = ['run', '-itd', '--privileged', '--restart', 'unless-stopped', '--name', cname, '--label', LABEL,
      '-v', `${dataDir}:/data`, '-p', `${port}:5555`,
      '--memory', `${num(b.memory, 3072, 512, 32768)}m`, '--cpus', String(num(b.cpus, 2, 1, 32))];
    if (fs.existsSync('/dev/dri')) args.push('--device', '/dev/dri');
    args.push(image, `androidboot.redroid_width=${w}`, `androidboot.redroid_height=${hgt}`,
      `androidboot.redroid_dpi=${dpi}`, 'androidboot.redroid_fps=30');
    await run('docker', args, { timeout: 600000 });
    setTimeout(() => run('adb', ['connect', `localhost:${port}`]).catch(() => {}), 6000);

    let apk = b.apk ? String(b.apk) : '';
    if (apk && !(LIB_DIRS.some(d => path.resolve(apk).startsWith(d + path.sep)) && fs.existsSync(apk))) apk = '';
    postCreate(cname, port, apk);
    return { name, port, image };
  }

  async function postCreate(cname, port, apk) {
    const t = { lines: ['waiting for boot…'], done: false };
    tasks.set(cname, t);
    const serial = `localhost:${port}`;
    try {
      if (!(await waitBoot(serial, 60))) throw new Error('boot timed out');
      t.lines.push('booted');
      if (apk) {
        t.lines.push(`installing ${path.basename(apk)}…`);
        try { await installFile({ serial }, apk); t.lines.push(`✓ ${path.basename(apk)}`); }
        catch (e) { t.lines.push(`✗ ${path.basename(apk)}: ${e.message}`); }
      }
    } catch (e) { t.lines.push('error: ' + e.message); }
    t.done = true;
    setTimeout(() => tasks.delete(cname), 10 * 60 * 1000);
  }

  // returns false when the request isn't a miner route
  async function handle(req, res, url, seg) {
    const m = req.method;
    // seg: ['emu-less path after /api/emu/'] -> ['miner', ...]
    const sub = seg.slice(1);
    if (sub[0] === 'options' && m === 'GET') return json(res, 200, await options());
    if (sub[0] === 'instances' && sub.length === 1) {
      if (m === 'GET') return json(res, 200, await list());
      if (m === 'POST') return json(res, 200, await create(JSON.parse((await readBody(req, 1e6)).toString() || '{}')));
    }
    if (sub[0] === 'instances' && sub.length >= 2) {
      const name = sub[1], act = sub[2];
      if (!NAME_RE.test(name)) return json(res, 400, { error: 'bad name' });
      const cname = full(name);
      if (!act && m === 'DELETE') {
        const inst = await get(name);
        await run('docker', ['rm', '-f', cname]);
        if (inst.serial) await run('adb', ['disconnect', inst.serial]).catch(() => {});
        if (url.searchParams.get('data') === '1' && inst.data.startsWith(DATA_ROOT)) fs.rmSync(inst.data, { recursive: true, force: true });
        return json(res, 200, { ok: true });
      }
      const inst = await get(name);
      if (m === 'POST' && ['start', 'stop', 'restart'].includes(act)) {
        if (act !== 'stop') await requireBinder();
        await run('docker', [act, cname], { timeout: 60000 });
        if (act !== 'stop') setTimeout(() => run('adb', ['connect', inst.serial]).catch(() => {}), 6000);
        return json(res, 200, { ok: true });
      }
      if (m === 'POST' && act === 'scrcpy') {
        spawn('scrcpy', ['-s', inst.serial, '--no-audio', '--window-title', cname], { detached: true, stdio: 'ignore' }).unref();
        return json(res, 200, { ok: true });
      }
      if (m === 'GET' && act === 'screenshot') {
        const png = await adb(inst.serial, ['exec-out', 'screencap', '-p'], { binary: true });
        res.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'no-store' });
        return res.end(png);
      }
      if (m === 'POST' && act === 'install') {
        const file = String(JSON.parse((await readBody(req, 1e6)).toString()).path || '').replace(/^~/, os.homedir());
        if (!LIB_DIRS.some(d => path.resolve(file).startsWith(d + path.sep)) || !fs.existsSync(file)) throw new Error('file not found in the app library');
        return json(res, 200, { ok: true, out: (await installFile(inst, file)).trim() });
      }
      if (m === 'GET' && act === 'apps') {
        const o = await adb(inst.serial, ['shell', 'pm', 'list', 'packages', '-3']);
        return json(res, 200, o.split('\n').map(l => l.replace('package:', '').trim()).filter(Boolean).sort());
      }
      if (m === 'POST' && act === 'launch') {
        const pkg = String(JSON.parse((await readBody(req, 1e6)).toString()).package || '');
        if (!/^[a-zA-Z0-9_.]+$/.test(pkg)) throw new Error('bad package');
        await adb(inst.serial, ['shell', 'monkey', '-p', pkg, '-c', 'android.intent.category.LAUNCHER', '1']);
        return json(res, 200, { ok: true });
      }
    }
    return false;
  }

  return { handle, PREFIX };
};
