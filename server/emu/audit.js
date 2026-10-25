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

async function liveAudit(adbShell, serial, profile) {
  const out = await adbShell(serial, 'getprop', { timeout: 60000 });
  const props = parseGetprop(out);
  const report = audit(props);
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
