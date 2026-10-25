// server/emu/bake.js — bake a device identity INTO a Redroid image.
//
// WHY: `docker run <image> ro.build.description=...` cannot carry values with
// spaces (the kernel cmdline splits on whitespace), so the two loudest remaining
// tells survive every spoof: `ro.build.description` still says
// "redroid_x86_64-userdebug … test-keys" and `ro.build.date` is the image build
// date (2024-05-27), contradicting the security patch we advertise.
//
// This derives an image where those props are correct: it creates a container,
// rewrites the identity keys inside all 8 build.prop partitions (system,
// product, system_ext, system_dlkm, vendor, odm, odm_dlkm, vendor_dlkm), and
// commits. Verified: the derived image boots and reports
//   description = "mojito-user 13 … release-keys"
//   date        = "Wed Oct 11 08:21:44 UTC 2023"
//   type=user, debuggable=1  (adb root keeps working)
// while the per-instance values (IMEI, serial, MAC) stay on the cmdline.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile } = require('child_process');
// single source for the OEM-timezone epoch (KST/CST/CDT are unparseable by Date)
const spoof = require('./spoof');

const run = (cmd, args, timeout = 180000) => new Promise((resolve, reject) => {
  execFile(cmd, args, { maxBuffer: 16 * 1024 * 1024, timeout, encoding: 'utf8' },
    (err, stdout, stderr) => err ? reject(new Error(String(stderr || '').trim() || err.message)) : resolve(stdout));
});

// Every partition init may read: it resolves an unscoped prop as
// odm > vendor > product > system_ext > system, which is why patching only
// /system/build.prop changes nothing that Build.* reports.
const PROP_FILES = [
  '/system/build.prop',
  '/system/product/etc/build.prop',
  '/system/system_ext/etc/build.prop',
  '/system/system_dlkm/etc/build.prop',
  '/vendor/build.prop',
  '/vendor/odm/etc/build.prop',
  '/vendor/odm_dlkm/etc/build.prop',
  '/vendor/vendor_dlkm/etc/build.prop',
];

// Partitions init consults. An unscoped prop resolves odm > vendor > product
// > system_ext > system, and each partition also mirrors its own
// ro.product.<p>.* / ro.<p>.build.* copies — apps read those directly, so a
// patch that only rewrites the unscoped keys leaves redroid13_x86_64 visible
// in five places (verified live).
const PARTITIONS = ['system', 'system_ext', 'product', 'vendor', 'odm',
  'system_dlkm', 'vendor_dlkm', 'odm_dlkm'];

function epochOf(dateStr) {
  const v = spoof.epochOf(dateStr);
  return v || undefined;
}

function identityKeys(profile) {
  const b = profile.build || {};
  const brand = (b.brand || '').toLowerCase();
  const device = b.device;
  const keys = {
    'ro.build.description': b.description,
    'ro.build.date': b.buildDate,
    'ro.build.date.utc': b.buildDateUtc || epochOf(b.buildDate),
    'ro.build.fingerprint': b.fingerprint,
    'ro.build.id': b.buildId,
    'ro.build.display.id': b.displayId,
    'ro.build.version.incremental': b.displayId,
    'ro.build.version.security_patch': b.securityPatch,
    'ro.build.tags': b.tags || 'release-keys',
    'ro.build.type': b.type || 'user',
    // The emulator build identity. Real devices report
    //   flavor = mojito-user   user = android-build   host = abfarm
    // and Redroid reports redroid_x86_64-userdebug / frank / build1.
    'ro.build.flavor': b.flavor || `${device}-user`,
    'ro.build.user': b.buildUser || 'android-build',
    'ro.build.host': b.buildHost || 'abfarm',
    'ro.build.characteristics': b.characteristics || 'default',
    'ro.product.brand': brand,
    'ro.product.manufacturer': b.manufacturer,
    'ro.product.model': b.model,
    'ro.product.device': device,
    'ro.product.name': b.product || device,
    'ro.build.product': device,
  };
  // Per-partition mirrors (ro.product.<p>.model, ro.<p>.build.fingerprint, …)
  for (const part of PARTITIONS) {
    keys[`ro.product.${part}.brand`] = brand;
    keys[`ro.product.${part}.manufacturer`] = b.manufacturer;
    keys[`ro.product.${part}.model`] = b.model;
    keys[`ro.product.${part}.device`] = device;
    keys[`ro.product.${part}.name`] = b.product || device;
    keys[`ro.${part}.build.fingerprint`] = b.fingerprint;
    keys[`ro.${part}.build.tags`] = b.tags || 'release-keys';
    keys[`ro.${part}.build.version.incremental`] = b.displayId;
    keys[`ro.${part}.build.type`] = b.type || 'user';
    keys[`ro.${part}.build.id`] = b.buildId;
    keys[`ro.${part}.build.date`] = b.buildDate;
    keys[`ro.${part}.build.date.utc`] = b.buildDateUtc || epochOf(b.buildDate);
    keys[`ro.${part}.build.product`] = device;
  }
  // Images that carry a separate boot-image fingerprint.
  keys['ro.bootimage.build.fingerprint'] = b.fingerprint;
  keys['ro.bootimage.build.tags'] = b.tags || 'release-keys';
  for (const k of Object.keys(keys)) {
    const v = keys[k];
    if (v === undefined || v === null || v === '') delete keys[k];
  }
  return keys;
}

function patchProps(text, keys, addMissing) {
  const seen = new Set();
  const out = String(text || '').split('\n').map(line => {
    const eq = line.indexOf('=');
    if (eq < 1) return line;
    const k = line.slice(0, eq).trim();
    if (!(k in keys)) return line;
    seen.add(k);
    return `${k}=${keys[k]}`;
  });
  if (addMissing) {
    for (const [k, v] of Object.entries(keys)) {
      if (!seen.has(k)) out.push(`${k}=${v}`);
    }
  }
  return out.join('\n');
}

function imageTagFor(profile) {
  const b = profile.build || {};
  const slug = String(b.model || 'device').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const stamp = require('crypto')
    .createHash('sha1')
    .update(JSON.stringify(identityKeys(profile)))
    .digest('hex')
    .slice(0, 8);
  return `redroid-id:${slug}-${stamp}`;
}

// A baked image records its own base, so re-baking after a preset change
// starts from the stock redroid layer instead of piling commit on commit.
async function baseOf(image) {
  try {
    const out = await run('docker', ['image', 'inspect', image, '--format',
      '{{index .Config.Labels "emu.base"}}'], 30000);
    const base = String(out || '').trim();
    return (base && base !== '<no value>') ? base : image;
  } catch (e) {
    return image;
  }
}

async function imageExists(tag) {
  try {
    await run('docker', ['image', 'inspect', tag], 30000);
    return true;
  } catch (e) {
    return false;
  }
}

/**
 * Bake (or reuse) an identity image. Returns { image, cached, log }.
 * `log` is a callback for streaming progress to the dashboard.
 */
async function bakeIdentityImage(baseImage, profile, log = () => {}) {
  const tag = imageTagFor(profile);
  if (await imageExists(tag)) {
    log(`bake: reusing ${tag}`);
    return { image: tag, cached: true };
  }
  const keys = identityKeys(profile);
  if (!keys['ro.build.description'] || !keys['ro.build.fingerprint']) {
    throw new Error('bake: profile needs build.description + build.fingerprint');
  }
  const realBase = await baseOf(baseImage);
  const name = `bake_${Date.now()}`;
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'emu-bake-'));
  log(`bake: ${realBase} -> ${tag} (${Object.keys(keys).length} props)`);
  try {
    await run('docker', ['create', '--name', name, realBase], 120000);
    let patchedFiles = 0;
    for (const file of PROP_FILES) {
      const local = path.join(tmp, file.replace(/[\/]/g, '_'));
      try {
        await run('docker', ['cp', `${name}:${file}`, local], 60000);
      } catch (e) {
        log(`bake: skip ${file} (absent)`);
        continue;
      }
      const before = fs.readFileSync(local, 'utf8');
      // primary file gets any missing keys; the rest only rewrite what exists
      const isPrimary = file === '/system/build.prop';
      const after = patchProps(before, keys, isPrimary);
      if (after === before) {
        log(`bake: ${file} already consistent`);
        continue;
      }
      fs.writeFileSync(local, after);
      await run('docker', ['cp', local, `${name}:${file}`], 60000);
      patchedFiles++;
      log(`bake: patched ${file}`);
    }
    if (!patchedFiles) log('bake: nothing to patch (image already carries this identity)');
    await run('docker', ['commit',
      '--change', 'LABEL emu.baked=1',
      '--change', `LABEL emu.base=${realBase}`,
      // a space in the value breaks docker's --change parser ('can't find = in "6"')
      '--change', `LABEL emu.model=${String((profile.build || {}).model || '').replace(/\s+/g, '_')}`,
      name, tag], 300000);
    log(`bake: committed ${tag}`);
    return { image: tag, cached: false };
  } finally {
    await run('docker', ['rm', '-f', name], 60000).catch(() => {});
    try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (e) {}
  }
}

module.exports = { bakeIdentityImage, imageTagFor, identityKeys, PROP_FILES };
