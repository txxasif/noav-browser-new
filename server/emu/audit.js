// server/emu/audit.js — live identity audit of a running instance.
//
// The dashboard's `doctor` scores a PROFILE (what we intend); this scores what
// the device actually reports. That distinction caught the real failure: a
// container whose profile was perfect but whose image still answered
// `ro.build.description=redroid_x86_64-userdebug … test-keys` and
// `ro.product.vendor.model=redroid13_x86_64`.
//
// Mirrors emu/fingerprint.py:audit so the Python pipeline and the JS dashboard
// agree on what a "clean" device is.
'use strict';

const spoof = require('./spoof');

// Markers of a stock container. They must never appear outside the hardware
// props below.
const TELLS = ['redroid', 'test-keys', 'userdebug', 'goldfish', 'qemu', 'eng.'];

// Hardware facts this platform cannot fake: reported as residual, never fatal.
// `ro.hardware*` must stay cartesian or EGL/gralloc fail to initialise.
const RESIDUAL_KEYS = new Set([
  'ro.hardware', 'ro.hardware.egl', 'ro.hardware.gralloc', 'ro.hardware.vulkan',
  'ro.boot.hardware', 'ro.product.cpu.abilist', 'ro.product.cpu.abilist32',
  'ro.product.cpu.abilist64',
]);

// init copies every androidboot.* into ro.boot.*, so the display geometry we
// must pass to Redroid is always visible. Unfixable without patching init.
const RESIDUAL_PREFIXES = ['ro.boot.redroid', 'ro.redroid'];

function parseGetprop(out) {
  const props = {};
  for (const raw of String(out || '').split('\n')) {
    const line = raw.trim();
    if (!line.startsWith('[') || !line.includes(']: [')) continue;
    const idx = line.indexOf(']: [');
    props[line.slice(1, idx).trim()] = line.slice(idx + 4).replace(/\]$/, '').trim();
  }
  return props;
}

const PARTITIONS = ['system', 'system_ext', 'product', 'vendor', 'odm',
  'system_dlkm', 'vendor_dlkm', 'odm_dlkm'];

function audit(props) {
  const tells = [];
  const residuals = [];
  for (const [key, value] of Object.entries(props)) {
    const low = String(value).toLowerCase();
    if (RESIDUAL_KEYS.has(key) || RESIDUAL_PREFIXES.some(p => key.startsWith(p))) {
      if (TELLS.some(t => low.includes(t))) residuals.push(`${key}=${value}`);
      else if (RESIDUAL_PREFIXES.some(p => key.startsWith(p))) residuals.push(`${key}=${value}`);
      continue;
    }
    const hit = TELLS.find(t => low.includes(t));
    if (hit) tells.push(`${key}=${value}`);
  }

  const faults = [];
  const date = props['ro.build.date'] || '';
  const epoch = props['ro.build.date.utc'] || '';
  if (date) {
    const want = spoof.epochOf(date);
    if (!want) faults.push(`ro.build.date is unparseable: ${date}`);
    else if (epoch && want !== String(epoch)) {
      faults.push(`ro.build.date.utc=${epoch} contradicts ro.build.date=${date}`);
    }
  }
  const patch = props['ro.build.version.security_patch'] || '';
  const builtEpoch = spoof.epochOf(date);
  if (patch && builtEpoch) {
    const builtDay = new Date(+builtEpoch * 1000).toISOString().slice(0, 10);
    if (patch > builtDay) faults.push(`security_patch ${patch} is after build date ${date}`);
  }
  const models = new Set();
  for (const p of PARTITIONS) {
    const v = props[`ro.product.${p}.model`];
    if (v) models.add(v);
  }
  if (models.size > 1) {
    faults.push(`ro.product.<partition>.model disagree: ${[...models].sort().join(' / ')}`);
  }
  // A fingerprint whose parts contradict the model/brand is trivially detectable.
  const fp = props['ro.build.fingerprint'] || '';
  const model = props['ro.product.model'] || '';
  const device = props['ro.product.device'] || '';
  if (fp && model) {
    const brandInFp = fp.split('/')[0] || '';
    const brand = props['ro.product.brand'] || '';
    if (brand && brandInFp.toLowerCase() !== brand.toLowerCase()) {
      faults.push(`fingerprint brand ${brandInFp} != ro.product.brand ${brand}`);
    }
    if (device && !fp.toLowerCase().includes(device.toLowerCase())) {
      faults.push('fingerprint does not mention ro.product.device');
    }
  }
  // Coherence surface: values a fingerprinting SDK cross-checks in one pass.
  if (Object.keys(props).length) {
    if (!props['ro.product.first_api_level']) {
      faults.push('ro.product.first_api_level missing (retail devices report it)');
    }
    if (!props['ro.vendor.build.security_patch']) faults.push('ro.vendor.build.security_patch missing');
    const abi = props['ro.product.cpu.abi'] || '';
    if (abi.includes('x86') || (props['ro.product.cpu.abilist'] || '').includes('x86')) {
      faults.push(`ABI ${abi} is x86 on a handset fingerprint`);
    }
    if (props['ro.debuggable'] === '1' && props['ro.build.type'] === 'user') {
      faults.push('ro.debuggable=1 on a user/release-keys build');
    }
    const host = props['net.hostname'] || '';
    if (host.startsWith('android-') && host.length !== 'android-'.length + 16) {
      faults.push(`net.hostname ${host} is not android-<16 hex>`);
    }
  }
  // residuals are structural (host kernel, cartesian EGL): note, don't double-penalise
  const score = Math.max(0, 100 - 25 * tells.length - 5 * faults.length - residuals.length);
  return { score, tells, faults, residuals };
}

// The profile's own claims, checked against the live props.
function mismatchesAgainst(props, profile) {
  const b = (profile && profile.build) || {};
  const ids = (profile && profile.ids) || {};
  const want = {
    'ro.product.model': b.model,
    'ro.product.brand': (b.brand || '').toLowerCase(),
    'ro.product.manufacturer': b.manufacturer,
    'ro.product.device': b.device,
    'ro.build.fingerprint': b.fingerprint,
    'ro.build.description': b.description,
    'ro.build.date': b.buildDate,
    'ro.build.version.security_patch': b.securityPatch,
    'ro.serialno': ids.serialno,
  };
  const bad = [];
  for (const [key, value] of Object.entries(want)) {
    if (!value) continue;
    const live = props[key];
    if (live === undefined) continue;
    // brand is stored capitalised in the profile, lowercase in the prop
    if (key === 'ro.product.brand') {
      if (String(live).toLowerCase() !== String(value).toLowerCase()) {
        bad.push({ key, want: value, got: live });
      }
      continue;
    }
    if (String(live) !== String(value)) bad.push({ key, want: value, got: live });
  }
  return bad;
}

// Everything a device-fingerprinting SDK reads WITHOUT the framework. A prop
// audit is blind to all of it: a device can score 100 on props and still
// report the host Ubuntu kernel, an Intel CPU, no wlan0 and no sensors.
const PROBE = [
  'echo @@kernel; head -c 200 /proc/version',
  'echo @@cpu; grep -E "model name|CPU implementer" /proc/cpuinfo | head -2',
  'echo @@links; ip -o link | cut -d: -f2',
  'echo @@w4; ip -4 -o addr show wlan0',
  'echo @@conn; dumpsys connectivity 2>/dev/null | grep -m1 NetworkAgentInfo',
  'echo @@size; wm size; wm density',
  'echo @@mode; dumpsys display 2>/dev/null | grep -m1 DisplayDeviceInfo',
  'echo @@sensors; dumpsys sensorservice 2>/dev/null | head -2',
  'echo @@cams; dumpsys media.camera 2>/dev/null | grep -m1 "Number of camera devices"',
  'echo @@gms; pm list packages com.google.android.gms',
  'echo @@tele; dumpsys telephony.registry 2>/dev/null | grep -m1 mServiceState',
  'echo @@subs; dumpsys isub 2>/dev/null | grep -m1 defaultSubId',
  'echo @@gles; dumpsys SurfaceFlinger 2>/dev/null | grep -m1 GLES:',
].join('; ');

function parseSections(out) {
  const sections = {};
  let cur = '';
  for (const line of String(out || '').split('\n')) {
    const m = line.match(/^@@(\w+)\s*$/);
    if (m) { cur = m[1]; sections[cur] = []; continue; }
    if (cur) sections[cur].push(line);
  }
  for (const k of Object.keys(sections)) sections[k] = sections[k].join('\n').trim();
  return sections;
}

function deepFaults(sections, props, profile) {
  const faults = [];
  const kernel = sections.kernel || '';
  if (kernel && /ubuntu|debian|generic|x86_64/i.test(kernel)) {
    faults.push(`/proc/version is the host kernel: ${kernel.slice(0, 70)}`);
  }
  const cpu = sections.cpu || '';
  if (/model name/i.test(cpu)) faults.push(`/proc/cpuinfo is a desktop CPU: ${cpu.split('\n')[0].slice(0, 60)}`);
  const links = sections.links || '';
  if (links && !/wlan0/.test(links)) faults.push(`no wlan0 (interfaces: ${links.replace(/\s+/g, ' ').trim()})`);
  else if (links && !/inet /.test(sections.w4 || '')) {
    faults.push('wlan0 has no IPv4 address (a phone\'s Wi-Fi interface does)');
  }
  const conn = sections.conn || '';
  if (/Transports: ETHERNET/.test(conn)) {
    faults.push('ConnectivityManager reports ETHERNET (phones report WIFI)');
  }
  const gw = (conn.match(/0\.0\.0\.0\/0 -> ([0-9.]+)/) || [])[1];
  if (gw && /^172\.(1|2|3)/.test(gw)) {
    faults.push(`default gateway ${gw} is a Docker bridge, not a LAN router`);
  }
  const sensors = sections.sensors || '';
  if (/No Sensors on the device|devInitCheck : -19/.test(sensors)) {
    faults.push('no sensors: SensorManager reports an empty list');
  }
  const cams = sections.cams || '';
  if (/Number of camera devices: 0/.test(cams)) faults.push('no camera devices (CameraManager sees none)');
  if (!/com\.google\.android\.gms/.test(sections.gms || '')) {
    faults.push('no com.google.android.gms (a retail handset ships it)');
  }
  const mode = sections.mode || '';
  const fps = (mode.match(/fps=([\d.]+)/) || [])[1];
  if (fps && parseFloat(fps) < 50) faults.push(`display mode runs at ${fps} Hz (phones are 60-120)`);
  const b = (profile && profile.build) || {};
  const size = sections.size || '';
  if (b.width && b.height && !size.includes(`${b.width}x${b.height}`)) {
    faults.push(`screen ${size.split('\n')[0].slice(0, 30)} != model panel ${b.width}x${b.height}`);
  }
  const tele = sections.tele || '';
  // Only a REAL registration claim contradicts OUT_OF_SERVICE. `gsm.network.type`
  // is `Unknown` on every stock Redroid, so testing it for "non-empty" flagged
  // the honest state as a mismatch.
  if (/OUT_OF_SERVICE/.test(tele) && /^(LTE|NR|HSPA|UMTS|EDGE|GPRS|CDMA|EVDO|5G|4G|3G)/i.test(props['gsm.network.type'] || '')) {
    faults.push('props advertise a mobile network but TelephonyManager reports OUT_OF_SERVICE');
  }
  // SIM identity props cannot be backed by the framework (no RIL): report the
  // split so it is never mistaken for a working SIM. A hook closes it, not a prop.
  if (props['gsm.sim.state'] && /defaultSubId=-1/.test(sections.subs || '')) {
    faults.push(`SIM identity is props-only (gsm.sim.state=${props['gsm.sim.state']}) but TelephonyManager has no subscription`);
  }
  const gles = sections.gles || '';
  if (/SwiftShader|0x0000C0DE/i.test(gles)) faults.push('GLES renderer is SwiftShader (software rasterizer)');
  return faults;
}

async function liveAudit(adbShell, serial, profile) {
  const out = await adbShell(serial, 'getprop', { timeout: 60000 });
  const props = parseGetprop(out);
  const report = audit(props);
  // Deep probes are best-effort: an adb hiccup must not fail the whole audit.
  let sections = {};
  try {
    sections = parseSections(await adbShell(serial, PROBE, { timeout: 90000 }));
    const deep = deepFaults(sections, props, profile);
    report.faults = report.faults.concat(deep);
    report.score = Math.max(0, 100 - 25 * report.tells.length - 5 * report.faults.length
      - report.residuals.length);
    report.probes = sections;
  } catch (e) { /* keep the prop-only report */ }
  const mismatches = profile ? mismatchesAgainst(props, profile) : [];
  return {
    ...report,
    mismatches,
    // enough to render a table without shipping the whole 600-prop dump
    key: {
      model: props['ro.product.model'] || '',
      brand: props['ro.product.brand'] || '',
      device: props['ro.product.device'] || '',
      fingerprint: props['ro.build.fingerprint'] || '',
      description: props['ro.build.description'] || '',
      flavor: props['ro.build.flavor'] || '',
      buildUser: props['ro.build.user'] || '',
      buildHost: props['ro.build.host'] || '',
      date: props['ro.build.date'] || '',
      dateUtc: props['ro.build.date.utc'] || '',
      patch: props['ro.build.version.security_patch'] || '',
      tags: props['ro.build.tags'] || '',
      serial: props['ro.serialno'] || '',
      bootSerial: props['ro.boot.serialno'] || '',
      hardware: props['ro.hardware'] || '',
      abi: props['ro.product.cpu.abilist'] || '',
      kernel: props['ro.kernel.version'] || '',
    },
  };
}

module.exports = { audit, liveAudit, parseGetprop, mismatchesAgainst, TELLS, RESIDUAL_KEYS };
