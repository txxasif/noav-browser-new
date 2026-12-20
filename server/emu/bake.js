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
const { GPU_CONFIG_SH } = require('./realism');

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
    // Coherence surface: board/platform/chipname/first_api_level/vendor patch
    // are what a getprop loop compares against the fingerprint. Baking them
    // (not only passing them on the cmdline) survives `--restart` and any
    // future recreate that forgets an argument.
    'ro.product.board': b.board || device,
    'ro.build.board': b.board || device,
    'ro.board.platform': b.platform,
    'ro.chipname': b.chipname,
    'ro.hardware.chipname': b.chipname,
    'ro.soc.manufacturer': b.socManufacturer,
    'ro.soc.model': b.socModel,
    'ro.bootloader': b.bootloader,
    'ro.baseband': b.baseband,
    'ro.boot.baseband': b.baseband,
    'ro.product.first_api_level': b.firstApiLevel,
    'ro.vendor.product.first_api_level': b.firstApiLevel,
    'ro.vendor.build.security_patch': b.vendorPatch || b.securityPatch,
    'ro.config.low_ram': 'false',
    'ro.boot.verifiedbootstate': 'green',
    'ro.boot.flash.locked': '1',
    'ro.boot.veritymode': 'enforcing',
    'ro.boot.hardware.platform': b.platform,
    'ro.boot.board_id': b.board || device,
  };
  const brandL = brand.toLowerCase();
  if (brandL === 'samsung') {
    keys['ro.build.version.oneui'] = '50100';
  } else if (brandL === 'oppo' || brandL === 'oneplus' || brandL === 'realme') {
    keys['ro.build.version.oplusrom'] = 'V13.1.0';
  }
  if (String(b.socManufacturer || '').toLowerCase().includes('mediatek')) {
    keys['ro.mediatek.platform'] = b.platform;
    keys['ro.mediatek.hardware'] = b.chipname || b.platform;
  }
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
    if (base && base !== '<no value>' && await imageExists(base)) return base;
    return image;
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

// Redroid's init creates only /dev/net/tun; the 1.1.1.1 / WARP app opens
// /dev/tun. /dev is a container tmpfs, so the node exists only if init makes it
// on every boot — an image that lacks this rc boots WARP into
// "There was a problem connecting to WARP" (verified live 2026-11-12).
const TUN_RC_PATH = '/vendor/etc/init/zz-tun.rc';
const TUN_RC = 'on boot\n    symlink /dev/net/tun /dev/tun\n';

// Bake the rc into an image that was committed before the rc existed: create
// (never boot), copy the file in, commit on top. ~ms, and /data is a volume so
// nothing of the guest leaks into the layer.
async function ensureTunRc(image, log = () => {}) {
  let labels = '';
  try {
    labels = String(await run('docker', ['image', 'inspect', image, '--format',
      '{{index .Config.Labels "ig.tun"}}|{{index .Config.Labels "ig.gpu"}}'], 30000)).trim();
  } catch (e) { return image; }
  const [hasTun, hasGpu] = labels.split('|');
  if (hasTun === '1' && hasGpu === '1') return image;
  const name = `tunrc_${Date.now()}`;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'emu-tun-'));
  try {
    const local = path.join(dir, 'zz-tun.rc');
    const gpuLocal = path.join(dir, 'gpu_config.sh');
    fs.writeFileSync(local, TUN_RC);
    fs.writeFileSync(gpuLocal, GPU_CONFIG_SH, { mode: 0o755 });
    await run('docker', ['create', '--name', name, image], 120000);
    if (hasTun !== '1') await run('docker', ['cp', local, `${name}:${TUN_RC_PATH}`], 60000);
    if (hasGpu !== '1') await run('docker', ['cp', gpuLocal, `${name}:/vendor/bin/gpu_config.sh`], 60000);
    await run('docker', ['commit', '--change', 'LABEL ig.tun=1', '--change', 'LABEL ig.gpu=1', name, image], 300000);
    log(`bake: ${image} updated init/gpu scripts`);
  } catch (e) {
    log(`bake: repair failed for ${image} (${e.message.split('\n')[0]})`);
  } finally {
    await run('docker', ['rm', '-f', name], 60000).catch(() => {});
    try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) {}
  }
  return image;
}

/**
 * Bake (or reuse) an identity image. Returns { image, cached, log }.
 * `log` is a callback for streaming progress to the dashboard.
 */
async function bakeIdentityImage(baseImage, profile, log = () => {}) {
  const tag = imageTagFor(profile);
  if (await imageExists(tag)) {
    log(`bake: reusing ${tag}`);
    await ensureTunRc(tag, log);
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
    // /dev/tun for WARP/VpnService: /dev is a container tmpfs, so the node has to
    // come from init at every boot. New file => `docker cp` is safe here (the
    // in-place rule only protects the build.prop inode/label).
    const rcLocal = path.join(tmp, 'zz-tun.rc');
    fs.writeFileSync(rcLocal, TUN_RC);
    await run('docker', ['cp', rcLocal, `${name}:${TUN_RC_PATH}`], 60000)
      .catch((e) => log(`bake: tun rc failed (${e.message.split('\n')[0]})`));
    const gpuLocal = path.join(tmp, 'gpu_config.sh');
    fs.writeFileSync(gpuLocal, GPU_CONFIG_SH, { mode: 0o755 });
    await run('docker', ['cp', gpuLocal, `${name}:/vendor/bin/gpu_config.sh`], 60000)
      .catch((e) => log(`bake: gpu_config failed (${e.message.split('\n')[0]})`));
    await run('docker', ['commit',
      '--change', 'LABEL emu.baked=1',
      '--change', 'LABEL ig.tun=1',
      '--change', 'LABEL ig.gpu=1',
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
