// server/emu/dash.js — Redroid dashboard INSIDE Meta Creator (ported verbatim
// logic from the standalone redroid-dashboard; only the HTTP layer changed).
// Mounted at /api/emu/* (see server.js dispatch + setEngine).
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile, spawn } = require('child_process');
const spoof = require('./spoof');
const bake = require('./bake');
const audit = require('./audit');

const ROOT_MC = path.join(__dirname, '..', '..');
const DATA_ROOT = process.env.REDROID_DATA || path.join(os.homedir(), 'redroid-data');
const EMU_DIR = path.join(ROOT_MC, 'data', 'emu');
const TOOLS = path.join(EMU_DIR, 'tools');
const UPLOADS = path.join(EMU_DIR, 'uploads');
const PROFILES = path.join(EMU_DIR, 'profiles');
const LABEL = 'redroid.dashboard=1';
const NAME_RE = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,40}$/;
const GAPPS = { none: [], mindthegapps: ['-mtg'], litegapps: ['-lg'], opengapps: ['-g'] };
const ANDROID_VERSIONS = ['11.0.0', '12.0.0', '13.0.0'];

for (const d of [DATA_ROOT, EMU_DIR, TOOLS, UPLOADS, PROFILES]) {
  try { fs.mkdirSync(d, { recursive: true }); } catch (e) {}
}

const run = (cmd, args, opts = {}) => new Promise((resolve, reject) => {
  execFile(cmd, args, { maxBuffer: 64 * 1024 * 1024, timeout: opts.timeout || 120000, encoding: opts.binary ? 'buffer' : 'utf8' },
    (err, stdout, stderr) => err ? reject(new Error((String(stderr || '').trim() || err.message))) : resolve(stdout));
});
const adb = (serial, args, opts) => run('adb', ['-s', serial, ...args], opts);
const adbShell = (serial, cmd, opts) => adb(serial, ['shell', cmd], opts);

// ---------- spoof profiles (SIM + device realism, injectable anytime) ----------
// Stored at <ROOT>/profiles/<name>.json. BOOT props go on the docker cmdline,
// LIVE props apply via adb in seconds and are re-applied after start/restart.
function profilePath(name) { return path.join(PROFILES, name + '.json'); }
function loadProfile(name) {
  try {
    const p = JSON.parse(fs.readFileSync(profilePath(name), 'utf8'));
    return spoof.normalizeProfile(p);
  } catch { return null; }
}
function saveProfile(name, profile) {
  const p = spoof.normalizeProfile(profile);
  fs.writeFileSync(profilePath(name), JSON.stringify(p, null, 2));
  return p;
}
// ---------- identity registry -------------------------------------------------
// Two emulated devices must never share an IMEI / serial / Android ID / MAC:
// a shared identifier links accounts together even across different profiles.
const IDENT_PATH = path.join(EMU_DIR, 'identities.json');
function loadIdents() {
  try { return JSON.parse(fs.readFileSync(IDENT_PATH, 'utf8')) || {}; } catch { return {}; }
}
function saveIdents(obj) {
  try {
    fs.mkdirSync(path.dirname(IDENT_PATH), { recursive: true });
    fs.writeFileSync(IDENT_PATH, JSON.stringify(obj, null, 2));
  } catch (e) {}
}
function claimIdentity(name, profile) {
  const all = loadIdents();
  const mine = all[name] || {};
  const used = new Set();
  for (const [n, rec] of Object.entries(all)) {
    if (n === name || !rec) continue;
    for (const k of ['imei', 'imei2', 'serialno', 'androidId', 'mac']) {
      if (rec[k]) used.add(String(rec[k]).toLowerCase());
    }
  }
  const ids = profile.ids = profile.ids || {};
  const net = profile.net = profile.net || {};
  const fresh = () => ({
    imei: spoof.randomImei(), imei2: spoof.randomImei(),
    serialno: 'R5C' + spoof.randDigits(7),
    androidId: spoof.randHex(16), mac: spoof.vendorMac(profile),
  });
  const next = Object.assign({}, mine);
  for (const k of ['imei', 'imei2', 'serialno', 'androidId', 'mac']) {
    const cur = String(next[k] || '').toLowerCase();
    if (cur && !used.has(cur)) continue;
    let made = fresh(), guard = 0;
    while (used.has(String(made[k]).toLowerCase()) && guard++ < 25) made = fresh();
    next[k] = made[k];
  }
  ids.imei = next.imei; ids.imei2 = next.imei2;
  ids.serialno = next.serialno; ids.androidId = next.androidId;
  net.mac = next.mac;
  all[name] = next;
  saveIdents(all);
  return profile;
}

async function applySpoofLive(serial, profile) {
  const log = [];
  for (const cmd of spoof.liveCommands(profile)) {
    try {
      await adbShell(serial, cmd, { timeout: 15000 });
      log.push('+ ' + cmd);
    } catch (e) { log.push('! ' + cmd + '  -> ' + e.message.split('\n')[0]); }
  }
  return log;
}
async function verifySpoofLive(serial) {
  const out = {};
  for (const cmd of spoof.verifyCommands()) {
    try { out[cmd] = (await adbShell(serial, cmd, { timeout: 15000 })).trim(); }
    catch (e) { out[cmd] = 'ERR: ' + e.message.split('\n')[0]; }
  }
  return out;
}
async function waitBoot(serial, tries = 40) {
  for (let i = 0; i < tries; i++) {
    await run('adb', ['connect', serial]).catch(() => {});
    const b = await adbShell(serial, 'getprop sys.boot_completed').catch(() => '');
    if ((b || '').trim() === '1') return true;
    await new Promise(r => setTimeout(r, 3000));
  }
  return false;
}
// Shell-safe bind value for `content insert` / `am` extras: single-quoted.
function escBind(v) {
  return "'" + String(v).replace(/'/g, "'\\''").replace(/;/g, '').slice(0, 1000) + "'";
}

// ---------- Device Lab helpers (Genymotion widget parity) ----------

// Locally-administered MACs (bit 1 of the first octet set: 02, 06, 0a, 6e, c6…)
// are an emulator tell. Real devices carry a vendor OUI.
function isLocalMac(mac) {
  const first = String(mac || '').split(':')[0];
  const n = parseInt(first, 16);
  return !isFinite(n) || (n & 0x02) !== 0;
}

function randMac() {
  const b = () => Math.floor(Math.random() * 256).toString(16).padStart(2, '0');
  return `02:${b()}:${b()}:${b()}:${b()}:${b()}`; // locally-administered unicast
}
function inspectMac(insp) {
  try {
    const nets = (insp.NetworkSettings && insp.NetworkSettings.Networks) || {};
    for (const n of Object.values(nets)) if (n && n.MacAddress) return n.MacAddress;
  } catch {}
  return null;
}
async function dockerRunWithMacFallback(baseArgs, mac) {
  try {
    const i = baseArgs.indexOf('__MAC__');
    const args = [...baseArgs];
    if (i >= 0) args.splice(i, 1, '--mac-address', mac);
    await run('docker', args, { timeout: 60000 * 10 });
    return mac;
  } catch (e) {
    if (!/mac-address/i.test(e.message)) throw e;
    const args = baseArgs.filter(a => a !== '__MAC__');
    await run('docker', args, { timeout: 60000 * 10 });
    return null;
  }
}
function parseKVs(text) {
  const o = {};
  for (const l of String(text || '').split('\n')) {
    const m = l.match(/^\s*([A-Za-z0-9_.\-]+):\s*(.*?)\s*$/);
    if (m) o[m[1]] = m[2];
  }
  return o;
}
async function getCaps(serial) {
  const [featRaw, fp, tags, type, sec, dbg, kern, who, mode, air, lvl, gmsPath, vendPath, gmsDump] = await Promise.all([
    adbShell(serial, 'pm list features', { timeout: 20000 }).catch(() => ''),
    adbShell(serial, 'getprop ro.build.fingerprint', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'getprop ro.build.tags', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'getprop ro.build.type', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'getprop ro.secure', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'getprop ro.debuggable', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'uname -r', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'whoami', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'settings get secure location_mode', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'settings get global airplane_mode_on', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'dumpsys battery', { timeout: 15000 }).catch(() => ''),
    adbShell(serial, 'pm path com.google.android.gms', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'pm path com.android.vending', { timeout: 10000 }).catch(() => ''),
    adbShell(serial, 'dumpsys package com.google.android.gms', { timeout: 15000 }).catch(() => ''),
  ]);
  const gmsVer = (gmsDump.match(/versionName=([^\s]+)/) || [])[1] || null;
  const feats = {};
  for (const l of featRaw.split('\n')) {
    const m = l.trim().match(/^feature:(.+?)(=|$)/);
    if (m) feats[m[1]] = true;
  }
  const bat = parseKVs(lvl);
  const has = f => (f in feats);
  return {
    features: {
      camera: has('android.hardware.camera'), cameraFront: has('android.hardware.camera.front'),
      gps: has('android.hardware.location.gps'), wifi: has('android.hardware.wifi'),
      bluetooth: has('android.hardware.bluetooth'), fingerprint: has('android.hardware.fingerprint'),
      nfc: has('android.hardware.nfc'), accelerometer: has('android.hardware.sensor.accelerometer'),
      gyroscope: has('android.hardware.sensor.gyroscope'), microphone: has('android.hardware.microphone'),
    },
    build: { fingerprint: fp.trim(), tags: tags.trim(), type: type.trim(), secure: sec.trim(), debuggable: dbg.trim() },
    root: { whoami: who.trim(), adbdRoot: who.trim() === 'root' },
    kernel: kern.trim(), // host kernel leak is expected on Redroid (containers share it)
    locationMode: mode.trim(), airplane: air.trim(),
    battery: { level: bat.level, status: bat.status },
    gms: { installed: /package:/.test(gmsPath), version: gmsVer, playStore: /package:/.test(vendPath) },
    flags: {
      testKeys: /test-keys/.test(fp), userdebug: type.trim() !== 'user',
      noCamera: !has('android.hardware.camera'), noBiometrics: !has('android.hardware.fingerprint'),
    },
  };
}
async function applyGeoStep(serial, lat, lon) {
  const applied = [];
  try { await adbShell(serial, 'settings put secure location_mode 3', { timeout: 15000 }); applied.push('location_mode=3'); }
  catch (e) { applied.push('!location_mode'); }
  try {
    await adbShell(serial, `am start -a android.intent.action.VIEW -d 'geo:${lat},${lon}?q=lab-point'`, { timeout: 15000 });
    applied.push('geo-intent');
  } catch { applied.push('!geo-intent'); }
  return applied;
}
// ---------- Humanize pack: contacts / call log / gallery / downloads ----------
const HU_FIRST = ['Ayesha','Rahim','Karim','Fatima','Hasan','Nusrat','Tanvir','Mim','Arif','Shila','Rakib','Lima'];
const HU_LAST = ['Ahmed','Khan','Rahman','Uddin','Chowdhury','Islam','Hossain','Begum','Ali','Sarker','Das','Miah'];
function huPick(a) { return a[Math.floor(Math.random() * a.length)]; }
function mulberry(seed) {
  let t = seed >>> 0;
  return function () {
    t += 0x6D2B79F5;
    let z = Math.imul(t ^ (t >>> 15), t | 1);
    z ^= z + Math.imul(z ^ (z >>> 7), z | 61);
    return ((z ^ (z >>> 14)) >>> 0) / 4294967296;
  };
}
function makeBMP(w, h, seed) {
  const rnd = mulberry(seed);
  const r0 = Math.floor(rnd() * 256), g0 = Math.floor(rnd() * 256), b0 = Math.floor(rnd() * 256);
  const r1 = Math.floor(rnd() * 256), g1 = Math.floor(rnd() * 256), b1 = Math.floor(rnd() * 256);
  const rowPad = (4 - ((w * 3) % 4)) % 4;
  const px = Buffer.alloc((w * 3 + rowPad) * h);
  for (let y = 0; y < h; y++) {
    const t = y / (h - 1);
    for (let x = 0; x < w; x++) {
      const n = (rnd() - 0.5) * 36;
      const o = (h - 1 - y) * (w * 3 + rowPad) + x * 3;
      px[o] = Math.max(0, Math.min(255, b0 + (b1 - b0) * t + (x / w) * 20 + n));
      px[o + 1] = Math.max(0, Math.min(255, g0 + (g1 - g0) * t + n));
      px[o + 2] = Math.max(0, Math.min(255, r0 + (r1 - r0) * t - (x / w) * 20 + n));
    }
  }
  const head = Buffer.alloc(54);
  head.write('BM', 0); head.writeUInt32LE(54 + px.length, 2); head.writeUInt32LE(54, 10);
  head.writeUInt32LE(40, 14); head.writeInt32LE(w, 18); head.writeInt32LE(h, 22);
  head.writeUInt16LE(1, 26); head.writeUInt16LE(24, 28); head.writeUInt32LE(px.length, 34);
  return Buffer.concat([head, px]);
}
function countRows(out) {
  return String(out || '').split('\n').filter(l => l.startsWith('Row:')).length;
}
async function humanizeCounts(serial) {
  const [c, l, p] = await Promise.all([
    adbShell(serial, 'content query --uri content://com.android.contacts/contacts --projection _id', { timeout: 20000 }).catch(() => ''),
    adbShell(serial, 'content query --uri content://call_log/calls --projection _id', { timeout: 20000 }).catch(() => ''),
    adbShell(serial, 'ls /sdcard/DCIM/Camera', { timeout: 15000 }).catch(() => ''),
  ]);
  return { contacts: countRows(c), calls: countRows(l),
    photos: String(p || '').split('\n').map(x => x.trim()).filter(x => /\.(bmp|jpg|jpeg|png)$/i.test(x)).length };
}
async function detectMockApps(serial) {
  const out = await adbShell(serial, 'pm list packages', { timeout: 20000 }).catch(() => '');
  return out.split('\n').map(l => l.replace('package:', '').trim()).filter(p =>
    /fakegps|fake[-_]?gps|mock.*(gps|location)|(gps|location).*(fake|mock|spoof)/i.test(p));
}

// ---------- docker helpers ----------
async function listInstances() {
  const out = await run('docker', ['ps', '-a', '--format', '{{.Names}}|{{.Image}}']);
  // accept derived identity images (redroid-id:<model>-<hash>) as instances too
  // instances come from stock redroid, dashboard-baked (redroid-id:) and
  // pipeline-baked (meta-ig-android:) images alike
  // cm-* containers belong to the Coin Miner section (miner.js), not the IG fleet
  const names = out.split('\n').filter(l => /\|(?:redroid\/|redroid-id:|meta-ig-android:)/.test(l)).map(l => l.split('|')[0]).filter(n => !n.startsWith('cm-'));
  if (!names.length) return [];
  const insp = JSON.parse(await run('docker', ['inspect', ...names]));
  const devOut = await run('adb', ['devices']).catch(() => '');
  const online = new Set(devOut.split('\n').slice(1).filter(l => /\tdevice$/.test(l)).map(l => l.split('\t')[0]));
  let stats = {};
  try {
    const s = await run('docker', ['stats', '--no-stream', '--format', '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}', ...names], { timeout: 20000 });
    s.split('\n').filter(Boolean).forEach(l => { const [n, cpu, mem] = l.split('|'); stats[n] = { cpu, mem }; });
  } catch {}
  return insp.map(c => {
    const name = c.Name.replace(/^\//, '');
    const binding = (c.HostConfig.PortBindings['5555/tcp'] || [])[0];
    const port = binding ? +binding.HostPort : null;
    const serial = port ? `localhost:${port}` : null;
    return {
      name, port, serial, image: c.Config.Image, status: c.State.Status, running: c.State.Running,
      adb: serial ? online.has(serial) : false, created: c.Created,
      args: c.Config.Cmd || [], data: (c.Mounts.find(m => m.Destination === '/data') || {}).Source || '',
      stats: stats[name] || null, task: tasks.get(name) || null,
    };
  });
}
async function getInstance(name) {
  if (!NAME_RE.test(name)) throw new Error('bad name');
  const inst = (await listInstances()).find(i => i.name === name);
  if (!inst) throw new Error('instance not found');
  return inst;
}
async function freePort() {
  const used = new Set();
  const out = await run('docker', ['ps', '-a', '--format', '{{.Ports}}']);
  for (const m of out.matchAll(/:(\d+)->/g)) used.add(+m[1]);
  for (let p = 5555; p < 5700; p++) if (!used.has(p)) return p;
  throw new Error('no free port');
}
async function listImages() {
  const out = await run('docker', ['images', 'redroid/redroid', '--format', '{{.Repository}}:{{.Tag}}|{{.Size}}']);
  return out.split('\n').filter(Boolean).map(l => {
    const [ref, size] = l.split('|');
    return { ref, size, gapps: /gapps/.test(ref) };
  });
}

// Redroid can't boot without binder: the container crash-loops (restart policy)
// and ADB never comes up. Fail fast with the exact fix instead.
async function requireBinder() {
  const ok = await run('lsmod').then(o => /binder_linux/.test(o)).catch(() => true);
  if (!ok) throw new Error('binder_linux not loaded — run: sudo modprobe binder_linux devices=binder,hwbinder,vndbinder');
}

async function createInstance(b) {
  await requireBinder();
  const name = String(b.name || '');
  if (!NAME_RE.test(name)) throw new Error('name: letters, digits, _ . - only');
  if ((await listInstances()).some(i => i.name === name)) throw new Error('name already used');
  let image = String(b.image || 'redroid/redroid:13.0.0-latest');
  if (!/^[a-zA-Z0-9._\/:-]+$/.test(image)) throw new Error('bad image');
  const num = (v, d, lo, hi) => Math.min(hi, Math.max(lo, parseInt(v, 10) || d));
  let w = num(b.width, 720, 240, 4000), h = num(b.height, 1280, 320, 4000);
  let dpi = num(b.dpi, 280, 100, 640);
  const fps = num(b.fps, 30, 10, 120);
  // A spoofed device whose screen doesn't match the model is an instant tell
  // (Redmi Note 10 = 1080x2400@409, not 720x1280@280): the preset wins.
  try {
    const want = (b.spoof && b.spoof.build) || {};
    const preset = (spoof.DEVICES || []).find(d => d.model === want.model || d.device === want.device);
    if (preset && preset.width) { w = preset.width; h = preset.height; dpi = preset.dpi; }
  } catch (e) {}
  const port = b.port ? num(b.port, 0, 1024, 65535) : await freePort();
  const dataDir = path.join(DATA_ROOT, name);
  fs.mkdirSync(dataDir, { recursive: true });
  const args = ['run', '-itd', '--privileged', '--restart', 'unless-stopped', '--name', name, '--label', LABEL,
    '-v', `${dataDir}:/data`, '-p', `${port}:5555`, '__MAC__'];
  // Real GPU when the host exposes one: without it browsers report
  // llvmpipe/SwiftShader, one of the loudest emulator tells.
  if (fs.existsSync('/dev/dri')) args.push('--device', '/dev/dri');
  args.push('--memory', `${num(b.memory, 4096, 512, 32768)}m`);
  args.push('--cpus', String(num(b.cpus, 4, 1, 32)));
  // Vendor-OUI MAC: 02:xx (locally administered) is itself an emulator tell.
  let mac = (b.spoof && b.spoof.net && b.spoof.net.mac) || spoof.vendorMac(b.spoof || null);
  if (isLocalMac(mac) || !/^[0-9a-f]{2}(:[0-9a-fA-F]{2}){5}$/i.test(mac)) mac = spoof.vendorMac(b.spoof || null);
  // --- spoof: resolve the identity BEFORE the image is chosen. -----------------
  // A new instance gets a device identity by default (a stock Redroid container
  // reports `redroid_x86_64-userdebug … test-keys`, which nothing else in this
  // file can fix), and `bake` derives an image carrying the props the kernel
  // cmdline physically cannot express. Opt out with `spoof:false` / `bake:false`.
  let profile = null;
  if (b.spoof !== false) {
    profile = (b.spoof && typeof b.spoof === 'object')
      ? spoof.normalizeProfile({ ...b.spoof, net: { ...((b.spoof || {}).net || {}), mac } })
      : spoof.normalizeProfile({ ...spoof.profileFor(name), net: { ...(spoof.profileFor(name).net || {}), mac } });
    const errs = spoof.validateProfile(profile);
    if (errs.length) throw new Error('spoof: ' + errs[0]);
    claimIdentity(name, profile);
    saveProfile(name, profile);
    if (b.bake !== false && b.bake !== '0') {
      const baked = await bake.bakeIdentityImage(image, profile, m => console.log('[bake] ' + m));
      image = baked.image;
    }
  }
  args.push(image,
    `androidboot.redroid_width=${w}`, `androidboot.redroid_height=${h}`,
    `androidboot.redroid_dpi=${dpi}`, `androidboot.redroid_fps=${fps}`);
  if (b.gpuHost) args.push('androidboot.redroid_gpu_mode=host');
  if (profile) for (const a of spoof.bootArgs(profile)) args.push(a);
  await dockerRunWithMacFallback(args, mac);
  setTimeout(() => run('adb', ['connect', `localhost:${port}`]).catch(() => {}), 6000);
  const apps = (Array.isArray(b.apps) ? b.apps : []).map(p => String(p)).filter(p => LIB_DIRS.some(d => path.resolve(p).startsWith(d + path.sep)) && fs.existsSync(p));
  // Apply LIVE spoof props after boot (no recreate needed on later edits).
  if (apps.length || profile) postCreate(name, port, apps, profile);
  else if (profile) setTimeout(async () => {
    const serial = `localhost:${port}`;
    if (await waitBoot(serial, 40)) await applySpoofLive(serial, profile).catch(() => {});
  }, 8000);
  return { name, port };
}

// ---------- apps ----------
async function installFile(inst, file) {
  const ext = path.extname(file).toLowerCase();
  if (ext === '.apk') return adb(inst.serial, ['install', '-r', '-g', file], { timeout: 300000 });
  if (['.apkm', '.xapk', '.apks', '.zip'].includes(ext)) {
    const tmp = fs.mkdtempSync(path.join(UPLOADS, 'x-'));
    try {
      await run('unzip', ['-oq', file, '-d', tmp]);
      const apks = fs.readdirSync(tmp).filter(f => f.endsWith('.apk')).map(f => path.join(tmp, f));
      if (!apks.length) throw new Error('no .apk inside bundle');
      return await adb(inst.serial, ['install-multiple', '-r', '-g', ...apks], { timeout: 300000 });
    } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
  }
  throw new Error('unsupported file type: ' + ext);
}
const checkPkg = p => { if (!/^[a-zA-Z0-9_.]+$/.test(p || '')) throw new Error('bad package'); return p; };

// ---------- app library (Downloads + ~/redroid-apps) ----------
const LIB_DIRS = [path.join(os.homedir(), 'Downloads'), path.join(os.homedir(), 'redroid-apps')];
const APP_EXT = new Set(['.apk', '.apkm', '.xapk', '.apks']);
async function scanLibrary() {
  const files = [];
  for (const dir of LIB_DIRS) {
    let names = [];
    try { names = fs.readdirSync(dir); } catch { continue; }
    for (const n of names) {
      if (!APP_EXT.has(path.extname(n).toLowerCase())) continue;
      const full = path.join(dir, n);
      let st; try { st = fs.statSync(full); } catch { continue; }
      if (!st.isFile()) continue;
      files.push({ path: full, name: n, dir: dir.replace(os.homedir(), '~'), size: st.size, mtime: st.mtimeMs });
    }
  }
  files.sort((a, b) => b.mtime - a.mtime);
  const top = files.slice(0, 40);
  await Promise.all(top.map(async f => {
    if (!/\.(apkm|xapk|apks)$/i.test(f.name)) return;
    try {
      const info = JSON.parse(await run('unzip', ['-p', f.path, f.name.endsWith('.xapk') ? 'manifest.json' : 'info.json'], { timeout: 15000 }));
      f.app = info.app_name || info.name; f.version = info.release_version || info.version_name;
      f.pname = info.pname || info.package_name; f.arches = info.arches || info.abis || null;
      f.versionCode = info.versioncode;
    } catch {}
    if (f.arches) f.compatible = f.arches.some(a => a === 'x86_64' || a === 'universal');
  }));
  return top;
}
// post-create tasks: wait for boot, apply LIVE spoof props, then install chosen files
const tasks = new Map();
const recs = new Map();   // name -> { proc, remote, started, limit }
const routes = new Map(); // name -> { timer, points, idx, intervalMs, loop, active }
async function postCreate(name, port, apps, profile) {
  const t = { lines: ['waiting for boot…'], done: false };
  tasks.set(name, t);
  const serial = `localhost:${port}`;
  try {
    for (let i = 0; i < 60; i++) {
      await run('adb', ['connect', serial]).catch(() => {});
      const b = await adb(serial, ['shell', 'getprop', 'sys.boot_completed']).catch(() => '');
      if (b.trim() === '1') break;
      await new Promise(r => setTimeout(r, 3000));
    }
    const prof = profile || loadProfile(name);
    if (prof) {
      t.lines.push('applying SIM/device props…');
      const log = await applySpoofLive(serial, prof);
      const fails = log.filter(l => l.startsWith('!')).length;
      t.lines.push(fails ? `spoof applied with ${fails} warnings` : 'spoof applied');
    }
    for (const f of apps) {
      t.lines.push(`installing ${path.basename(f)}…`);
      try { await installFile({ serial }, f); t.lines.push(`✓ ${path.basename(f)}`); }
      catch (e) { t.lines.push(`✗ ${path.basename(f)}: ${e.message}`); }
    }
  } catch (e) { t.lines.push('error: ' + e.message); }
  t.done = true;
  setTimeout(() => tasks.delete(name), 10 * 60 * 1000);
}

// ---------- GApps image build jobs ----------
const jobs = new Map();
function startBuild({ gapps, android, ndk, magisk }) {
  if (!GAPPS[gapps] || gapps === 'none') throw new Error('pick a gapps flavour');
  if (!ANDROID_VERSIONS.includes(android)) throw new Error('bad android version');
  const id = String(Date.now());
  const job = { id, log: '', done: false, ok: null, started: Date.now(), desc: `${android} + ${gapps}${ndk ? ' + ndk' : ''}${magisk ? ' + magisk' : ''}` };
  jobs.set(id, job);
  const repo = path.join(TOOLS, 'redroid-script');
  const flags = [...GAPPS[gapps], ...(ndk ? ['-n'] : []), ...(magisk ? ['-m'] : [])].join(' ');
  const script = [
    'set -e',
    `mkdir -p "${TOOLS}"`,
    `[ -d "${repo}/.git" ] || git clone https://github.com/ayasa520/redroid-script.git "${repo}"`,
    `cd "${repo}"`,
    '[ -d v ] || python3 -m venv v',
    'v/bin/pip install -q -r requirements.txt',
    `v/bin/python redroid.py -a ${android} ${flags}`,
  ].join('\n');
  const p = spawn('bash', ['-c', script], { cwd: EMU_DIR });
  const add = d => { job.log = (job.log + d).slice(-60000); };
  p.stdout.on('data', add); p.stderr.on('data', add);
  p.on('close', code => { job.done = true; job.ok = code === 0; add(`\n[exit ${code}]\n`); });
  return job;
}

const json = (res, code, obj) => { res.writeHead(code, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(obj)); };
const readBody = (req, limit = 16e9) => new Promise((resolve, reject) => {
  const chunks = []; let n = 0;
  req.on('data', c => { n += c.length; if (n > limit) { reject(new Error('too large')); req.destroy(); } else chunks.push(c); });
  req.on('end', () => resolve(Buffer.concat(chunks)));
  req.on('error', reject);
});

const miner = require('./miner')({ run, adb, freePort, requireBinder, installFile, scanLibrary, listImages, waitBoot, json, readBody, DATA_ROOT, LIB_DIRS });

module.exports = function handleEmu(req, res, urlObj, pathname, ctx) {
  if (!pathname.startsWith('/api/emu/')) return false;
  (async () => {
    try {
      const url = urlObj;
      const p = '/api' + pathname.replace(/^\/api\/emu/, '');
    const seg = p.split('/').filter(Boolean).slice(1); // after "api"
    const m = req.method;

    if (seg[0] === 'miner') { const r = await miner.handle(req, res, url, seg); if (r !== false) return r; }
    if (seg[0] === 'instances' && seg.length === 1) {
      if (m === 'GET') return json(res, 200, await listInstances());
      if (m === 'POST') return json(res, 200, await createInstance(JSON.parse((await readBody(req, 1e6)).toString() || '{}')));
    }
    if (seg[0] === 'library' && m === 'GET') return json(res, 200, await scanLibrary());
    if (seg[0] === 'images' && m === 'GET') return json(res, 200, await listImages());
    if (seg[0] === 'system' && m === 'GET') {
      const binder = await run('lsmod').then(o => /binder_linux/.test(o)).catch(() => false);
      const tools = {};
      for (const t of ['docker', 'adb', 'scrcpy', 'unzip', 'lzip', 'git']) tools[t] = await run('which', [t]).then(() => true).catch(() => false);
      return json(res, 200, { binder, tools, dataRoot: DATA_ROOT, mem: [os.totalmem(), os.freemem()], cpus: os.cpus().length, gapps: Object.keys(GAPPS), android: ANDROID_VERSIONS });
    }
    if (seg[0] === 'build') {
      if (m === 'POST') return json(res, 200, startBuild(JSON.parse((await readBody(req, 1e6)).toString() || '{}')));
      if (m === 'GET') return json(res, 200, [...jobs.values()].reverse());
    }
    if (seg[0] === 'spoof' && seg[1] === 'presets' && m === 'GET') {
      return json(res, 200, { presets: spoof.PRESETS, devices: spoof.DEVICES, defaults: spoof.defaultProfile() });
    }
    if (seg[0] === 'bake-all' && m === 'POST') {
      // Migrate the whole stopped fleet to baked identity images without
      // booting anything: stock images carry `redroid_x86_64-userdebug …
      // test-keys`, which the cmdline can never fix.
      const body = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
      const force = body.force === true || body.force === '1';
      const list = await listInstances();
      // stock images always qualify; `force` also re-rolls baked ones so a fleet
      // of identical models can be diversified (except r1, kept as reference).
      const only = body.name ? String(body.name) : '';
      const todo = list.filter(i => !i.running && (!only || i.name === only) &&
        (force ? i.name !== 'r1' : /^redroid\/redroid:/.test(i.image)));
      const done = [], skipped = [];
      for (const i of todo) {
        try {
          // Preset wins for the build identity (a stock container had no real
          // identity to preserve); a stored profile keeps its SIM/ids/locale.
          const pick = spoof.profileFor(i.name);
          const stored = loadProfile(i.name);
          const profile = spoof.normalizeProfile(stored
            ? { ...stored, build: { ...stored.build, ...pick.build } }
            : pick);
          claimIdentity(i.name, profile);
          // The ledger may hand back an existing serial; re-shape it for the
          // (possibly new) brand AFTER the claim — a Pixel reporting a Samsung
          // R5C… serial is a free tell.
          let h = 0;
          for (const ch of String(i.name)) h = (h * 31 + ch.charCodeAt(0)) | 0;
          profile.ids.serialno = spoof.serialFor(profile.build.brand, h);
          saveProfile(i.name, profile);
          const baked = await bake.bakeIdentityImage(i.image, profile, m => console.log(`[bake] ${i.name}: ${m}`));
          const insp = JSON.parse(await run('docker', ['inspect', i.name]))[0];
          const port = i.port;
          const dataSrc = (insp.Mounts.find(x => x.Destination === '/data') || {}).Source || i.data;
          const keep = (insp.Config.Cmd || []).filter(a => /redroid_(width|height|dpi|fps|gpu_mode)/.test(a));
          const mem = insp.HostConfig.Memory, cpus = insp.HostConfig.NanoCpus;
          let mac = profile.net.mac || inspectMac(insp) || spoof.vendorMac(profile);
          if (isLocalMac(mac)) mac = spoof.vendorMac(profile);
          profile.net.mac = mac;
          saveProfile(i.name, profile);
          const args = ['create', '--privileged', '--restart', 'unless-stopped', '--name', i.name,
            '--label', LABEL, '-v', `${dataSrc}:/data`, '-p', `${port}:5555`, '--mac-address', mac];
          if (mem > 0) args.push('--memory', `${Math.round(mem / 1048576)}m`);
          if (cpus > 0) args.push('--cpus', String(Math.round(cpus / 1e9)));
          args.push(baked.image, ...keep);
          for (const a of spoof.bootArgs(profile)) if (!keep.includes(a)) args.push(a);
          await run('docker', ['rm', '-f', i.name], { timeout: 60000 });
          try {
            await run('docker', args, { timeout: 300000 });
          } catch (e) {
            console.log('[bake-all] failed argv=' + JSON.stringify(args));
            throw e;
          }
          done.push({ name: i.name, image: baked.image, model: profile.build.model });
        } catch (e) {
          skipped.push({ name: i.name, error: e.message.slice(0, 160) });
        }
      }
      return json(res, 200, { ok: true, migrated: done.length, done, skipped, note: 'Containers redefined, not started.' });
    }
    if (seg[0] === 'instances' && seg.length >= 2) {
      const name = seg[1], act = seg[2];
      if (!NAME_RE.test(name)) return json(res, 400, { error: 'bad name' });
      if (!act && m === 'DELETE') {
        const inst = await getInstance(name);
        await run('docker', ['rm', '-f', name]);
        if (inst.serial) await run('adb', ['disconnect', inst.serial]).catch(() => {});
        if (url.searchParams.get('data') === '1' && inst.data.startsWith(DATA_ROOT)) fs.rmSync(inst.data, { recursive: true, force: true });
        return json(res, 200, { ok: true });
      }
      const inst = await getInstance(name);
      if (m === 'POST' && ['start', 'stop', 'restart'].includes(act)) {
        if (act !== 'stop') await requireBinder();
        await run('docker', [act, name], { timeout: 60000 });
        if (act !== 'stop') {
          setTimeout(() => run('adb', ['connect', inst.serial]).catch(() => {}), 6000);
          // Re-apply LIVE spoof props after every (re)start — boot wipes setprops.
          const prof = loadProfile(name);
          if (prof && act !== 'stop') setTimeout(async () => {
            if (await waitBoot(inst.serial, 40)) await applySpoofLive(inst.serial, prof).catch(() => {});
          }, 12000);
        }
        return json(res, 200, { ok: true });
      }
      if (m === 'POST' && act === 'connect') { await run('adb', ['connect', inst.serial]); return json(res, 200, { ok: true }); }
      if (m === 'POST' && act === 'scrcpy') {
        const args = ['-s', inst.serial, '--no-audio', '--window-title', name];
        spawn('scrcpy', args, { detached: true, stdio: 'ignore' }).unref();
        return json(res, 200, { ok: true });
      }
      if (m === 'GET' && act === 'screenshot') {
        const png = await adb(inst.serial, ['exec-out', 'screencap', '-p'], { binary: true });
        res.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'no-store' });
        return res.end(png);
      }
      if (m === 'GET' && act === 'apps') {
        const o = await adb(inst.serial, ['shell', 'pm', 'list', 'packages', '-3']);
        return json(res, 200, o.split('\n').map(l => l.replace('package:', '').trim()).filter(Boolean).sort());
      }
      if (m === 'POST' && act === 'install') {
        const q = url.searchParams.get('filename');
        let file;
        if (q) { // raw upload
          file = path.join(UPLOADS, Date.now() + '-' + path.basename(q).replace(/[^\w.-]/g, '_'));
          fs.writeFileSync(file, await readBody(req));
        } else {
          file = String(JSON.parse((await readBody(req, 1e6)).toString()).path || '').replace(/^~/, os.homedir());
          if (!fs.existsSync(file)) throw new Error('file not found');
        }
        try { return json(res, 200, { ok: true, out: (await installFile(inst, file)).trim() }); }
        finally { if (q) fs.rm(file, { force: true }, () => {}); }
      }
      if (m === 'POST' && act === 'app') {
        const b = JSON.parse((await readBody(req, 1e6)).toString());
        const pkg = checkPkg(b.package);
        if (b.action === 'launch') await adb(inst.serial, ['shell', 'monkey', '-p', pkg, '-c', 'android.intent.category.LAUNCHER', '1']);
        else if (b.action === 'stop') await adb(inst.serial, ['shell', 'am', 'force-stop', pkg]);
        else if (b.action === 'clear') await adb(inst.serial, ['shell', 'pm', 'clear', pkg]);
        else if (b.action === 'uninstall') await adb(inst.serial, ['uninstall', pkg]);
        else throw new Error('bad action');
        return json(res, 200, { ok: true });
      }
      if (m === 'POST' && act === 'input') {
        const b = JSON.parse((await readBody(req, 1e6)).toString());
        const keys = { home: 'KEYCODE_HOME', back: 'KEYCODE_BACK', recents: 'KEYCODE_APP_SWITCH', power: 'KEYCODE_POWER' };
        if (!keys[b.key]) throw new Error('bad key');
        await adb(inst.serial, ['shell', 'input', 'keyevent', keys[b.key]]);
        return json(res, 200, { ok: true });
      }
      if (m === 'GET' && act === 'logs') {
        const o = await run('docker', ['logs', '--tail', '80', name]).catch(e => e.message);
        return json(res, 200, { log: o });
      }
      // ----- SIM + device realism (Genymotion parity, injectable anytime) -----
      if (m === 'GET' && act === 'spoof') {
        const stored = loadProfile(name) || spoof.defaultProfile();
        let live = null;
        if (inst.running && inst.adb) live = await verifySpoofLive(inst.serial).catch(e => ({ error: e.message }));
        const bootWant = spoof.bootArgs(stored);
        const cmd = (inst.args || []).join(' ');
        const bootPending = bootWant.filter(a => !cmd.includes(a));
        return json(res, 200, {
          profile: stored, live, bootPending,
          score: spoof.identityScore(stored),
          mismatches: spoof.validateConsistency(stored).concat(spoof.bootWarnings(stored)),
          doctor: spoof.doctor(stored),
          bootOnly: ['ids.imei', 'ids.imei2', 'ids.serialno', 'build.*'],
        });
      }
      if (m === 'GET' && act === 'identity') {
        // Live truth, not the stored profile: this is what an SDK would read.
        if (!(inst.running && inst.adb)) return json(res, 200, { error: 'instance not running/connected' });
        const stored = loadProfile(name) || spoof.defaultProfile();
        const report = await audit.liveAudit(adbShell, inst.serial, stored);
        report.container = { name, image: inst.image, bootArgs: (inst.args || []).length };
        return json(res, 200, report);
      }
      if (m === 'POST' && act === 'spoof') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const profile = spoof.normalizeProfile(b.profile || b);
        const errs = spoof.validateProfile(profile);
        if (errs.length) throw new Error(errs[0]);
        saveProfile(name, profile);
        let log = [];
        if (inst.running && inst.adb && b.applyLive !== false) {
          await run('adb', ['connect', inst.serial]).catch(() => {});
          log = await applySpoofLive(inst.serial, profile);
        }
        const bootWant = spoof.bootArgs(profile);
        const cmd = (inst.args || []).join(' ');
        const bootPending = bootWant.filter(a => !cmd.includes(a));
        return json(res, 200, { ok: true, log, bootPending, note: bootPending.length ? 'IMEI/build/serial need Recreate to take effect (LIVE props already applied).' : 'All LIVE props applied.' });
      }
      if (m === 'POST' && act === 'spoof-randomize') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const cur = loadProfile(name) || spoof.defaultProfile();
        if (b.sim !== false) {
          cur.sim.msin = spoof.randomMsin(cur.sim.mnc);
          cur.sim.imsi = cur.sim.mcc + cur.sim.mnc + cur.sim.msin;
          cur.sim.iccid = spoof.randomIccid();
          cur.sim.phone = spoof.randomPhone(cur.sim.iso);
        }
        if (b.ids !== false) {
          cur.ids.imei = spoof.randomImei();
          cur.ids.imei2 = spoof.randomImei();
          cur.ids.androidId = spoof.randHex(16);
          cur.ids.serialno = 'R5C' + spoof.randDigits(7);
        }
        saveProfile(name, cur);
        let log = [];
        if (inst.running && inst.adb) log = await applySpoofLive(inst.serial, cur).catch(e => ['! ' + e.message]);
        const bootWant = spoof.bootArgs(cur);
        const cmd = (inst.args || []).join(' ');
        return json(res, 200, { ok: true, profile: cur, log, bootPending: bootWant.filter(a => !cmd.includes(a)) });
      }
      if (m === 'POST' && act === 'spoof-recreate') {
        // Rebuild the container with new BOOT props, keeping /data + port + image.
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const profile = spoof.normalizeProfile(b.profile || loadProfile(name) || spoof.defaultProfile());
        const errs = spoof.validateProfile(profile);
        if (errs.length) throw new Error(errs[0]);
        saveProfile(name, profile);
        const insp = JSON.parse(await run('docker', ['inspect', name]))[0];
        let img = insp.Config.Image;
        // bake=true: derive an image carrying the identity props the cmdline
        // cannot express (build.description / build.date have spaces).
        // Default ON: the cmdline cannot carry build.description/build.date,
        // so an un-baked recreate leaves the stock redroid description.
        const wantBake = (b.bake === undefined ? true : (b.bake === true || b.bake === '1'));
        if (wantBake) {
          const baked = await bake.bakeIdentityImage(String(img), profile,
            (m) => console.log('[bake] ' + m));
          img = baked.image;
        }
        const portMatch = JSON.stringify(insp.HostConfig.PortBindings).match(/"HostPort":"(\d+)"/);
        const port = portMatch ? +portMatch[1] : inst.port;
        const dataSrc = (insp.Mounts.find(x => x.Destination === '/data') || {}).Source || inst.data;
        const oldCmd = insp.Config.Cmd || [];
        let keep = oldCmd.filter(a => /redroid_(width|height|dpi|fps|gpu_mode)/.test(a));
        try {
          const want = (profile.build || {});
          const preset = (spoof.DEVICES || []).find(d => d.model === want.model || d.device === want.device);
          if (preset && preset.width) {
            keep = keep.filter(a => !/redroid_(width|height|dpi)=/.test(a));
            keep.push(`androidboot.redroid_width=${preset.width}`,
                      `androidboot.redroid_height=${preset.height}`,
                      `androidboot.redroid_dpi=${preset.dpi}`);
          }
        } catch (e) {}
        await run('docker', ['rm', '-f', name], { timeout: 60000 });
        if (inst.serial) await run('adb', ['disconnect', inst.serial]).catch(() => {});
        const startAfter = b.start !== false;
        const verb = startAfter ? ['run', '-itd'] : ['create'];
        const args = [...verb, '--privileged', '--restart', 'unless-stopped', '--name', name, '--label', LABEL,
          '-v', `${dataSrc}:/data`, '-p', `${port}:5555`, '__MAC__'];
        let rmac = profile.net.mac || inspectMac(insp) || spoof.vendorMac(profile);
        if (isLocalMac(rmac) || !/^[0-9a-f]{2}(:[0-9a-fA-F]{2}){5}$/i.test(rmac)) {
          rmac = spoof.vendorMac(profile);
        }
        profile.net.mac = rmac;
        saveProfile(name, profile);
        const mem = insp.HostConfig.Memory;
        if (mem && mem > 0) args.push('--memory', `${Math.round(mem / 1048576)}m`);
        const cpus = insp.HostConfig.NanoCpus;
        if (cpus && cpus > 0) args.push('--cpus', String(Math.round(cpus / 1e9)));
        args.push(img, ...keep);
        claimIdentity(name, profile);
        saveProfile(name, profile);
        for (const a of spoof.bootArgs(profile)) if (!keep.includes(a)) args.push(a);
        await dockerRunWithMacFallback(args, rmac);
        if (!startAfter) {
          return json(res, 200, { ok: true, started: false, image: img,
            note: 'Container redefined with the baked identity image (not started). Identity applies on next start.' });
        }
        const serial = `localhost:${port}`;
        setTimeout(async () => {
          if (await waitBoot(serial, 40)) await applySpoofLive(serial, profile).catch(() => {});
        }, 8000);
        return json(res, 200, { ok: true, started: true, image: img,
          note: 'Container recreated with new BOOT props; LIVE props re-apply after boot (~15s).' });
      }
      if (m === 'POST' && act === 'sms') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const from = String(b.from || '').replace(/[^+0-9]/g, '').slice(0, 16);
        const text = String(b.text || '').slice(0, 1000);
        if (!from || !text) throw new Error('from + text required');
        if (!inst.running || !inst.adb) throw new Error('instance not online');
        const ts = Date.now();
        // App-level injection (no modem): insert into the SMS provider, then
        // broadcast so apps listening for SMS_RECEIVED fire like Genymotion Phone widget.
        const insert = `content insert --uri content://sms/inbox --bind address:s:${escBind(from)} --bind body:s:${escBind(text)} --bind date:l:${ts} --bind read:i:0 --bind type:i:1 --bind sub_id:i:1`;
        try { await adbShell(inst.serial, insert, { timeout: 20000 }); }
        catch (e) { throw new Error('sms insert failed: ' + e.message.split('\n')[0]); }
        await adbShell(inst.serial, `am broadcast -a android.provider.Telephony.SMS_RECEIVED --es address ${escBind(from)} --es body ${escBind(text)}`, { timeout: 15000 }).catch(() => {});
        // AOSP Redroid without a default SMS app silently drops the insert — verify.
        let landed = false;
        try {
          const q = await adbShell(inst.serial, `content query --uri content://sms/inbox --projection address:body --where "address='${from.replace(/[^+0-9]/g, '')}'"`, { timeout: 15000 });
          landed = q.includes(from.replace(/[^+0-9]/g, '')) || q.includes(text.slice(0, 20));
        } catch {}
        return json(res, 200, { ok: true, landed,
          note: landed ? 'SMS in inbox + broadcast sent.' : 'Insert dropped: no default SMS app on this image (AOSP). Use a GMS/Messages image or install an SMS app, then retry.' });
      }
      if (m === 'POST' && act === 'call') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const from = String(b.from || '').replace(/[^+0-9]/g, '').slice(0, 16);
        if (!from) throw new Error('from required');
        if (!inst.running || !inst.adb) throw new Error('instance not online');
        // Intent-level ring simulation (no modem audio). RINGING then IDLE.
        await adbShell(inst.serial, `am broadcast -a android.intent.action.PHONE_STATE --es state RINGING --es incoming_number ${escBind(from)}`, { timeout: 15000 });
        if (b.duration) await new Promise(r => setTimeout(r, Math.min(30000, +b.duration || 0)));
        await adbShell(inst.serial, `am broadcast -a android.intent.action.PHONE_STATE --es state IDLE --es incoming_number ${escBind(from)}`, { timeout: 15000 }).catch(() => {});
        return json(res, 200, { ok: true });
      }
      // ----- Device Lab: Genymotion widget parity (all live, no recreate) -----
      const needOnline = () => { if (!inst.running || !inst.adb) throw new Error('instance not online'); };
      if (m === 'GET' && act === 'caps') {
        needOnline();
        return json(res, 200, await getCaps(inst.serial));
      }
      if (act === 'battery') {
        needOnline();
        if (m === 'GET') {
          const o = await adbShell(inst.serial, 'dumpsys battery', { timeout: 15000 });
          return json(res, 200, parseKVs(o));
        }
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        if (b.reset) { await adbShell(inst.serial, 'dumpsys battery reset', { timeout: 15000 }); return json(res, 200, { ok: true }); }
        const log = [];
        if (b.level !== undefined) {
          const lvl = Math.max(0, Math.min(100, parseInt(b.level, 10) || 0));
          await adbShell(inst.serial, `dumpsys battery set level ${lvl}`, { timeout: 15000 }); log.push('level=' + lvl);
        }
        if (b.charging !== undefined) {
          if (b.charging) { await adbShell(inst.serial, 'dumpsys battery set status 2', { timeout: 15000 }); await adbShell(inst.serial, 'dumpsys battery set usb 1', { timeout: 15000 }); }
          else { await adbShell(inst.serial, 'dumpsys battery set status 3', { timeout: 15000 }); await adbShell(inst.serial, 'dumpsys battery set usb 0', { timeout: 15000 }); }
          log.push('charging=' + !!b.charging);
        }
        return json(res, 200, { ok: true, log });
      }
      if (act === 'network') {
        needOnline();
        if (m === 'GET') {
          const [air, wifi, data] = await Promise.all([
            adbShell(inst.serial, 'settings get global airplane_mode_on', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'settings get global wifi_on', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'settings get global mobile_data', { timeout: 10000 }).catch(() => ''),
          ]);
          return json(res, 200, { airplane: air.trim(), wifi: wifi.trim(), mobile_data: data.trim() });
        }
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const log = [];
        if (b.airplane !== undefined) {
          const v = b.airplane ? '1' : '0';
          await adbShell(inst.serial, `settings put global airplane_mode_on ${v}`, { timeout: 15000 });
          await adbShell(inst.serial, `am broadcast -a android.intent.action.AIRPLANE_MODE --ez state ${b.airplane ? 'true' : 'false'}`, { timeout: 15000 }).catch(() => {});
          log.push('airplane=' + v);
        }
        if (b.wifi !== undefined) { await adbShell(inst.serial, `svc wifi ${b.wifi ? 'enable' : 'disable'}`, { timeout: 15000 }); log.push('wifi=' + !!b.wifi); }
        if (b.mobileData !== undefined) { await adbShell(inst.serial, `svc data ${b.mobileData ? 'enable' : 'disable'}`, { timeout: 15000 }); log.push('data=' + !!b.mobileData); }
        return json(res, 200, { ok: true, log });
      }
      if (m === 'POST' && act === 'root') {
        needOnline();
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        await run('adb', [b.enable === false ? 'unroot' : 'root'], { timeout: 30000 }).catch(e => { throw new Error('adb ' + (b.enable === false ? 'unroot' : 'root') + ' failed: ' + e.message.split('\n')[0]); });
        await new Promise(r => setTimeout(r, 2000));
        await run('adb', ['connect', inst.serial]).catch(() => {});
        const who = await adbShell(inst.serial, 'whoami', { timeout: 10000 }).catch(() => '');
        return json(res, 200, { ok: true, whoami: who.trim() });
      }
      if (act === 'display') {
        needOnline();
        if (m === 'GET') {
          const [sz, dn] = await Promise.all([
            adbShell(inst.serial, 'wm size', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'wm density', { timeout: 10000 }).catch(() => ''),
          ]);
          return json(res, 200, { size: sz.trim(), density: dn.trim() });
        }
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        if (b.reset) {
          await adbShell(inst.serial, 'wm size reset', { timeout: 15000 }).catch(() => {});
          await adbShell(inst.serial, 'wm density reset', { timeout: 15000 }).catch(() => {});
          return json(res, 200, { ok: true });
        }
        const log = [];
        if (b.width && b.height) {
          const w = Math.max(240, Math.min(4000, parseInt(b.width, 10) || 0)), h = Math.max(320, Math.min(4000, parseInt(b.height, 10) || 0));
          if (!w || !h) throw new Error('bad width/height');
          await adbShell(inst.serial, `wm size ${w}x${h}`, { timeout: 15000 }); log.push(`size=${w}x${h}`);
        }
        if (b.dpi !== undefined && b.dpi !== '') {
          const dpi = Math.max(100, Math.min(640, parseInt(b.dpi, 10) || 0));
          if (!dpi) throw new Error('bad dpi');
          await adbShell(inst.serial, `wm density ${dpi}`, { timeout: 15000 }); log.push('density=' + dpi);
        }
        return json(res, 200, { ok: true, log, note: 'Some apps need restart to pick up the new size.' });
      }
      if (act === 'devtools') {
        needOnline();
        if (m === 'GET') {
          const [t, l, o, k] = await Promise.all([
            adbShell(inst.serial, 'settings get system show_touches', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'getprop debug.layout', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'getprop debug.hwui.overdraw', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'settings get global always_finish_activities', { timeout: 10000 }).catch(() => ''),
          ]);
          return json(res, 200, { showTouches: t.trim(), layoutBounds: l.trim(), overdraw: o.trim(), dontKeepActivities: k.trim() });
        }
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const log = [];
        if (b.showTouches !== undefined) { await adbShell(inst.serial, `settings put system show_touches ${b.showTouches ? '1' : '0'}`, { timeout: 15000 }); log.push('showTouches'); }
        if (b.layoutBounds !== undefined) { await adbShell(inst.serial, `setprop debug.layout ${b.layoutBounds ? 'true' : 'false'}`, { timeout: 15000 }); log.push('layoutBounds (app restart needed)'); }
        if (b.overdraw !== undefined) { await adbShell(inst.serial, `setprop debug.hwui.overdraw ${b.overdraw ? 'show' : "''"}`, { timeout: 15000 }); log.push('overdraw'); }
        if (b.dontKeepActivities !== undefined) { await adbShell(inst.serial, `settings put global always_finish_activities ${b.dontKeepActivities ? '1' : '0'}`, { timeout: 15000 }); log.push('dontKeepActivities'); }
        return json(res, 200, { ok: true, log });
      }
      if (m === 'POST' && act === 'resources') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const args = ['update', name];
        if (b.memory) { const mb = Math.max(512, Math.min(32768, parseInt(b.memory, 10) || 0)); if (!mb) throw new Error('bad memory'); args.push('--memory', `${mb}m`); }
        if (b.cpus) { const c = Math.max(1, Math.min(32, parseFloat(b.cpus) || 0)); if (!c) throw new Error('bad cpus'); args.push('--cpus', String(c)); }
        if (args.length === 2) throw new Error('memory or cpus required');
        const out = await run('docker', args, { timeout: 60000 });
        return json(res, 200, { ok: true, out: String(out).slice(0, 300) });
      }
      if (act === 'location') {
        needOnline();
        if (m === 'GET') {
          const [mode, prov] = await Promise.all([
            adbShell(inst.serial, 'settings get secure location_mode', { timeout: 10000 }).catch(() => ''),
            adbShell(inst.serial, 'settings get secure location_providers_allowed', { timeout: 10000 }).catch(() => ''),
          ]);
          const mocks = await detectMockApps(inst.serial);
          return json(res, 200, { mode: mode.trim(), providers: prov.trim(), mockApps: mocks,
            note: mocks.length ? 'Mock app installed — set the point there for fused-location apps.' : 'No mock-location app installed: geo-intent opens Maps, but fused-location apps need one.' });
        }
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        if (b.enabled === false) {
          await adbShell(inst.serial, 'settings put secure location_mode 0', { timeout: 15000 });
          return json(res, 200, { ok: true });
        }
        const lat = +b.lat, lon = +b.lon;
        if (!isFinite(lat) || lat < -90 || lat > 90 || !isFinite(lon) || lon < -180 || lon > 180) throw new Error('lat -90..90, lon -180..180 required');
        const applied = await applyGeoStep(inst.serial, lat, lon);
        const prof = loadProfile(name);
        if (prof) { prof.geo = { lat, lon }; try { saveProfile(name, prof); } catch {} }
        return json(res, 200, { ok: true, applied, note: 'Fused-location apps need a mock-location app; geo-intent is a visible Maps confirmation.' });
      }
      if (act === 'route') {
        if (m === 'GET') {
          const r = routes.get(name);
          return json(res, 200, r ? { active: r.active, idx: r.idx, total: r.points.length } : { active: false });
        }
        needOnline();
        if (routes.get(name)?.active) { clearInterval(routes.get(name).timer); routes.delete(name); }
        if ((url.searchParams.get('stop') === '1')) return json(res, 200, { ok: true, stopped: true });
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const pts = (Array.isArray(b.points) ? b.points : []).map(p => ({ lat: +p.lat, lon: +p.lon }))
          .filter(p => isFinite(p.lat) && p.lat >= -90 && p.lat <= 90 && isFinite(p.lon) && p.lon >= -180 && p.lon <= 180)
          .slice(0, 500);
        if (!pts.length) throw new Error('points: [{lat, lon}] required (max 500)');
        const intervalMs = Math.max(1000, Math.min(60000, parseInt(b.intervalMs, 10) || 3000));
        const st = { timer: null, points: pts, idx: 0, intervalMs, loop: b.loop !== false, active: true };
        const step = async () => {
          const p = st.points[st.idx % st.points.length];
          try { await applyGeoStep(inst.serial, p.lat, p.lon); } catch {}
          st.idx++;
          if (!st.loop && st.idx >= st.points.length) { clearInterval(st.timer); st.active = false; }
        };
        st.timer = setInterval(step, intervalMs);
        routes.set(name, st);
        step();
        return json(res, 200, { ok: true, total: pts.length, intervalMs });
      }
      if (act === 'humanize') {
        needOnline();
        if (m === 'GET') return json(res, 200, await humanizeCounts(inst.serial));
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const nC = Math.max(0, Math.min(30, parseInt(b.contacts, 10) || 0));
        const nL = Math.max(0, Math.min(50, parseInt(b.calls, 10) || 0));
        const nP = Math.max(0, Math.min(6, parseInt(b.photos, 10) || 0));
        const log = [];
        const dayMs = 86400000, now = Date.now();
        const rawIds = async () => String(await adbShell(inst.serial, 'content query --uri content://com.android.contacts/raw_contacts --projection _id', { timeout: 15000 }).catch(() => ''))
          .split('\n').map(l => (l.match(/_id=(\d+)/) || [])[1]).filter(Boolean);
        for (let i = 0; i < nC; i++) {
          const nm = huPick(HU_FIRST) + ' ' + huPick(HU_LAST);
          const ph = '+1' + String(2000000000 + Math.floor(Math.random() * 7999999999));
          try {
            const before = new Set(await rawIds());
            await adbShell(inst.serial, 'content insert --uri content://com.android.contacts/raw_contacts --bind account_name:s: --bind account_type:s:', { timeout: 15000 });
            const id = (await rawIds()).find(x => !before.has(x));
            if (!id) { log.push('!contact ' + nm); continue; }
            await adbShell(inst.serial, `content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:${id} --bind mimetype:s:vnd.android.cursor.item/name --bind data1:s:${escBind(nm)}`, { timeout: 15000 });
            await adbShell(inst.serial, `content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:${id} --bind mimetype:s:vnd.android.cursor.item/phone_v2 --bind data1:s:${escBind(ph)} --bind data2:i:2`, { timeout: 15000 });
            log.push('+ ' + nm);
          } catch (e) { log.push('!contact: ' + e.message.split('\n')[0]); }
        }
        for (let i = 0; i < nL; i++) {
          const tp = [1, 2, 2, 3][Math.floor(Math.random() * 4)];
          const dur = tp === 3 ? 0 : 5 + Math.floor(Math.random() * 600);
          const dt = now - Math.floor(Math.random() * 14 * dayMs);
          const ph = '+1' + String(2000000000 + Math.floor(Math.random() * 7999999999));
          try {
            await adbShell(inst.serial, `content insert --uri content://call_log/calls --bind number:s:${escBind(ph)} --bind type:i:${tp} --bind date:l:${dt} --bind duration:i:${dur} --bind new:i:0`, { timeout: 15000 });
            log.push('+ call ' + ph);
          } catch (e) { log.push('!call: ' + e.message.split('\n')[0]); }
        }
        if (nP > 0) {
          await adbShell(inst.serial, 'mkdir -p /sdcard/DCIM/Camera /sdcard/Download', { timeout: 15000 }).catch(() => {});
          for (let i = 0; i < nP; i++) {
            const fname = `IMG_202610${1 + (i % 9)}_${String(1000 + i)}.bmp`;
            const local = require('path').join(UPLOADS, 'hu_' + Date.now() + '_' + i + '.bmp');
            try {
              require('fs').writeFileSync(local, makeBMP(480, 800, Date.now() % 100000 + i * 7919));
              await adb(inst.serial, ['push', local, '/sdcard/DCIM/Camera/' + fname], { timeout: 60000 });
              await adbShell(inst.serial, `am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d 'file:///sdcard/DCIM/Camera/${fname}'`, { timeout: 15000 }).catch(() => {});
              log.push('+ photo ' + fname);
            } catch (e) { log.push('!photo: ' + e.message.split('\n')[0]); }
            finally { try { require('fs').rmSync(local); } catch {} }
          }
          try {
            const dl = require('path').join(UPLOADS, 'hu_note.txt');
            require('fs').writeFileSync(dl, 'seeded by Device Lab humanize\n');
            await adb(inst.serial, ['push', dl, '/sdcard/Download/note.txt'], { timeout: 30000 }).catch(() => {});
            require('fs').rmSync(dl, { force: true });
          } catch {}
        }
        const counts = await humanizeCounts(inst.serial).catch(() => ({}));
        return json(res, 200, { ok: true, log: log.slice(0, 60), counts });
      }
      if (act === 'screenrecord') {
        needOnline();
        const sub = url.searchParams.get('sub') || '';
        if (m === 'POST' && sub === 'start') {
          if (recs.get(name)?.proc) throw new Error('recording already running');
          const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
          const limit = Math.max(5, Math.min(180, parseInt(b.limit, 10) || 60));
          const remote = `/sdcard/dash_${Date.now()}.mp4`;
          const { spawn: sp } = require('child_process');
          const proc = sp('adb', ['-s', inst.serial, 'shell', 'screenrecord', '--time-limit', String(limit), remote], { stdio: 'ignore' });
          recs.set(name, { proc, remote, started: Date.now(), limit });
          proc.on('close', () => { const r = recs.get(name); if (r) r.proc = null; });
          return json(res, 200, { ok: true, remote, limit });
        }
        if (m === 'POST' && sub === 'stop') {
          const r = recs.get(name);
          if (!r) throw new Error('no recording');
          try { if (r.proc) r.proc.kill('SIGINT'); } catch {}
          await new Promise(rr => setTimeout(rr, 2500));
          const base = 'dash_' + r.started + '.mp4';
          const local = require('path').join(UPLOADS, base);
          await adb(inst.serial, ['pull', r.remote, local], { timeout: 120000 });
          await adbShell(inst.serial, `rm -f ${r.remote}`, { timeout: 15000 }).catch(() => {});
          recs.delete(name);
          let size = 0; try { size = require('fs').statSync(local).size; } catch {}
          return json(res, 200, { ok: true, file: base, size });
        }
        if (m === 'GET' && sub === 'file') {
          const f = require('path').basename(url.searchParams.get('file') || '');
          if (!/^dash_\d+\.mp4$/.test(f)) throw new Error('bad file');
          const full = require('path').join(UPLOADS, f);
          if (!require('fs').existsSync(full)) throw new Error('not found');
          res.writeHead(200, { 'Content-Type': 'video/mp4' });
          return require('fs').createReadStream(full).pipe(res);
        }
        throw new Error('sub=start|stop|file required');
      }
    }
      json(res, 404, { error: 'not found' });
    } catch (e) { json(res, 500, { error: e.message }); }
  })();
  return true;
};
