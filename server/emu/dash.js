// server/emu/dash.js — Redroid dashboard INSIDE Meta Creator (ported verbatim
// logic from the standalone redroid-dashboard; only the HTTP layer changed).
// Mounted at /api/emu/* (see server.js dispatch + setEngine).
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile, spawn } = require('child_process');
const spoof = require('./spoof');
const fleet = require('./fleet');
const bake = require('./bake');
const audit = require('./audit');
const realism = require('./realism');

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
const b64 = (obj) => Buffer.from(JSON.stringify(obj), 'utf8').toString('base64');

// Resolve the catalogue entry for a build block. The old lookup compared the
// model literally, so `Pixel 6` (label says "space, skipped") never matched
// and the container fell back to the 720x1280@280 defaults — a phone-invalid
// panel (and 30 Hz) on a 1080x2400@420 device.
function presetFor(build) {
  const norm = v => String(v || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const b = build || {};
  return (spoof.DEVICES || []).find(d => b.id && d.id === b.id)
    || (spoof.DEVICES || []).find(d => b.device && d.device === b.device)
    || (spoof.DEVICES || []).find(d => b.model && norm(d.model) === norm(b.model))
    || null;
}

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
function forgetIdentity(name) {
  const all = loadIdents();
  if (all[name]) { delete all[name]; saveIdents(all); }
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
  // Serial SHAPE follows the vendor: 'R5C…' is Samsung, never a Pixel.
  const fresh = () => {
    const androidId = spoof.randHex(16);
    return {
      imei: spoof.randomImei(), imei2: spoof.randomImei(),
      serialno: spoof.serialFor((profile.build || {}).brand, androidId.split('')
        .reduce((h, ch) => ((h * 31 + ch.charCodeAt(0)) | 0), 0)),
      androidId, mac: spoof.vendorMac(profile),
    };
  };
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

// Make a booted Android lighter and snappier: no animations, a hard cap on cached background processes,
// cached RAM released. Safe to repeat. Applied after every boot / create and from the Tune button.
// Redroid only creates /dev/net/tun; the 1.1.1.1 / WARP app opens /dev/tun, a tmpfs symlink that vanishes on every
// container restart ("can't connect"). Recreate it whenever a container comes up.
// Primary protection is the image itself (/vendor/etc/init/zz-tun.rc, `on boot: symlink /dev/net/tun /dev/tun`,
// baked by emu/tun.py and by both bake paths) — this is the repair for containers already running.
function armTun(name) {
  return run('docker', ['exec', name, 'sh', '-c', '[ -e /dev/tun ] || ln -sf /dev/net/tun /dev/tun'], { timeout: 15000 }).catch(() => {});
}
// ---------- fleet enumeration ----------
// Every label-based sweep (tun repair, tun report) goes through this: `docker ps`
// filtered to the dashboard label, miners dropped by NAME **and** by LABEL.
// A coin-miner container carries `redroid.dashboard=1` as soon as one of the IG
// bake paths rebuilt it, so a bare label query is not enough — that is exactly
// how mining phones kept surfacing inside the IG Creator fleet.
async function fleetContainers({ all = false } = {}) {
  const args = ['ps'];
  if (all) args.push('-a');
  args.push('--filter', 'label=' + LABEL, '--format', '{{.Names}}\t{{.Label "redroid.miner"}}');
  const out = String(await run('docker', args, { timeout: 20000 }) || '');
  return out.split('\n').map(l => l.split('\t')).filter(p => p[0] && p[0].trim())
    .filter(p => !fleet.isMiner(p[0].trim(), (p[1] || '').trim())).map(p => p[0].trim());
}

// Docker's `--restart unless-stopped` brings the fleet back after a host reboot
// without ever touching a dashboard route, so nothing armed /dev/tun and every
// WARP toggle came back Disconnected. Heal the whole fleet on boot and on a slow
// timer (one `docker exec` per running instance; a no-op when the node is there).
async function reconcileTun() {
  try {
    const names = await fleetContainers();
    const missing = [];
    for (const n of names) {
      const ok = await run('docker', ['exec', n, 'sh', '-c', '[ -e /dev/tun ]'], { timeout: 15000 })
        .then(() => true).catch(() => false);
      if (!ok) missing.push(n);
    }
    if (!missing.length) return [];
    for (const n of missing) await armTun(n);
    console.log('[emu] /dev/tun re-armed: ' + missing.join(', '));
    return missing;
  } catch (e) { return []; }
}
const tunTimer = setInterval(reconcileTun, 120000);
if (tunTimer.unref) tunTimer.unref();
setTimeout(reconcileTun, 2000);
const PROXY_HOLD_DIR = path.join(ROOT_MC, 'data', 'emu_proxy');
function isProxyHeld(serial) {
  if (!serial) return false;
  const f = path.join(PROXY_HOLD_DIR, String(serial).replace(/[:/]/g, '_') + '.json');
  try {
    const st = JSON.parse(fs.readFileSync(f, 'utf8'));
    const pid = parseInt(st && st.pid, 10);
    if (!pid) return false;
    process.kill(pid, 0);
    return true;
  } catch {
    try { fs.unlinkSync(f); } catch {}
    return false;
  }
}
async function clearProxyUnlessHeld(serial) {
  if (!serial || isProxyHeld(serial)) return false;
  await adbShell(serial,
    'settings put global http_proxy :0; settings delete global http_proxy; ' +
    'settings delete global global_http_proxy_host; settings delete global global_http_proxy_port; ' +
    'settings delete global global_http_proxy_exclusion_list',
    { timeout: 15000 }).catch(() => {});
  return true;
}
async function tuneLive(serial) {
  await clearProxyUnlessHeld(serial);
  const cmds = [
    'settings put global window_animation_scale 0', 'settings put global transition_animation_scale 0',
    'settings put global animator_duration_scale 0',
    'settings put global activity_manager_constants max_cached_processes=6,background_settle_time=2000',
    'am kill-all', 'pm trim-caches 512M',
  ];
  const out = [];
  for (const c of cmds) {
    try { await adbShell(serial, c, { timeout: 20000 }); out.push('ok ' + c.slice(0, 48)); }
    catch (e) { out.push('! ' + c.slice(0, 48)); }
  }
  return out;
}
// ---------- performance floor (host-derived, never a magic number) ----------
// The old defaults (`--cpus 2`, 1.5 GB, `--memory-swap == --memory`, guest GPU)
// are what made every instance crawl: a 12-thread host handed each Android two
// vCPUs, so the cgroup throttled it flat, and Android 13 + Instagram sat at the
// low-memory-killer limit with no swap (LMK kills instead of paging). Everything
// below scales with the HOST, and every path only RAISES a container to the
// floor — nothing downgrades an instance any more (a Tune used to undo a 4 GB /
// 4 vCPU create back to 1.5 GB / 2 vCPU).
const hostCores = () => Math.max(1, (os.cpus() || []).length || 1);
const hostMemMb = () => Math.max(2048, Math.round(os.totalmem() / 1048576));
const hasDri = () => fs.existsSync('/dev/dri');   // i915 / amdgpu / nvidia render node
function perfDefaults() {
  const cores = hostCores(), memMb = hostMemMb();
  return {
    cpus: Math.min(8, Math.max(4, Math.floor(cores / 2))),        // 4..8 vCPU
    // host/4, but never above 6 GB: five instances at 6 GB still fit a 30 GB
    // box with swap, eight at 8 GB would not. Override per instance (Lab →
    // RAM/CPU, or fleet-wide with the "All" button).
    memMb: Math.min(6144, Math.max(3072, Math.floor(memMb / 4))),
  };
}
// Container side: apply the perf floor. Never shrinks.
async function tuneContainer(name) {
  const d = perfDefaults();
  let cur = { mem: 0, cpus: 0 };
  try {
    const out = await run('docker', ['inspect', '-f', '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}', name], { timeout: 15000 });
    const [m, c] = String(out).trim().split(/\s+/).map(Number);
    cur = { mem: m || 0, cpus: c ? c / 1e9 : 0 };
  } catch (e) {}
  const memMb = Math.max(d.memMb, Math.round(cur.mem / 1048576));
  const cpus = Math.max(d.cpus, Math.round(cur.cpus));
  const mb = memMb, half = Math.round(memMb / 2), twice = memMb * 2;
  return run('docker', ['update',
    '--memory', mb + 'm', '--memory-swap', twice + 'm', '--memory-reservation', half + 'm',
    '--cpus', String(cpus), '--cpu-shares', '1024', name], { timeout: 30000 })
    .then(() => 'container floor ' + mb + 'm / ' + cpus + ' cpu (swap ' + twice + 'm)')
    .catch(e => '! ' + e.message.split('\n')[0]);
}
// GPU: `gpu_mode=host` is the difference between i915 drawing the frame and
// SwiftShader rasterising 1080x2340 on the CPU. On by default whenever the host
// exposes a render node; `gpuHost:false` opts out.

// What "Wipe" / "New ID" clears: Instagram, Via and the default web browser. Every other app (WARP, miners, ...)
// keeps its data. The default browser is resolved from the device itself, then the usual browsers as a fallback.
const WIPE_BASE = ['com.instagram.android', 'mark.via.gp'];
const WIPE_BROWSERS = ['com.android.chrome', 'org.chromium.webview_shell', 'com.android.browser'];
async function wipeApps(serial) {
  const targets = new Set(WIPE_BASE);
  try {
    const out = await adbShell(serial, 'cmd package resolve-activity --brief -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d https://example.com', { timeout: 15000 });
    const pkg = String(out).split('\n').map(l => l.trim()).filter(l => l.includes('/')).pop();
    const name = pkg ? pkg.split('/')[0] : '';
    if (/^[a-zA-Z0-9_.]+$/.test(name) && name !== 'android') targets.add(name);
  } catch (e) {}
  const have = String(await adbShell(serial, 'pm list packages', { timeout: 20000 }).catch(() => ''));
  WIPE_BROWSERS.forEach(b => { if (have.includes('package:' + b)) targets.add(b); });
  const done = [];
  await Promise.all([...targets].map(async pkg => {
    if (!have.includes('package:' + pkg)) return;
    await adbShell(serial, `am force-stop ${pkg}`, { timeout: 15000 }).catch(() => {});
    const r = await adbShell(serial, `pm clear ${pkg}`, { timeout: 30000 }).catch(() => '');
    if (/Success/i.test(r)) done.push(pkg);
    await adbShell(serial, `rm -rf /sdcard/Android/data/${pkg} /sdcard/Android/media/${pkg} 2>/dev/null`, { timeout: 15000 }).catch(() => {});
  }));
  return done;
}

// ---------- full device reset ("behave like a new device") --------------------
// What "Reset" clears: EVERY installed third-party package (IG, Via, browsers,
// WARP, miners, ...) plus the Google stack, which is where the advertising id
// (GAID) and the GSF id live. A `pm clear` of GMS deletes its data dir, so the
// next launch registers a brand-new GAID instead of reusing the farm's.
const GOOGLE_ID_PKGS = ['com.google.android.gms', 'com.google.android.gsf', 'com.android.vending'];
async function clearAllApps(serial) {
  const done = [], failed = [];
  const have = String(await adbShell(serial, 'pm list packages', { timeout: 30000 }).catch(() => ''));
  const installed = new Set(have.split('\n').map(l => l.replace(/^package:/, '').trim()).filter(Boolean));
  const targets = new Set();
  const third = String(await adbShell(serial, 'pm list packages -3', { timeout: 30000 }).catch(() => ''));
  third.split('\n').map(l => l.replace(/^package:/, '').trim()).filter(Boolean).forEach(p => targets.add(p));
  GOOGLE_ID_PKGS.forEach(p => { if (installed.has(p)) targets.add(p); });
  // The browser the user actually opens is resolved from the device: a browser
  // shipped as a SYSTEM app is not in `pm list packages -3` and would otherwise
  // keep its logged-in session.
  try {
    const out = await adbShell(serial, 'cmd package resolve-activity --brief -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d https://example.com', { timeout: 15000 });
    const pkg = String(out).split('\n').map(l => l.trim()).filter(l => l.includes('/')).pop();
    const name = pkg ? pkg.split('/')[0] : '';
    if (/^[a-zA-Z0-9_.]+$/.test(name) && name !== 'android' && installed.has(name)) targets.add(name);
  } catch (e) {}
  const list = [...targets].filter(p => /^[a-zA-Z0-9_.]+$/.test(p));
  // Bounded concurrency: `pm clear` blocks the package manager, so 3 at a time
  // is as fast as this gets without wedging the shell.
  let k = 0;
  await Promise.all(Array.from({ length: Math.min(3, list.length) }, async () => {
    while (k < list.length) {
      const pkg = list[k++];
      await adbShell(serial, `am force-stop ${pkg}`, { timeout: 15000 }).catch(() => {});
      const r = await adbShell(serial, `pm clear ${pkg}`, { timeout: 60000 }).catch(() => '');
      if (/Success/i.test(r)) done.push(pkg); else failed.push(pkg);
    }
  }));
  // Scoped storage outlives `pm clear` on some builds; the GAID / GSF files are
  // only gone when GMS data really went away (root needed, best-effort).
  await adbShell(serial, 'rm -rf /sdcard/Android/data/* /sdcard/Android/media/* /sdcard/Android/obb/* 2>/dev/null; '
    + 'rm -f /data/data/com.google.android.gms/shared_prefs/adid_settings.xml* '
    + '/data/data/com.google.android.gsf/shared_prefs/*.xml 2>/dev/null; true', { timeout: 30000 }).catch(() => {});
  return { done, failed };
}

// A reset must not keep the PHONE either: a fresh SIM on the same model /
// fingerprint / build date is still the same device to any SDK. So the build
// identity comes from a new name-seeded catalogue entry (new model, fingerprint,
// build id + date, SoC), and every id below it is re-rolled. SIM country, locale
// and the egress proxy are kept — those are the operator's choices, not identity.
function rotateIdentity(name, cur) {
  const pick = spoof.profileFor(`${name}:${Date.now()}:${spoof.randHex(6)}`);
  const base = cur || pick;
  const p = spoof.normalizeProfile({
    ...pick,
    sim: { ...(base.sim || {}) },
    locale: { ...(base.locale || {}) },
    ...(base.proxy ? { proxy: base.proxy } : {}),
  });
  p.sim.msin = spoof.randomMsin(p.sim.mnc);
  p.sim.imsi = p.sim.mcc + p.sim.mnc + p.sim.msin;
  p.sim.iccid = spoof.randomIccid();
  p.sim.phone = spoof.randomPhone(p.sim.iso);
  p.ids.imei = spoof.randomImei();
  p.ids.imei2 = spoof.randomImei();
  p.ids.androidId = spoof.randHex(16);
  p.ids.serialno = spoof.serialFor(p.build.brand, parseInt(spoof.randHex(8), 16));
  p.net.mac = spoof.vendorMac(p);
  return p;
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

let _statsCache = { ts: 0, byName: {}, inflight: null };
function refreshStatsBg(runningNames) {
  if (!runningNames.length || _statsCache.inflight) return _statsCache.inflight;
  _statsCache.inflight = run('docker', ['stats', '--no-stream', '--format', '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}', ...runningNames], { timeout: 20000 })
    .then(s => {
      const next = {};
      String(s || '').split('\n').filter(Boolean).forEach(l => { const [n, cpu, mem] = l.split('|'); if (n) next[n] = { cpu, mem }; });
      _statsCache.byName = next;
      _statsCache.ts = Date.now();
    })
    .catch(() => {})
    .finally(() => { _statsCache.inflight = null; });
  return _statsCache.inflight;
}

// ---------- docker helpers ----------
async function listInstances({ withStats = true } = {}) {
  const rawIds = String(await run('docker', ['ps', '-aq'])).split(/\s+/).filter(Boolean);
  if (!rawIds.length) return [];
  const [insOut, devOut] = await Promise.all([
    run('docker', ['inspect', ...rawIds], { timeout: 30000 }),
    run('adb', ['devices']).catch(() => ''),
  ]);
  const allInsp = JSON.parse(insOut || '[]');
  const candidates = allInsp.filter(c => /(?:^|\/)(?:redroid\/|redroid-id:|meta-ig-android:)/.test(String((c.Config && c.Config.Image) || '')));
  if (!candidates.length) return [];
  // Coin Miner containers (emu/miner.js) are a SEPARATE fleet: they must never
  // appear here, or the dashboard offers to sign accounts up on a mining phone.
  // Filter by `cm-` name AND by the redroid.miner=1 label. See server/emu/fleet.js.
  const insp = fleet.igOnly(candidates);
  if (!insp.length) return [];

  const portOwner = new Map();
  for (const c of allInsp) {
    const owner = String(c.Name || '').replace(/^\//, '');
    const bind = (c.HostConfig && c.HostConfig.PortBindings) || {};
    for (const b of (bind['5555/tcp'] || [])) {
      const p = +(b && b.HostPort);
      if (!p) continue;
      if (!portOwner.has(p)) portOwner.set(p, []);
      portOwner.get(p).push(owner);
    }
  }
  const online = new Set(String(devOut || '').split('\n').slice(1).filter(l => /\tdevice$/.test(l)).map(l => l.split('\t')[0].replace(/^emulator-(\d+)$/, 'localhost:$1')));
  const runningNames = insp.filter(c => c.State && c.State.Running).map(c => c.Name.replace(/^\//, ''));
  let stats = {};
  if (withStats && runningNames.length) {
    const age = Date.now() - _statsCache.ts;
    if (!_statsCache.ts) await refreshStatsBg(runningNames);
    else if (age > 8000) refreshStatsBg(runningNames);
    stats = _statsCache.byName;
  }
  return insp.map(c => {
    const name = c.Name.replace(/^\//, '');
    const binding = ((c.HostConfig && c.HostConfig.PortBindings && c.HostConfig.PortBindings['5555/tcp']) || [])[0];
    let port = binding ? +binding.HostPort : null;
    let conflict = null;
    const owners = port ? (portOwner.get(port) || []).filter(o => o !== name) : [];
    if (owners.length) { conflict = owners[0]; port = null; }
    const serial = port ? `localhost:${port}` : null;
    const network = String((c.HostConfig && c.HostConfig.NetworkMode) || 'bridge');
    const gpu = /\/dev\/dri/.test(JSON.stringify((c.HostConfig && c.HostConfig.Devices) || []));
    return {
      name, port, serial, image: c.Config.Image, status: c.State.Status, running: c.State.Running,
      adb: serial ? online.has(serial) : false, created: c.Created, conflict, network, gpu,
      args: c.Config.Cmd || [], data: (c.Mounts.find(m => m.Destination === '/data') || {}).Source || '',
      stats: stats[name] || null, task: tasks.get(name) || null,
    };
  });
}
async function getInstance(name) {
  if (!NAME_RE.test(name)) throw new Error('bad name');
  const inst = (await listInstances({ withStats: false })).find(i => i.name === name);
  if (!inst) throw new Error('instance not found');
  return inst;
}
async function freePort({ start = 5558 } = {}) {
  const used = new Set();
  // Inspect ALL containers (including stopped/exited ones) so a stopped container's
  // HostPort is never reassigned to another instance.
  try {
    const ids = String(await run('docker', ['ps', '-aq'], { timeout: 20000 })).split(/\s+/).filter(Boolean);
    if (ids.length) {
      const out = String(await run('docker', ['inspect', '--format',
        '{{json .HostConfig.PortBindings}}', ...ids], { timeout: 30000 }));
      for (const line of out.split('\n')) {
        if (!line.trim()) continue;
        try {
          const bind = JSON.parse(line) || {};
          for (const arr of Object.values(bind)) {
            for (const b of (arr || [])) {
              const p = +(b && b.HostPort);
              if (p) used.add(p);
            }
          }
        } catch {}
      }
    }
  } catch {
    const out = await run('docker', ['ps', '-a', '--format', '{{.Ports}}']);
    for (const m of out.matchAll(/:(\d+)->/g)) used.add(+m[1]);
  }
  for (let p = start; p < 5700; p++) if (!used.has(p)) return p;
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

async function ensureRedroidLan() {
  try {
    await run('docker', ['network', 'inspect', 'redroid-lan'], { timeout: 15000 });
    return 'redroid-lan';
  } catch {}
  try {
    await run('docker', ['network', 'create', '--driver', 'bridge',
      '--subnet', '192.168.60.0/24', '--gateway', '192.168.60.1', 'redroid-lan'], { timeout: 20000 });
    return 'redroid-lan';
  } catch {
    return null;
  }
}

async function createInstance(b) {
  await requireBinder();
  const name = String(b.name || '');
  if (!NAME_RE.test(name)) throw new Error('name: letters, digits, _ . - only');
  // `cm-` is the Coin Miner namespace (emu/miner.js). Creating an IG instance
  // there produced a container that every miner query picked up as a miner and
  // every IG query refused — refuse at the door instead.
  if (fleet.isMinerName(name)) throw fleet.minerError(name);
  if ((await listInstances({ withStats: false })).some(i => i.name === name)) throw new Error('name already used');
  let image = String(b.image || 'redroid/redroid:13.0.0-latest');
  if (!/^[a-zA-Z0-9._\/:-]+$/.test(image)) throw new Error('bad image');
  const num = (v, d, lo, hi) => Math.min(hi, Math.max(lo, parseInt(v, 10) || d));
  let w = num(b.width, 720, 240, 4000), h = num(b.height, 1280, 320, 4000);
  let dpi = num(b.dpi, 280, 100, 640);
  // GPU host mode is the default (not an opt-in checkbox): /dev/dri exists on
  // every box that can render at all, and guest mode = SwiftShader = crawl.
  const gpuHost = b.gpuHost === undefined || b.gpuHost === null || b.gpuHost === '1' || b.gpuHost === true
    ? hasDri() : (b.gpuHost !== false && b.gpuHost !== '0');
  const pd = perfDefaults();
  let fps = num(b.fps, 60, 60, 120);
  // A spoofed device whose screen doesn't match the model is an instant tell
  // (Redmi Note 10 = 1080x2400@409, not 720x1280@280): the identity wins.
  try {
    const want = (b.spoof && b.spoof.build) || {};
    const preset = presetFor(want);
    if (preset && preset.width) { w = preset.width; h = preset.height; dpi = preset.dpi; fps = Math.max(60, preset.fps || fps); }
  } catch (e) {}
  // A software rasteriser cannot fill 120 Hz at 1080p — it only burns the vCPUs
  // the guest needs for the app. Without a GPU the panel rate is capped at 60.
  if (!gpuHost) fps = 60;
  const port = b.port ? num(b.port, 0, 1024, 65535) : await freePort();
  const dataDir = path.join(DATA_ROOT, name);
  fs.mkdirSync(dataDir, { recursive: true });
  const lanNet = await ensureRedroidLan();
  const args = ['run', '-itd', '--privileged', '--restart', 'unless-stopped', '--name', name, '--label', LABEL];
  if (lanNet) args.push('--network', lanNet);
  args.push('-v', `${dataDir}:/data`, '-p', `${port}:5555`, '__MAC__');
  // Real GPU when the host exposes one: without it browsers report
  // llvmpipe/SwiftShader, one of the loudest emulator tells.
  if (hasDri()) args.push('--device', '/dev/dri');
  {
    const memMb = num(b.memory, pd.memMb, 512, 32768);
    args.push('--memory', memMb + 'm', '--memory-swap', (memMb * 2) + 'm', '--memory-reservation', Math.round(memMb / 2) + 'm');
    args.push('--cpus', String(num(b.cpus, pd.cpus, 1, 32)), '--cpu-shares', '1024');
  }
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
    // The stored profile is the truth: it may have been healed to a catalogue
    // entry whose panel/fps differ from the request (a custom model keeps the
    // requested geometry).
    const dev = presetFor(profile.build);
    if (dev && dev.width) {
      w = dev.width; h = dev.height; dpi = dev.dpi;
      fps = Math.max(60, dev.fps || fps);
    }
    if (b.bake !== false && b.bake !== '0') {
      const baked = await bake.bakeIdentityImage(image, profile, m => console.log('[bake] ' + m));
      image = baked.image;
    }
  }
  args.push('--label', `ig.fp.seed=${name}`, '--label',
    `ig.fp.model=${String((profile && profile.build && profile.build.model) || '').replace(/\s+/g, '_')}`);
  args.push(image,
    `androidboot.redroid_width=${w}`, `androidboot.redroid_height=${h}`,
    `androidboot.redroid_dpi=${dpi}`, `androidboot.redroid_fps=${fps}`);
  if (gpuHost) args.push('androidboot.redroid_gpu_mode=host');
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

// ---------- container recreate (new BOOT props, /data kept) ----------
// Rebuilds the container from an identity: new baked image when asked, new MAC,
// display args derived from the NEW preset (keeping the old cmdline is how a
// Pixel 6 once ended up on a 720x1280@280 panel), fresh boot props. /data, port
// and memory/cpu caps are preserved — this is not a data wipe.
// Re-attach the container's saved proxy after start/restart/recreate, or clear
// any stale global proxy left by a prior relay when no proxy is configured.
function reconcileProxyOnBoot(ctx, serial, prof) {
  if (!serial) return Promise.resolve();
  const pyBin = (ctx && ctx.PYTHON_BIN) || process.env.PYTHON || 'python3';
  const cwd = (ctx && ctx.ROOT_DIR) || ROOT_MC;
  const env = Object.assign({}, process.env, { PYTHONPATH: cwd });
  const px = prof && prof.proxy && typeof prof.proxy === 'object' ? prof.proxy : null;
  let pyArgs;
  if (px && px.host && px.port) {
    pyArgs = ['-m', 'emu.proxy_hold', 'connect', serial, '--b64', b64(px), ...(px.country ? ['--country', px.country] : [])];
  } else if (px && px.poolId) {
    pyArgs = ['-m', 'emu.proxy_hold', 'connect', serial, String(px.poolId), ...(px.country ? ['--country', px.country] : [])];
  } else {
    pyArgs = ['-c', 'import sys; from emu.proxy_hold import ensure_clean_unless_held; ensure_clean_unless_held(sys.argv[1])', serial];
  }
  return new Promise((resolve) => {
    execFile(pyBin, pyArgs, { cwd, timeout: 30000, env }, () => resolve());
  });
}

async function recreateContainer(name, inst, profile, opts = {}) {
  const insp = JSON.parse(await run('docker', ['inspect', name]))[0];
  // A recreate rebuilds argv from scratch: running it on a coin-miner container
  // used to drop `redroid.miner=1` and hand the mining phone an IG identity
  // (baked image + ig.fp.seed), after which it showed up in the IG Creator.
  fleet.assertNotMiner(name, (insp.Config && insp.Config.Labels) || {});
  let img = insp.Config.Image;
  // bake=true: derive an image carrying the identity props the cmdline cannot
  // express (build.description / build.date have spaces). Default ON: the
  // cmdline cannot carry them, so an un-baked recreate keeps the stock
  // redroid description.
  if (opts.bake !== false) {
    const baked = await bake.bakeIdentityImage(String(img), profile, (m) => console.log('[bake] ' + m));
    img = baked.image;
  }
  const portMatch = JSON.stringify(insp.HostConfig.PortBindings).match(/"HostPort":"(\d+)"/);
  const port = portMatch ? +portMatch[1] : inst.port;
  const dataSrc = (insp.Mounts.find(x => x.Destination === '/data') || {}).Source || inst.data;
  const oldCmd = insp.Config.Cmd || [];
  let keep = oldCmd.filter(a => /redroid_(width|height|dpi|fps|gpu_mode)/.test(a));
  try {
    const preset = presetFor(profile.build);
    const g = preset && preset.width ? preset : null;
    const w = (g && g.width) || (profile.build || {}).width;
    const h = (g && g.height) || (profile.build || {}).height;
    const dpi = (g && g.dpi) || (profile.build || {}).dpi;
    const fps = Math.max(60, (g && g.fps) || (profile.build || {}).fps || 60);
    if (w && h && dpi) {
      keep = keep.filter(a => !/redroid_(width|height|dpi|fps)=/.test(a));
      keep.push(`androidboot.redroid_width=${w}`, `androidboot.redroid_height=${h}`,
                `androidboot.redroid_dpi=${dpi}`, `androidboot.redroid_fps=${fps}`);
    }
  } catch (e) {}
  await run('docker', ['rm', '-f', name], { timeout: 60000 });
  if (inst.serial) await run('adb', ['disconnect', inst.serial]).catch(() => {});
  const startAfter = opts.start !== false;
  const verb = startAfter ? ['run', '-itd'] : ['create'];
  const args = [...verb, '--privileged', '--restart', 'unless-stopped', '--name', name, '--label', LABEL,
    '-v', `${dataSrc}:/data`, '-p', `${port}:5555`, '__MAC__'];
  // Rebuild the container the way it already was: dropping `--network` silently
  // moved a `redroid-lan` device onto the default bridge (proxy relay + WARP
  // reachability), and dropping `--device /dev/dri` turned a host-GPU device
  // back into llvmpipe — both are visible to the page as a new fingerprint.
  const netMode = String((insp.HostConfig && insp.HostConfig.NetworkMode) || '').trim();
  if (netMode && !/^(default|bridge)$/.test(netMode)) args.push('--network', netMode);
  else {
    const lanNet = await ensureRedroidLan();
    if (lanNet) args.push('--network', lanNet);
  }
  for (const d of ((insp.HostConfig && insp.HostConfig.Devices) || [])) {
    const hp = d && d.PathOnHost;
    if (!hp || !/^\/[A-Za-z0-9_.\/-]+$/.test(hp)) continue;
    const ip = d.PathInContainer;
    args.push('--device', ip && ip !== hp ? `${hp}:${ip}` : hp);
  }
  // A container created before GPU host mode existed has no render node at all.
  // Give it one, and flip the cmdline to host mode, on the next recreate.
  const hadDri = /\/dev\/dri/.test(JSON.stringify((insp.HostConfig && insp.HostConfig.Devices) || []));
  if (!hadDri && hasDri()) args.push('--device', '/dev/dri');
  let gpuHost = keep.some(a => /redroid_gpu_mode=host/.test(a)) || (!hadDri && hasDri());
  if (gpuHost && !keep.some(a => /redroid_gpu_mode=/.test(a))) keep.push('androidboot.redroid_gpu_mode=host');
  // A software-rendered panel cannot fill 120 Hz; keep it at 60 rather than
  // spending the guest's vCPUs on a frame rate nothing can draw.
  if (!gpuHost) keep = keep.map(a => /redroid_fps=/.test(a) ? 'androidboot.redroid_fps=60' : a);
  let rmac = profile.net.mac || inspectMac(insp) || spoof.vendorMac(profile);
  if (isLocalMac(rmac) || !/^[0-9a-f]{2}(:[0-9a-fA-F]{2}){5}$/i.test(rmac)) {
    rmac = spoof.vendorMac(profile);
  }
  profile.net.mac = rmac;
  saveProfile(name, profile);
  {
    // Same floor as everywhere else: a recreate may raise limits, never lower.
    const pd = perfDefaults();
    const memMb = Math.max(pd.memMb, Math.round((insp.HostConfig.Memory || 0) / 1048576));
    args.push('--memory', memMb + 'm', '--memory-swap', (memMb * 2) + 'm', '--memory-reservation', Math.round(memMb / 2) + 'm');
    const cpusN = Math.max(pd.cpus, Math.round((insp.HostConfig.NanoCpus || 0) / 1e9));
    args.push('--cpus', String(cpusN), '--cpu-shares', '1024');
  }
  args.push(img, ...keep);
  claimIdentity(name, profile);
  saveProfile(name, profile);
  for (const a of spoof.bootArgs(profile)) if (!keep.includes(a)) args.push(a);
  await dockerRunWithMacFallback(args, rmac);
  // A fresh container means a fresh /dev tmpfs: the rc in the image recreates the
  // WARP tun node at boot, and this covers an image baked before the rc existed.
  setTimeout(() => armTun(name), 3000);
  if (!startAfter) return { image: img, started: false, port };
  const serial = `localhost:${port}`;
  setTimeout(async () => {
    if (await waitBoot(serial, 40)) {
      await applySpoofLive(serial, profile).catch(() => {});
      // /proc, wlan0, display, hostname: props cannot reach these and they are
      // part of the fingerprint (a reset that leaves the old hostname is stale).
      await realism.apply({ serial, container: name, profile }).catch(() => {});
      await tuneLive(serial).catch(() => {});
      await reconcileProxyOnBoot(opts.ctx, serial, profile).catch(() => {});
    }
  }, 8000);
  return { image: img, started: true, port, serial };
}

// One button: every app's data gone, the phone itself replaced, then a boot on
// the new identity. Slower than the old SIM-only rotation (~2-3 min, the image
// bake is most of it) but it is the only path that actually reads as new hardware.
async function resetDevice(name, inst, opts = {}) {
  if (!(inst.running && inst.adb)) throw new Error('instance must be running with adb online');
  const wiped = await clearAllApps(inst.serial);
  const profile = rotateIdentity(name, loadProfile(name));
  // The ledger keeps the OLD ids for this name and would hand them back
  // (`claimIdentity` only re-rolls a value that is unused), so drop the record
  // first: a reset that reuses the previous IMEI/serial/ANDROID_ID is not a reset.
  forgetIdentity(name);
  claimIdentity(name, profile);
  // Hostname is derived from ANDROID_ID: after the claim it must be re-derived,
  // otherwise `android-<oldid>` survives on a device with a new id.
  profile.net.hostname = '';
  const saved = saveProfile(name, profile);
  const r = await recreateContainer(name, inst, saved, { bake: opts.bake !== false, start: true });
  return { wiped, profile: saved, ...r };
}

// ---------- apps ----------
async function hasPlayStore(serial) {
  try {
    const out = await adbShell(serial, 'pm path com.android.vending', { timeout: 10000 });
    return /package:/.test(out);
  } catch { return false; }
}

async function installAsPlayStore(serial, apks) {
  const stage = `/data/local/tmp/_inst_${Date.now()}`;
  const totalBytes = apks.reduce((s, f) => s + fs.statSync(f).size, 0);
  try {
    await adbShell(serial, `mkdir -p ${stage} && chmod 777 ${stage}`, { timeout: 15000 });
    const staged = [];
    for (let i = 0; i < apks.length; i++) {
      const remote = `${stage}/p${i}.apk`;
      await adb(serial, ['push', apks[i], remote], { timeout: 300000 });
      staged.push({ remote, size: fs.statSync(apks[i]).size, name: `p${i}.apk` });
    }
    await adbShell(serial, `chmod 644 ${stage}/*.apk`, { timeout: 15000 });
    if (staged.length === 1) {
      return await adbShell(serial,
        `su 2000 -c "pm install -r -g -i com.android.vending ${staged[0].remote}"`,
        { timeout: 300000 });
    }
    const created = await adbShell(serial,
      `su 2000 -c "pm install-create -r -g -i com.android.vending -S ${totalBytes}"`,
      { timeout: 30000 });
    const m = String(created).match(/\[(\d+)\]/);
    if (!m) throw new Error('install-create failed: ' + created);
    const sid = m[1];
    for (const f of staged) {
      await adbShell(serial,
        `su 2000 -c "pm install-write -S ${f.size} ${sid} ${f.name} ${f.remote}"`,
        { timeout: 300000 });
    }
    return await adbShell(serial, `su 2000 -c "pm install-commit ${sid}"`, { timeout: 300000 });
  } finally {
    await adbShell(serial, `rm -rf ${stage}`, { timeout: 15000 }).catch(() => {});
  }
}

async function installFile(inst, file) {
  const ext = path.extname(file).toLowerCase();
  const hasPlay = await hasPlayStore(inst.serial);
  const runApks = async (apks, baseCmd) => {
    if (hasPlay) {
      try {
        return await installAsPlayStore(inst.serial, apks);
      } catch (e) { /* fall back to standard adb install if su 2000 session fails */ }
    }
    return await adb(inst.serial, baseCmd, { timeout: 300000 });
  };
  if (ext === '.apk') return runApks([file], ['install', '-r', '-g', file]);
  if (['.apkm', '.xapk', '.apks', '.zip'].includes(ext)) {
    const tmp = fs.mkdtempSync(path.join(UPLOADS, 'x-'));
    try {
      await run('unzip', ['-oq', file, '-d', tmp]);
      const apks = fs.readdirSync(tmp).filter(f => f.endsWith('.apk')).map(f => path.join(tmp, f));
      if (!apks.length) throw new Error('no .apk inside bundle');
      return await runApks(apks, ['install-multiple', '-r', '-g', ...apks]);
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
      // Props cannot change /proc, interfaces or the display mode.
      const real = await realism.apply({ serial, container: name, profile: prof, log: m => t.lines.push(m) }).catch(() => null);
      if (real && (real.proc.length || real.wlan.length || real.display.length || real.net.length)) {
        t.lines.push('realism hardened');
      }
    }
    await armTun(name);
    try { await tuneLive(serial); t.lines.push('tuned (no animations, capped background procs)'); } catch (e) {}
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
    if (seg[0] === 'tun') {
      // /dev/tun = the node every VpnService app (1.1.1.1 / WARP) needs.
      // GET  -> per-instance node + whether the image boots with the symlink rc
      // POST -> repair now (arm running containers, bake the rc into their images)
      if (m === 'POST') {
        const worse = await reconcileTun();
        const out = await new Promise((resolve) => execFile(ctx.PYTHON_BIN, ['-m', 'emu.tun', 'repair'],
          { cwd: ctx.ROOT_DIR, timeout: 180000, env: Object.assign({}, process.env, { PYTHONPATH: ctx.ROOT_DIR }) },
          (err, stdout, stderr) => resolve({ log: String(stdout || stderr || '').trim(), error: err ? err.message : null })));
        return json(res, 200, { ok: true, rearmed: worse, repair: out });
      }
      const names = await fleetContainers();
      const rows = [];
      for (const n of names) {
        const node = await run('docker', ['exec', n, 'sh', '-c', '[ -e /dev/tun ]'], { timeout: 15000 })
          .then(() => true).catch(() => false);
        const image = String(await run('docker', ['inspect', '--format', '{{.Config.Image}}', n], { timeout: 15000 }).catch(() => '')).trim();
        const rc = image ? String(await run('docker', ['image', 'inspect', '--format', '{{index .Config.Labels "ig.tun"}}', image], { timeout: 15000 }).catch(() => '')).trim() === '1' : false;
        rows.push({ instance: n, image, node, image_rc: rc });
      }
      return json(res, 200, rows);
    }
    if (seg[0] === 'instances' && seg.length === 1) {
      if (m === 'GET') return json(res, 200, await listInstances());
      if (m === 'POST') return json(res, 200, await createInstance(JSON.parse((await readBody(req, 1e6)).toString() || '{}')));
    }
    if (seg[0] === 'proxy') {
      // Hold a proxy relay for one emulator (emu/proxy_hold.py): connect / disconnect from the instance card.
      const py = (args) => new Promise((resolve) => {
        execFile(ctx.PYTHON_BIN, ['-m', ...args], { cwd: ctx.ROOT_DIR, timeout: 60000, env: Object.assign({}, process.env, { PYTHONPATH: ctx.ROOT_DIR }) },
          (err, out) => { try { resolve(JSON.parse(String(out || '').trim().split('\n').pop())); } catch (e) { resolve({ error: (err && err.message) || 'proxy helper failed' }); } });
      });
      if (m === 'GET') {
        const [st, pool] = await Promise.all([py(['emu.proxy_hold', 'status']), py(['emu.proxy_pool', 'list'])]);
        // `saved` lets the instance card prefill the editor with the proxy the
        // profile will re-attach on restart.
        const saved = {};
        try {
          for (const f of fs.readdirSync(PROFILES)) {
            if (!f.endsWith('.json')) continue;
            const name = f.slice(0, -5);
            const prof = loadProfile(name);
            if (prof && prof.proxy && (prof.proxy.host || prof.proxy.poolId)) saved[name] = prof.proxy;
          }
        } catch (e) { /* profiles dir may not exist yet */ }
        return json(res, 200, { holds: st.holds || [], pool: pool.proxies || [], saved });
      }
      const body = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
      const rawCc = String(body.country || (body.proxy && body.proxy.country) || '').replace(/[^a-zA-Z]/g, '').toUpperCase();
      const country = rawCc.length >= 2 ? rawCc.slice(0, 2) : '';
      // `proxy` = manual spec typed in the instance card; `proxyId` = pool row.
      const spec = body.proxy && typeof body.proxy === 'object' ? spoof.normalizeProxy(Object.assign({}, body.proxy, country ? { country } : {})) : null;
      if (spec && spec.errors && spec.errors.length) return json(res, 400, { error: spec.errors[0] });
      // `test` needs no device: it proves the credential upstream (with any exit country override)
      // and shows the exit IP before anything is attached.
      if (seg[1] === 'test' && m === 'POST') {
        if (spec) return json(res, 200, await py(['emu.proxy_relay', 'test', '--b64', b64(spec), ...(country ? ['--country', country] : [])]));
        if (body.proxyId) {
          const pid = String(body.proxyId || 'auto').replace(/[^\w-]/g, '');
          return json(res, 200, await py(['emu.proxy_relay', 'test', '--id', pid, ...(country ? ['--country', country] : [])]));
        }
        return json(res, 400, { error: 'proxy spec or pool id required' });
      }
      const serial = String(body.serial || '').replace(/[^\w.:-]/g, '');
      const pname = String(body.name || '').replace(/[^\w.-]/g, '');
      const pid = String(body.proxyId || 'auto').replace(/[^\w-]/g, '');
      if (seg[1] === 'connect' && m === 'POST') {
        const cleanSpec = spec ? { kind: spec.kind, host: spec.host, port: spec.port,
          user: spec.user, pass: spec.pass, ...(country ? { country } : {}) } : null;
        if (!serial) {
          if (!pname) return json(res, 400, { error: 'serial or instance name required' });
          let prof = loadProfile(pname);
          if (!prof) prof = spoof.normalizeProfile(spoof.profileFor(pname));
          prof.proxy = cleanSpec || Object.assign({ poolId: pid }, country ? { country } : {});
          if (body.syncCountry && country && spoof.countryInfo(country)) {
            prof = spoof.alignProfileCountry(prof, country);
          }
          saveProfile(pname, prof);
          return json(res, 200, { ok: true, connected: false, saved: true, host: cleanSpec ? cleanSpec.host : '',
            proxy_id: cleanSpec ? 'manual' : pid, country, note: 'Proxy saved; will auto-attach on start.' });
        }
        const args = spec
          ? ['emu.proxy_hold', 'connect', serial, '--b64', b64(spec), ...(country ? ['--country', country] : [])]
          : ['emu.proxy_hold', 'connect', serial, pid, ...(country ? ['--country', country] : [])];
        const out = await py(args);
        // Persist on the container's profile so a restart re-attaches the SAME
        // egress (a silent direct connection is an account-linking risk).
        if (out && out.connected && pname) {
          let prof = loadProfile(pname);
          if (prof) {
            const effCc = country || String(out.country || '').toLowerCase();
            const clean = cleanSpec ? Object.assign({}, cleanSpec, effCc ? { country: effCc } : {}) : null;
            prof.proxy = clean || Object.assign({ poolId: pid }, effCc ? { country: effCc } : {});
            if (body.syncCountry && effCc && spoof.countryInfo(effCc)) {
              prof = spoof.alignProfileCountry(prof, effCc);
              await applySpoofLive(serial, prof).catch(() => {});
              await realism.apply({ serial, container: pname, profile: prof }).catch(() => {});
              out.countrySynced = effCc;
            }
            saveProfile(pname, prof);
          }
        }
        return json(res, 200, out);
      }
      if (seg[1] === 'disconnect' && m === 'POST') {
        const out = serial ? await py(['emu.proxy_hold', 'disconnect', serial]) : { connected: false };
        if (pname) {
          const prof = loadProfile(pname);
          if (prof) { delete prof.proxy; saveProfile(pname, prof); }
        }
        return json(res, 200, out);
      }
      if (!serial) return json(res, 400, { error: 'serial required' });
    }
    // ---------- fleet-wide RAM / CPU ("assign resources to everything") ----------
    // `docker update` also works on stopped containers, so this is the single
    // place that keeps the whole fleet on the same perf floor. GET reports what
    // each container actually has plus the host-derived default; POST applies
    // to every IG instance (or a named subset) without touching miners.
    if (seg[0] === 'resources') {
      const list = await listInstances();
      if (m === 'GET') {
        const rows = [];
        for (const i of list) {
          let mem = 0, cpus = 0, swap = 0;
          try {
            const out = await run('docker', ['inspect', '-f',
              '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}} {{.HostConfig.MemorySwap}}', i.name], { timeout: 15000 });
            [mem, cpus, swap] = String(out).trim().split(/\s+/).map(Number);
          } catch (e) {}
          rows.push({ name: i.name, running: i.running,
            memMb: Math.round((mem || 0) / 1048576), cpus: cpus ? cpus / 1e9 : 0, swapMb: Math.round((swap || 0) / 1048576) });
        }
        return json(res, 200, { host: { memMb: hostMemMb(), cpus: hostCores(), dri: hasDri() },
          defaults: perfDefaults(), instances: rows });
      }
      const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
      const want = (Array.isArray(b.names) && b.names.length)
        ? list.filter(i => b.names.map(String).includes(i.name)) : list;
      const memMb = b.memory ? Math.max(512, Math.min(32768, parseInt(b.memory, 10) || 0)) : 0;
      const cpusN = b.cpus ? Math.max(1, Math.min(32, parseFloat(b.cpus) || 0)) : 0;
      if (!memMb && !cpusN) throw new Error('memory or cpus required');
      if (!want.length) throw new Error('no instances matched');
      const results = [];
      for (const i of want) {
        const args = ['update'];
        if (memMb) args.push('--memory', `${memMb}m`, '--memory-swap', `${memMb * 2}m`, '--memory-reservation', `${Math.round(memMb / 2)}m`);
        if (cpusN) args.push('--cpus', String(cpusN));
        await run('docker', [...args, i.name], { timeout: 60000 })
          .then(() => results.push({ name: i.name, ok: true }))
          .catch(e => results.push({ name: i.name, ok: false, error: e.message.split('\n')[0] }));
      }
      return json(res, 200, { ok: results.every(r => r.ok), applied: results.filter(r => r.ok).length,
        total: want.length, results,
        note: [memMb ? `memory ${memMb}m (swap ${memMb * 2}m)` : '', cpusN ? `cpus ${cpusN}` : ''].filter(Boolean).join(' · ') });
    }
    if (seg[0] === 'library' && m === 'GET') return json(res, 200, await scanLibrary());
    if (seg[0] === 'images' && m === 'GET') return json(res, 200, await listImages());
    if (seg[0] === 'system' && m === 'GET') {
      const toolList = ['docker', 'adb', 'scrcpy', 'unzip', 'lzip', 'git'];
      const [binder, ...toolBools] = await Promise.all([
        run('lsmod').then(o => /binder_linux/.test(o)).catch(() => false),
        ...toolList.map(t => run('which', [t]).then(() => true).catch(() => false)),
      ]);
      const tools = {};
      toolList.forEach((t, idx) => { tools[t] = toolBools[idx]; });
      return json(res, 200, { binder, tools, dataRoot: DATA_ROOT, mem: [os.totalmem(), os.freemem()], cpus: os.cpus().length,
        dri: hasDri(), defaults: perfDefaults(), gapps: Object.keys(GAPPS), android: ANDROID_VERSIONS });
    }
    if (seg[0] === 'build') {
      if (m === 'POST') return json(res, 200, startBuild(JSON.parse((await readBody(req, 1e6)).toString() || '{}')));
      if (m === 'GET') return json(res, 200, [...jobs.values()].reverse());
    }
    if (seg[0] === 'spoof' && seg[1] === 'presets' && m === 'GET') {
      return json(res, 200, { countries: spoof.COUNTRIES, presets: spoof.PRESETS, devices: spoof.DEVICES, defaults: spoof.defaultProfile() });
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
      if (only && fleet.isMinerName(only)) throw fleet.minerError(only);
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
          let keep = (insp.Config.Cmd || []).filter(a => /redroid_(width|height|dpi|fps|gpu_mode)/.test(a));
          {
            const g = presetFor(profile.build);
            const w = (g && g.width) || profile.build.width;
            const h = (g && g.height) || profile.build.height;
            const dpi = (g && g.dpi) || profile.build.dpi;
            const fps = Math.max(60, (g && g.fps) || profile.build.fps || 60);
            if (w && h && dpi) {
              keep = keep.filter(a => !/redroid_(width|height|dpi|fps)=/.test(a));
              keep.push(`androidboot.redroid_width=${w}`, `androidboot.redroid_height=${h}`,
                        `androidboot.redroid_dpi=${dpi}`, `androidboot.redroid_fps=${fps}`);
            }
          }
          const mem = insp.HostConfig.Memory, cpus = insp.HostConfig.NanoCpus;
          let mac = profile.net.mac || inspectMac(insp) || spoof.vendorMac(profile);
          if (isLocalMac(mac)) mac = spoof.vendorMac(profile);
          profile.net.mac = mac;
          saveProfile(i.name, profile);
          const args = ['create', '--privileged', '--restart', 'unless-stopped', '--name', i.name,
            '--label', LABEL, '--label', `ig.fp.seed=${i.name}`, '--label',
            `ig.fp.model=${String(profile.build.model || '').replace(/\s+/g, '_')}`,
            '-v', `${dataSrc}:/data`, '-p', `${port}:5555`, '--mac-address', mac];
          const lanNet = await ensureRedroidLan();
          if (lanNet) args.push('--network', lanNet);
          if (hasDri()) {
            args.push('--device', '/dev/dri');
            if (!keep.some(a => /redroid_gpu_mode=/.test(a))) keep.push('androidboot.redroid_gpu_mode=host');
          }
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
        if (url.searchParams.get('data') === '1' && inst.data.startsWith(DATA_ROOT)) {
          // The container writes /data as root, so a plain rm as the dashboard user hits EACCES: let a throwaway
          // root container empty it first, then remove what is left.
          await run('docker', ['run', '--rm', '-v', `${inst.data}:/d`, 'alpine:latest', 'sh',
            '-c', 'rm -rf /d/* /d/.[!.]* 2>/dev/null; true'], { timeout: 120000 }).catch(() => {});
          fs.rmSync(inst.data, { recursive: true, force: true });
        }
        return json(res, 200, { ok: true });
      }
      const inst = await getInstance(name);
      if (m === 'POST' && ['start', 'stop', 'restart'].includes(act)) {
        if (act !== 'stop') await requireBinder();
        if ((act === 'stop' || act === 'restart') && inst.serial) {
          await new Promise((resolve) => {
            execFile(ctx.PYTHON_BIN, ['-m', 'emu.proxy_hold', 'disconnect', inst.serial],
              { cwd: ctx.ROOT_DIR, timeout: 15000, env: Object.assign({}, process.env, { PYTHONPATH: ctx.ROOT_DIR }) },
              () => resolve());
          });
        }
        await run('docker', [act, name], { timeout: 60000 });
        if (act !== 'stop') {
          setTimeout(() => armTun(name), 3000);
          setTimeout(() => armTun(name), 15000);
          setTimeout(() => run('adb', ['connect', inst.serial]).catch(() => {}), 6000);
          // Re-apply LIVE spoof props after every (re)start — boot wipes setprops —
          // then re-attach any saved proxy (or clear stale proxy settings).
          const prof = loadProfile(name);
          setTimeout(async () => {
            if (await waitBoot(inst.serial, 40)) {
              if (prof) {
                await applySpoofLive(inst.serial, prof).catch(() => {});
                await realism.apply({ serial: inst.serial, container: name, profile: prof }).catch(() => {});
              }
              await tuneLive(inst.serial).catch(() => {});
              await reconcileProxyOnBoot(ctx, inst.serial, prof).catch(() => {});
            }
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
      if (m === 'POST' && act === 'realism') {
        // Re-apply the surfaces props cannot reach (/proc, wlan0, display,
        // hostname, battery, resetprop, boot-persist). Idempotent: safe to call after every boot.
        if (!(inst.running && inst.adb)) return json(res, 400, { error: 'instance not running/connected' });
        let prof = loadProfile(name);
        if (!prof) {
          prof = spoof.normalizeProfile(spoof.profileFor(name));
          saveProfile(name, prof);
        }
        const applied = await realism.apply({ serial: inst.serial, container: name, profile: prof });
        return json(res, 200, { ok: true, applied });
      }
      if (m === 'GET' && act === 'trust') {
        if (!(inst.running && inst.adb)) return json(res, 400, { error: 'instance not running/connected' });
        const rep = await new Promise((resolve) => {
          execFile(ctx.PYTHON_BIN, ['-m', 'emu.trust', inst.serial, '--json'],
            { cwd: ctx.ROOT_DIR, timeout: 35000, env: Object.assign({}, process.env, { PYTHONPATH: ctx.ROOT_DIR }) },
            (err, out) => {
              try { resolve(JSON.parse(String(out || '').trim())); }
              catch { resolve({ error: (err && err.message) || 'trust check failed' }); }
            });
        });
        return json(res, 200, rep);
      }
      if (m === 'POST' && act === 'recreate') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        let prof = loadProfile(name);
        if (!prof) {
          prof = spoof.normalizeProfile(spoof.profileFor(name));
          saveProfile(name, prof);
        }
        const r = await recreateContainer(name, inst, prof, { bake: b.bake !== false, start: b.start !== false, ctx });
        return json(res, 200, { ok: true, ...r, note: 'Container recreated on redroid-lan + /dev/dri (/data preserved).' });
      }
      if (m === 'GET' && act === 'identity') {
        // Live truth, not the stored profile: this is what an SDK would read.
        if (!(inst.running && inst.adb)) return json(res, 200, { error: 'instance not running/connected' });
        const stored = loadProfile(name) || spoof.defaultProfile();
        const report = await audit.liveAudit(adbShell, inst.serial, stored);
        report.container = { name, image: inst.image, bootArgs: (inst.args || []).length };
        return json(res, 200, report);
      }
      if (m === 'POST' && act === 'country') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const target = b.country || b.target || b.presetId || b.iso;
        if (!target) return json(res, 400, { error: 'country or presetId required' });
        const existing = loadProfile(name) || spoof.profileFor(name);
        const profile = spoof.alignProfileCountry(existing, target, {
          carrierId: b.carrierId,
          deviceId: b.deviceId,
          rerollSim: b.rerollSim !== false,
          rerollIds: Boolean(b.rerollIds),
        });
        saveProfile(name, profile);
        let log = [], applied = null;
        if (inst.running && inst.adb && b.applyLive !== false) {
          await run('adb', ['connect', inst.serial]).catch(() => {});
          log = await applySpoofLive(inst.serial, profile);
          applied = await realism.apply({ serial: inst.serial, container: name, profile }).catch(() => null);
        }
        const bootWant = spoof.bootArgs(profile);
        const cmd = (inst.args || []).join(' ');
        const bootPending = bootWant.filter(a => !cmd.includes(a));
        return json(res, 200, { ok: true, profile, log, realism: applied, bootPending });
      }
      if (m === 'POST' && act === 'spoof') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const existing = loadProfile(name);
        const raw = Object.assign({}, b.profile || b);
        if (existing && existing.proxy && !raw.proxy) raw.proxy = existing.proxy;
        const profile = spoof.normalizeProfile(raw);
        const errs = spoof.validateProfile(profile);
        if (errs.length) throw new Error(errs[0]);
        saveProfile(name, profile);
        let log = [];
        if (inst.running && inst.adb && b.applyLive !== false) {
          await run('adb', ['connect', inst.serial]).catch(() => {});
          log = await applySpoofLive(inst.serial, profile);
          await realism.apply({ serial: inst.serial, container: name, profile }).catch(() => {});
        }
        const bootWant = spoof.bootArgs(profile);
        const cmd = (inst.args || []).join(' ');
        const bootPending = bootWant.filter(a => !cmd.includes(a));
        return json(res, 200, { ok: true, profile, log, bootPending, note: bootPending.length ? 'IMEI/build/serial need Recreate to take effect (LIVE props already applied).' : 'All LIVE props applied.' });
      }
      // "Wipe data": every user app's data (+ browsers / WebView / sdcard app data) cleared, device identity KEPT.
      if (m === 'POST' && act === 'wipe') {
        if (!(inst.running && inst.adb)) throw new Error('instance must be running with adb online');
        const done = await wipeApps(inst.serial);
        return json(res, 200, { ok: true, wiped: done.length, apps: done });
      }
      if (m === 'POST' && act === 'tune') {
        const out = [await tuneContainer(name)];
        if (inst.running && inst.adb) out.push(...await tuneLive(inst.serial));
        return json(res, 200, { ok: true, log: out });
      }
      if (m === 'POST' && act === 'spoof-randomize') {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const cur = loadProfile(name) || spoof.defaultProfile();
        if (b.sim !== false) {
          cur.sim.msin = spoof.randomMsin(cur.sim.mnc, cur.sim.mcc);
          cur.sim.imsi = cur.sim.mcc + cur.sim.mnc + cur.sim.msin;
          cur.sim.iccid = spoof.randomIccid(cur.sim.iso, cur.sim.mnc);
          cur.sim.phone = spoof.randomPhone(cur.sim.iso);
        }
        if (b.ids !== false) {
          cur.ids.imei = spoof.randomImei();
          cur.ids.imei2 = spoof.randomImei();
          cur.ids.androidId = spoof.randHex(16);
          cur.ids.serialno = spoof.serialFor((cur.build || {}).brand, Math.floor(Math.random() * 1e9));
        }
        saveProfile(name, cur);
        let log = [];
        if (inst.running && inst.adb) {
          log = await applySpoofLive(inst.serial, cur).catch(e => ['! ' + e.message]);
          await realism.apply({ serial: inst.serial, container: name, profile: cur }).catch(() => {});
        }
        const bootWant = spoof.bootArgs(cur);
        const cmd = (inst.args || []).join(' ');
        return json(res, 200, { ok: true, profile: cur, log, bootPending: bootWant.filter(a => !cmd.includes(a)) });
      }
      if (m === 'POST' && act === 'spoof-recreate') {
        // Rebuild the container with new BOOT props, keeping /data + port + image.
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const existing = loadProfile(name);
        const raw = b.profile ? Object.assign({}, b.profile) : (existing || spoof.defaultProfile());
        if (existing && existing.proxy && !raw.proxy) raw.proxy = existing.proxy;
        const profile = spoof.normalizeProfile(raw);
        const errs = spoof.validateProfile(profile);
        if (errs.length) throw new Error(errs[0]);
        saveProfile(name, profile);
        // Default ON: the cmdline cannot carry build.description/build.date,
        // so an un-baked recreate leaves the stock redroid description.
        const wantBake = (b.bake === undefined ? true : (b.bake === true || b.bake === '1'));
        const r = await recreateContainer(name, inst, profile, { bake: wantBake, start: b.start !== false, ctx });
        if (!r.started) {
          return json(res, 200, { ok: true, started: false, image: r.image,
            note: 'Container redefined with the baked identity image (not started). Identity applies on next start.' });
        }
        return json(res, 200, { ok: true, started: true, image: r.image,
          note: 'Container recreated with new BOOT props; LIVE props re-apply after boot (~15s).' });
      }
      // One-button reset: every app's data gone + a brand-new phone identity.
      // `new-identity` is kept as an alias so old callers (scripts, saved bulk
      // actions) get the full reset instead of the old SIM-only rotation.
      if (m === 'POST' && (act === 'reset' || act === 'new-identity')) {
        const b = JSON.parse((await readBody(req, 1e6)).toString() || '{}');
        const r = await resetDevice(name, inst, { bake: b.bake !== false });
        return json(res, 200, {
          ok: true, reset: true,
          wiped: r.wiped.done.length, apps: r.wiped.done.slice(0, 40),
          failed: r.wiped.failed.slice(0, 10),
          model: r.profile.build.model, image: r.image,
          profile: r.profile,
          note: 'All app data cleared (IG, browsers, WARP, GMS/GAID). New device identity '
            + `${r.profile.build.model}: MAC / serial / IMEI / SIM / ANDROID_ID / fingerprint rotated. `
            + 'Rebooted; LIVE props re-apply after boot (~15s).',
        });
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
module.exports.resetDevice = resetDevice;
module.exports.listInstances = listInstances;
