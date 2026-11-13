'use strict';
// realism.js — the dashboard half of emu/realism.py.
//
// Props decide what `android.os.Build` says. They do not change the host
// kernel string in /proc/version, the Intel CPU in /proc/cpuinfo, the absence
// of wlan0, a 30 Hz display mode or a 6-hex hostname — all of which a
// device-fingerprinting SDK reads without touching the framework.
//
// Every function here is idempotent and never throws: a failed bind mount must
// not stop a container from starting.

const { execFile } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

let CATALOGUE = { socs: {} };
try {
  CATALOGUE = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'emu', 'devices.json'), 'utf8'));
} catch (e) { /* catalogue optional here: audit reports it instead */ }

const REMOTE_DIR = '/data/.realism';
const CPU_FEATURES = 'fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm lrcpc dcpop asimddp';

function sh(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    execFile(cmd, args, { timeout: opts.timeout || 60000, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
      (err, stdout, stderr) => resolve({ code: err ? (err.code || 1) : 0, out: String(stdout || ''), err: String(stderr || '') }));
  });
}

const dockerExec = (container, cmd, stdin) => new Promise((resolve) => {
  const child = execFile('docker', ['exec', '-i', container, 'sh', '-c', cmd],
    { timeout: 60000, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
    (err, stdout, stderr) => resolve({ code: err ? (err.code || 1) : 0, out: String(stdout || ''), err: String(stderr || '') }));
  if (stdin !== undefined) { child.stdin.end(stdin); }
});

const adb = (serial, args, timeout = 20000) => sh('adb', ['-s', serial, ...args], { timeout });
const adbShell = (serial, cmd, timeout = 20000) => adb(serial, ['shell', cmd], timeout);

// ---------------------------------------------------------------- /proc
function cpuinfoFor(build) {
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const cores = soc.cores || [{ part: '0xd05', variant: '0x1', count: 8 }];
  const out = [];
  let n = 0;
  for (const c of cores) {
    for (let i = 0; i < (c.count || 1); i++) {
      out.push(
        `processor\t: ${n}`, 'BogoMIPS\t: 38.40', `Features\t: ${CPU_FEATURES}`,
        'CPU implementer\t: 0x41', 'CPU architecture: 8',
        `CPU variant\t: ${c.variant || '0x1'}`, `CPU part\t: ${c.part || '0xd05'}`,
        'CPU revision\t: 1', '');
      n++;
    }
  }
  return out.join('\n') + '\n';
}

function versionFor(build) {
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const kernel = soc.kernel || '5.10.107-android13-8-00019-g0000000000-ab9967125';
  return `Linux version ${kernel} (build-user@build-host) (Android (8508608, based on r450784e) clang version 14.0.7) #1 SMP PREEMPT Wed Aug 9 10:22:31 UTC 2023\n`;
}

async function applyProc(container, build, log) {
  const applied = [];
  if (!container) return applied;
  const want = versionFor(build);
  const token = want.split('Linux version ')[1].split(' ')[0];
  const cur = await dockerExec(container, 'head -c 200 /proc/version');
  if (!cur.out.includes(token)) {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/version`, want);
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/version /proc/version`)).code === 0) {
      applied.push('proc:version');
    }
  }
  const coreCount = await dockerExec(container, "grep -c 'CPU implementer' /proc/cpuinfo");
  if (coreCount.out.trim() === '0' || coreCount.out.trim() === '') {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/cpuinfo`, cpuinfoFor(build));
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/cpuinfo /proc/cpuinfo`)).code === 0) {
      applied.push('proc:cpuinfo');
    }
  }
  if (applied.length && log) log('realism: ' + applied.join(', '));
  return applied;
}

// ---------------------------------------------------------------- wlan0
// Same derivation as emu/fingerprint.py:mac_for — the dashboard and the
// pipeline must not hand one device two different Wi-Fi MACs.
function macFor(build, profile) {
  const ouis = (build.macOui && build.macOui.length) ? build.macOui : ['3c:28:6d'];
  const serial = String((profile.ids || {}).serialno || build.device || 'x');
  const h = crypto.createHash('sha256').update(serial).digest();
  const oui = ouis[h.readUInt32BE(0) % ouis.length];
  const tail = crypto.createHash('sha256').update(serial + '|wlan').digest('hex').slice(0, 6);
  return `${oui}:${tail.slice(0, 2)}:${tail.slice(2, 4)}:${tail.slice(4, 6)}`.toLowerCase();
}

function lanIpFor(profile) {
  const serial = String((profile.ids || {}).serialno || 'x');
  const h = crypto.createHash('sha256').update(serial + '|lan').digest('hex');
  const thirds = [0, 1, 4, 8, 16, 20, 50, 100];
  const third = thirds[parseInt(h.slice(0, 2), 16) % thirds.length];
  const fourth = 20 + (parseInt(h.slice(2, 4), 16) % 230);
  return `192.168.${third}.${fourth}`;
}

async function applyWlan(container, build, profile, log) {
  if (!container) return [];
  const applied = [];
  const cur = await dockerExec(container, 'ip -o link show wlan0 2>/dev/null');
  if (!(cur.code === 0 && cur.out.trim())) {
    const mac = macFor(build, profile);
    const cmd = `ip link add wlan0 type dummy && ip link set wlan0 address ${mac} && ip link set wlan0 up`;
    if ((await dockerExec(container, cmd)).code === 0) {
      applied.push('wlan0');
      if (log) log(`realism: wlan0 ${mac}`);
    }
  }
  const addr = await dockerExec(container, 'ip -4 -o addr show wlan0 2>/dev/null');
  if (!/\binet\s+\d/.test(addr.out)) {
    const ip = lanIpFor(profile);
    const add = await dockerExec(container, `ip addr add ${ip}/24 dev wlan0`);
    if (add.code === 0) {
      applied.push(`wlan0-ip=${ip}`);
      if (log) log(`realism: wlan0 ${ip}`);
    } else if (log) {
      log(`realism: wlan0 addr add failed (${add.err.trim().slice(0, 120)})`);
    }
  }
  return applied;
}

// ---------------------------------------------------------------- display
async function applyScreen(serial, build, log) {
  const applied = [];
  if (!serial || !build.width || !build.height) return applied;
  const size = await adbShell(serial, 'wm size');
  const want = `${build.width}x${build.height}`;
  if (!size.out.includes(want)) { await adbShell(serial, `wm size ${want}`, 30000); applied.push(`size=${want}`); }
  if (build.dpi) {
    const dens = await adbShell(serial, 'wm density');
    if (!dens.out.includes(String(build.dpi))) {
      await adbShell(serial, `wm density ${build.dpi}`, 30000);
      applied.push(`density=${build.dpi}`);
    }
  }
  const peak = Math.max(60, build.fps || 60);
  await adbShell(serial, `settings put system peak_refresh_rate ${peak}`);
  await adbShell(serial, `settings put system min_refresh_rate ${peak > 60 ? 60 : peak}`);
  if (applied.length && log) log('realism: display ' + applied.join(', '));
  return applied;
}

async function applyHostname(serial, profile, log) {
  const want = (profile.net || {}).hostname;
  if (!serial || !want) return [];
  const cur = await adbShell(serial, 'getprop net.hostname');
  if (cur.out.trim() === want) return [];
  await adbShell(serial, `setprop net.hostname ${want}`);
  if (log) log('realism: hostname ' + want);
  return ['hostname'];
}

// `container` may be omitted: resolved from the published adb port.
async function containerFor(serial) {
  if (!serial || !serial.includes(':')) return null;
  const port = serial.split(':').pop();
  const ps = await sh('docker', ['ps', '-aq'], { timeout: 20000 });
  const ids = ps.out.split(/\s+/).filter(Boolean);
  if (!ids.length) return null;
  const fmt = '{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}{{(index . 0).HostPort}}{{end}}';
  const ins = await sh('docker', ['inspect', '--format', fmt, ...ids], { timeout: 30000 });
  for (const line of ins.out.split('\n')) {
    const [name, hostPort] = line.trim().split(/\s+/);
    if (name && hostPort === port) return name.replace(/^\//, '');
  }
  return null;
}

async function apply({ serial, container, profile, log = console.log }) {
  const out = { proc: [], wlan: [], display: [], net: [] };
  try {
    if (!profile || !profile.build) return out;
    const box = container || await containerFor(serial);
    out.proc = await applyProc(box, profile.build, log);
    out.wlan = await applyWlan(box, profile.build, profile, log);
    out.display = await applyScreen(serial, profile.build, log);
    out.net = await applyHostname(serial, profile, log);
  } catch (e) {
    if (log) log('realism: ' + e.message);
  }
  return out;
}

module.exports = { apply, applyProc, applyWlan, applyScreen, applyHostname,
  containerFor, cpuinfoFor, versionFor, macFor, lanIpFor, REMOTE_DIR };
