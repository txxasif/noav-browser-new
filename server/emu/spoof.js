// spoof.js — Genymotion-parity SIM + device realism for Redroid.
// Zero-dependency. Pure helpers + adb command builders.
//
// Two injection paths (by design — so you can change at any time):
//   BOOT  (docker create cmdline, `ro.*` / `androidboot.*`) — survives reboot,
//         required for IMEI / build fingerprint / serial (read-only after boot).
//   LIVE  (adb shell setprop/settings/content/am) — applies in seconds to a
//         running container, no recreate. Re-applied automatically after restart.
//
// Genymotion mapping:
//   Baseband widget  -> gsm.sim.operator.* + gsm.operator.* + line1 (LIVE)
//                       + MSIN/IMSI/ICCID
//   Identifiers      -> IMEI/MEID (BOOT) + android_id (LIVE)
//   Phone widget     -> SMS/call intent injection (LIVE, app-level only)
'use strict';

const MCC_ISO = {
  '310': 'us', '311': 'us', '312': 'us', '313': 'us', '316': 'us',
  '234': 'gb', '235': 'gb',
  '262': 'de', '208': 'fr', '222': 'it', '214': 'es',
  '440': 'jp', '450': 'kr', '460': 'cn', '3101': 'us',
  '404': 'in', '405': 'in', '502': 'my', '520': 'th', '655': 'za',
  '724': 'br', '722': 'ar', '334': 'mx', '365': 'au', '302': 'ca',
};

const PRESETS = [
  { id: 'us-tmo', label: 'US · T-Mobile (310/260)', mcc: '310', mnc: '260', operator: 'T-Mobile', network: 'T-Mobile', iso: 'us' },
  { id: 'us-att', label: 'US · AT&T (310/410)', mcc: '310', mnc: '410', operator: 'AT&T', network: 'AT&T', iso: 'us' },
  { id: 'us-vzw', label: 'US · Verizon (311/480)', mcc: '311', mnc: '480', operator: 'Verizon', network: 'Verizon', iso: 'us' },
  { id: 'gb-ee', label: 'UK · EE (234/30)', mcc: '234', mnc: '30', operator: 'EE', network: 'EE', iso: 'gb' },
  { id: 'gb-o2', label: 'UK · O2 (234/10)', mcc: '234', mnc: '10', operator: 'O2', network: 'O2', iso: 'gb' },
  { id: 'de-telekom', label: 'DE · Telekom (262/01)', mcc: '262', mnc: '01', operator: 'Telekom', network: 'Telekom', iso: 'de' },
  { id: 'fr-orange', label: 'FR · Orange (208/01)', mcc: '208', mnc: '01', operator: 'Orange', network: 'Orange', iso: 'fr' },
  { id: 'in-jio', label: 'IN · Jio (405/857)', mcc: '405', mnc: '857', operator: 'Jio', network: 'Jio', iso: 'in' },
];

const DEVICES = [
  {
    id: 'redmi-note10', label: 'Redmi Note 10 (mojito) — space-free ✔',
    // Redmi phones report ro.product.brand=Redmi (manufacturer stays Xiaomi);
    // the shipped fingerprint starts with Redmi/, so a Xiaomi brand is a mismatch.
    brand: 'Redmi', manufacturer: 'Xiaomi', model: 'M2101K7AG', device: 'mojito',
    product: 'mojito', hardware: 'mt6891', board: 'mojito',
    fingerprint: 'Redmi/mojito/mojito:13/TP1A.220624.014/V14.0.2.0.TKGMIXM:user/release-keys',
    description: 'mojito-user 13 TP1A.220624.014 V14.0.2.0.TKGMIXM release-keys',
    buildId: 'TP1A.220624.014', displayId: 'V14.0.2.0.TKGMIXM',
    securityPatch: '2023-10-01', buildDate: 'Wed Oct 11 08:21:44 UTC 2023',
    bootloader: 'unknown', baseband: 'MOLY.LR13.R3.MP.V168.5',
    osVersion: '13', api: '33',
    platform: 'mt6833', chipname: 'mt6833', socModel: 'MT6833',
    mtkHardware: 'mt6833', mtkPlatform: 'MT6833',
    width: 1080, height: 2400, dpi: 409, macOui: ['64:CC:2E', 'F8:A4:5F', '50:8F:4C', '3C:BD:3E'],
  },
  {
    id: 'galaxy-s23', label: 'Galaxy S23 (dm1q) — space-free ✔',
    brand: 'samsung', manufacturer: 'samsung', model: 'SM-S911B', device: 'dm1q',
    product: 'dm1qxxx', hardware: 'qcom', board: 'kalama',
    fingerprint: 'samsung/dm1qxxx/dm1q:13/TP1A.220624.014/S911BXXS3AWF7:user/release-keys',
    description: 'dm1qxxx-user 13 TP1A.220624.014 S911BXXS3AWF7 release-keys',
    buildId: 'TP1A.220624.014', displayId: 'S911BXXS3AWF7',
    securityPatch: '2023-07-01', buildDate: 'Mon Jul  3 10:44:12 KST 2023',
    bootloader: 'S911BXXS3AWF7', baseband: 'S911BXXS3AWF7',
    osVersion: '13', api: '33', egl: 'adreno', gralloc: 'adreno',
    width: 1080, height: 2340, dpi: 425, macOui: ['3C:5A:B4', 'A0:82:1F', 'D8:9E:F3'],
  },
  {
    id: 'pixel6', label: 'Pixel 6 (oriole) — model has a space, skipped',
    brand: 'google', manufacturer: 'Google', model: 'Pixel 6', device: 'oriole',
    product: 'oriole', hardware: 'oriole', board: 'oriole',
    fingerprint: 'google/oriole/oriole:13/TQ3A.230805.001/93d0a9a3:user/release-keys',
    description: 'oriole-user 13 TQ3A.230805.001 93d0a9a3 release-keys',
    buildId: 'TQ3A.230805.001', displayId: 'TQ3A.230805.001',
    securityPatch: '2023-08-05', buildDate: 'Tue Aug  8 21:12:33 UTC 2023',
    bootloader: 'slider-1.0-9177844', baseband: 'g5123b-112081-230706-B-10224089',
    osVersion: '13', api: '33', egl: 'adreno', gralloc: 'adreno',
    width: 1080, height: 2400, dpi: 411, macOui: ['3C:28:6D', 'F4:F5:E8', '94:EB:2C'],
  },
];

const RE = {
  mcc: /^\d{3}$/,
  mnc: /^\d{2,3}$/,
  msin: /^\d{9,10}$/,
  iccid: /^\d{19,20}$/,
  imei: /^\d{15}$/,
  androidId: /^[0-9a-fA-F]{16}$/,
  phone: /^\+?[0-9]{6,15}$/,
  propKey: /^[a-zA-Z0-9_.\-]+$/,
};

function randDigits(n) {
  let s = '';
  for (let i = 0; i < n; i++) s += Math.floor(Math.random() * 10);
  return s;
}
function randHex(n) {
  const h = '0123456789abcdef';
  let s = '';
  for (let i = 0; i < n; i++) s += h[Math.floor(Math.random() * 16)];
  return s;
}
// Luhn check digit for the first (len-1) digits.
function luhnComplete(body) {
  let sum = 0;
  const full = body.length + 1;
  for (let i = 0; i < body.length; i++) {
    let d = +body[i];
    // Double every second digit from the right (of the final number).
    const posFromRight = full - i;
    if (posFromRight % 2 === 0) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
  }
  return String((10 - (sum % 10)) % 10);
}
function randomImei() {
  // Realistic TAC prefix (Pixel) + Luhn-valid.
  const tac = ['35123456', '35824005', '86048204'][Math.floor(Math.random() * 3)];
  const body = tac + randDigits(6);
  return body + luhnComplete(body);
}
function randomIccid() {
  const body = '89' + randDigits(16); // 18 digits -> +1 check = 19
  return body + luhnComplete(body);
}
function randomMsin(mnc) {
  return randDigits(mnc && mnc.length === 3 ? 9 : 10);
}
function randomPhone(iso) {
  const cc = { us: '1', gb: '44', de: '49', fr: '33', in: '91', jp: '81', br: '55' }[iso] || '1';
  const len = Math.max(6, 11 - cc.length);
  return '+' + cc + randDigits(len);
}

function defaultProfile() {
  const p = PRESETS[0];
  const msin = randomMsin(p.mnc);
  const imei = randomImei();
  return {
    sim: {
      mcc: p.mcc, mnc: p.mnc,
      operator: p.operator, network: p.network, iso: p.iso,
      msin, imsi: p.mcc + p.mnc + msin,
      iccid: randomIccid(),
      phone: randomPhone(p.iso),
      state: 'READY', networkType: 'LTE',
    },
    ids: { imei, imei2: randomImei(), meid: randHex(14).toUpperCase(), androidId: randHex(16), serialno: 'R5C' + randDigits(7) },
    build: {
      brand: 'Redmi', manufacturer: 'Xiaomi', model: 'M2101K7AG',
      device: 'mojito', product: 'mojito', hardware: 'mt6891', board: 'mojito',
      fingerprint: 'Redmi/mojito/mojito:13/TP1A.220624.014/V14.0.2.0.TKGMIXM:user/release-keys',
      description: 'mojito-user 13 TP1A.220624.014 V14.0.2.0.TKGMIXM release-keys',
      buildId: 'TP1A.220624.014', displayId: 'V14.0.2.0.TKGMIXM',
      securityPatch: '2023-10-01', buildDate: 'Wed Oct 11 08:21:44 UTC 2023',
      bootloader: 'unknown', baseband: 'MOLY.LR13.R3.MP.V168.5',
      osVersion: '13', api: '33',
      platform: 'mt6833', chipname: 'mt6833', socModel: 'MT6833',
      mtkHardware: 'mt6833', mtkPlatform: 'MT6833',
      tags: 'release-keys', type: 'user',
    },
    locale: { locale: 'en-US', timezone: isoToTz(p.iso) },
    net: { hostname: 'android-' + randHex(6), btName: 'Pixel 6', deviceName: 'Pixel 6' },
  };
}

// OEM zones real ROMs stamp; Date.parse() cannot resolve most of them, which
// silently left the stock 2024 epoch beside a 2023 date string.
const TZ_HOURS = { UTC: 0, GMT: 0, KST: 9, JST: 9, CST: 8, HKT: 8,
  PDT: -7, PST: -8, CDT: -5, EDT: -4 };

function epochOf(dateStr) {
  const m = String(dateStr || '').trim().match(
    /^\w{3}\s+(\w{3})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\s+(\w+)\s+(\d{4})$/);
  if (!m) return '';
  const [, mon, day, clock, tz, year] = m;
  const MONTHS = { Jan: 0, Feb: 1, Mar: 2, Apr: 3, May: 4, Jun: 5,
                   Jul: 6, Aug: 7, Sep: 8, Oct: 9, Nov: 10, Dec: 11 };
  const mi = MONTHS[mon.slice(0, 3)];
  if (mi === undefined) return '';
  const [h, mm, ss] = clock.split(':').map(Number);
  const ms = Date.UTC(+year, mi, +day, h, mm, ss) - (TZ_HOURS[tz.toUpperCase()] || 0) * 3600000;
  return String(Math.floor(ms / 1000));
}

// ro.build.user / ro.build.host / ro.build.flavor as the OEM build farm stamps
// them. Redroid ships `frank` / `build1` / `redroid_x86_64-userdebug`, which no
// real ROM ever reports.
function buildStampFor(b) {
  const brand = String(b.brand || '').toLowerCase();
  const seed = hashCode(String(b.device || '') + '|' + String(b.model || ''));
  const n = Math.abs(seed) % 90000 + 10000;
  const device = b.device || b.product || 'device';
  const table = {
    google: ['android-build', 'abfarm-release-' + String(n).padStart(5, '0')],
    samsung: ['dpi', Math.abs(seed).toString(16).padStart(12, '0').slice(0, 12)],
    xiaomi: ['builder', 'c3-miui-ota-bd' + String(n % 900 + 100)],
    redmi: ['builder', 'c3-miui-ota-bd' + String(n % 900 + 100)],
    poco: ['builder', 'c3-miui-ota-bd' + String(n % 900 + 100)],
    oneplus: ['root', 'ubuntu-' + String(n % 9000 + 1000)],
    motorola: ['jenkins', 'moto-build-' + String(n % 900 + 100)],
  };
  const [user, host] = table[brand] || ['android-build', 'abfarm-' + n];
  return { flavor: (b.product || device) + '-user', user, host };
}

function hashCode(str) {
  let h = 0;
  for (let i = 0; i < str.length; i++) { h = (h * 31 + str.charCodeAt(i)) | 0; }
  return h;
}

function isoToTz(iso) {
  return { us: 'America/New_York', gb: 'Europe/London', de: 'Europe/Berlin', fr: 'Europe/Paris', in: 'Asia/Kolkata', jp: 'Asia/Tokyo', br: 'America/Sao_Paulo' }[iso] || 'America/New_York';
}
function isoForMcc(mcc) {
  return MCC_ISO[mcc] || 'us';
}

// Shell-escape a value for `adb shell <cmd>` (single-quoted).
function sq(v) {
  return "'" + String(v).replace(/'/g, "'\\''") + "'";
}

function validateProfile(p) {
  const errs = [];
  if (!p || typeof p !== 'object') return ['profile must be an object'];
  const s = p.sim || {};
  if (!RE.mcc.test(s.mcc || '')) errs.push('sim.mcc must be 3 digits');
  if (!RE.mnc.test(s.mnc || '')) errs.push('sim.mnc must be 2-3 digits');
  if (s.msin && !RE.msin.test(s.msin)) errs.push('sim.msin must be 9-10 digits');
  if (s.iccid && !RE.iccid.test(s.iccid)) errs.push('sim.iccid must be 19-20 digits');
  if (s.phone && !RE.phone.test(s.phone)) errs.push('sim.phone must be 6-15 digits, optional +');
  const ids = p.ids || {};
  if (ids.imei && !RE.imei.test(ids.imei)) errs.push('ids.imei must be 15 digits');
  if (ids.imei2 && !RE.imei.test(ids.imei2)) errs.push('ids.imei2 must be 15 digits');
  if (ids.androidId && !RE.androidId.test(ids.androidId)) errs.push('ids.androidId must be 16 hex chars');
  return errs;
}

// Serial shape per vendor (a Redmi reporting a Samsung R5C… serial is a tell).
function serialFor(brand, seedNum) {
  const A = '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ';
  let n = (Math.abs(seedNum | 0) || 1) >>> 0;
  const next = () => { n ^= n << 13; n >>>= 0; n ^= n >>> 17; n ^= n << 5; n >>>= 0; return n; };
  const pick = k => Array.from({ length: k }, () => A[next() % A.length]).join('');
  const hex = k => Array.from({ length: k }, () => '0123456789abcdef'[next() % 16]).join('');
  const b = String(brand || '').toLowerCase();
  if (b === 'samsung') return 'R' + pick(11);
  if (b === 'google') return pick(14);
  if (b === 'motorola') return 'Z' + pick(11);
  if (b === 'redmi' || b === 'xiaomi' || b === 'poco' || b === 'oneplus') return hex(8);
  return pick(12);
}

// Deterministic, name-seeded device selection: a fleet must not be ten
// identical phones, and the same container must keep its model across restarts.
function profileFor(name) {
  const list = (typeof DEVICES !== 'undefined' && DEVICES.length) ? DEVICES : PRESETS;
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) | 0;
  const dev = list[Math.abs(h) % list.length];
  const base = defaultProfile();
  const p = normalizeProfile({ ...base, build: { ...base.build, ...dev } });
  p.ids.serialno = serialFor(p.build.brand, h);
  return p;
}

function normalizeProfile(input) {
  const d = defaultProfile();
  const p = {
    sim: { ...d.sim, ...(input.sim || {}) },
    ids: { ...d.ids, ...(input.ids || {}) },
    build: { ...d.build, ...(input.build || {}) },
    locale: { ...d.locale, ...(input.locale || {}) },
    net: { ...d.net, ...(input.net || {}) },
  };
  // Derive dependent fields when the user changed the base.
  if (!input.sim || input.sim.msin === undefined) {
    if (input.sim && (input.sim.mcc !== undefined || input.sim.mnc !== undefined)) {
      p.sim.msin = randomMsin(p.sim.mnc);
    }
  }
  if (!input.sim || input.sim.iso === undefined) {
    p.sim.iso = isoForMcc(p.sim.mcc);
    p.locale.timezone = isoToTz(p.sim.iso);
  } else {
    p.sim.iso = (p.sim.iso || isoForMcc(p.sim.mcc)).toLowerCase();
  }
  p.sim.imsi = p.sim.mcc + p.sim.mnc + p.sim.msin;
  // <brand>/<product>/<device>:… — the brand segment is what ro.product.brand
  // must report (Redmi phones say "Redmi", not "Xiaomi"). Profiles saved before
  // this rule existed still carried the mismatch, so heal them on load.
  const fpBrand = String(p.build.fingerprint || '').split('/')[0];
  if (fpBrand && String(p.build.brand || '').toLowerCase() !== fpBrand.toLowerCase()) {
    p.build.brand = fpBrand;
  }
  return p;
}

// BOOT args for `docker run ... <image> <args...>`. Redroid honours `ro.*`
// overrides on the kernel cmdline; everything else needs LIVE apply.
function bootArgs(profile) {
  const b = profile.build || {}, ids = profile.ids || {};
  const kv = (k, v) => {
    if (v === undefined || v === null || v === '') return null;
    if (!RE.propKey.test(k)) return null;
    const val = String(v);
    // The kernel cmdline splits on whitespace: `ro.product.model=Pixel 6`
    // arrives as model=Pixel and a stray "6". Silent truncation made the
    // device look like "Pixel" (no number) while the fingerprint claimed
    // Pixel 6 — a hard mismatch. Refuse spaces instead; callers use the
    // space-free DEVICES presets (Redmi M2101K7AG, Galaxy SM-S911B).
    if (/\s/.test(val)) return null;
    if (!/^[a-zA-Z0-9_.\-/:]+$/.test(val) || val.length > 256) return null;
    return `${k}=${val}`;
  };
  return [
    kv('ro.product.brand', (b.brand || '').toLowerCase()),
    kv('ro.product.manufacturer', b.manufacturer),
    kv('ro.product.model', b.model),
    kv('ro.product.device', b.device),
    kv('ro.product.name', b.product || b.device),
    kv('ro.build.product', b.device),
    kv('ro.build.fingerprint', b.fingerprint),
    // The DESCRIPTION is what leaked `redroid_x86_64-userdebug` even when the
    // fingerprint was spoofed — set it, plus vendor/system mirrors and the
    // metadata a device-fingerprinting SDK cross-checks.
    kv('ro.build.description', b.description),
    kv('ro.build.id', b.buildId),
    kv('ro.build.display.id', b.displayId),
    kv('ro.build.version.incremental', b.displayId),
    kv('ro.build.version.security_patch', b.securityPatch),
    kv('ro.build.date', b.buildDate),
    kv('ro.build.tags', b.tags || 'release-keys'),
    kv('ro.build.type', b.type || 'user'),
    kv('ro.build.flavor', b.flavor || buildStampFor(b).flavor),
    kv('ro.build.user', b.buildUser || buildStampFor(b).user),
    kv('ro.build.host', b.buildHost || buildStampFor(b).host),
    kv('ro.build.date.utc', b.buildDateUtc || epochOf(b.buildDate)),
    kv('ro.vendor.build.fingerprint', b.fingerprint),
    kv('ro.system.build.fingerprint', b.fingerprint),
    kv('ro.product.board', b.board),
    kv('ro.build.board', b.board),
    kv('ro.board.platform', b.platform),
    kv('ro.chipname', b.chipname),
    kv('ro.hardware.chipname', b.chipname),
    kv('ro.soc.model', b.socModel),
    kv('ro.boot.hardware.platform', b.platform),
    kv('ro.mediatek.hardware', b.mtkHardware),
    kv('ro.mediatek.platform', b.mtkPlatform),
    kv('ro.config.low_ram', 'false'),
    // Verified-boot trio: empty on stock Redroid and read by every integrity
    // check as "unlocked/unknown device".
    kv('ro.boot.verifiedbootstate', 'green'),
    kv('ro.boot.flash.locked', '1'),
    kv('ro.boot.veritymode', 'enforcing'),
    // GPU props are deliberately NOT overridden: Redroid needs its own
    // gralloc/EGL to boot, and the APK reads the EGL driver STRING (glGetString),
    // which a prop cannot change — real GPU passthrough is the only fix.
    // NOTE: ro.build.version.sdk / release / first_api_level are deliberately
    // NOT overridden — the framework is the image's Android (13), and forcing a
    // lower SDK makes system_server crash-loop. Device presets must therefore
    // be Android 13 so the fingerprint agrees with the real platform.
    kv('ro.vendor.product.device', b.device),
    kv('ro.system.product.device', b.device),
    kv('ro.odm.product.device', b.device),
    kv('ro.carrier', (profile.sim || {}).carrier || (profile.sim || {}).operator),
    kv('ro.boot.carrier', (profile.sim || {}).carrier || (profile.sim || {}).operator),
    kv('ro.bootloader', b.bootloader),
    kv('ro.baseband', b.baseband),
    kv('ro.boot.baseband', b.baseband),
    kv('ro.serialno', ids.serialno),
    // init copies androidboot.* into ro.boot.*; without this ro.boot.serialno
    // is empty on a device that otherwise reports a serial.
    kv('androidboot.serialno', ids.serialno),
    // IMEI family — read by several vendor RIL shims (Pixel / Xiaomi / MTK).
    kv('ro.ril.oem.imei', ids.imei),
    kv('ro.ril.oem.imei1', ids.imei),
    kv('ro.ril.oem.imei2', ids.imei2 || ids.imei),
    kv('ro.ril.miui.imei0', ids.imei2 || ids.imei),
    kv('ro.phone.number', (profile.sim || {}).phone),
    (b.hardware ? kv('androidboot.hardware', b.hardware) : null),
  ].filter(Boolean);
}

// LIVE adb shell commands (run in order). All best-effort; caller logs failures.
function liveCommands(profile) {
  const s = profile.sim || {}, ids = profile.ids || {}, loc = profile.locale || {}, net = profile.net || {};
  const mccmnc = `${s.mcc}${s.mnc}`;
  const iso = (s.iso || 'us').toLowerCase();
  const cmds = [
    `setprop gsm.sim.state ${s.state || 'READY'}`,
    `setprop gsm.sim.operator.numeric ${sq(mccmnc)}`,
    `setprop gsm.sim.operator.alpha ${sq(s.operator || '')}`,
    `setprop gsm.sim.operator.iso-country ${sq(iso)}`,
    `setprop gsm.operator.numeric ${sq(mccmnc)}`,
    `setprop gsm.operator.alpha ${sq(s.network || s.operator || '')}`,
    `setprop gsm.operator.iso-country ${sq(iso)}`,
    `setprop gsm.sim.serial ${sq(s.iccid || '')}`,
    `setprop gsm.sim.imsi ${sq(s.imsi || '')}`,
    `setprop gsm.sim.line1 ${sq(s.phone || '')}`,
    `setprop gsm.sim.line1Number ${sq(s.phone || '')}`,
    `setprop gsm.network.type ${sq(s.networkType || 'LTE')}`,
    (profile.build || {}).baseband ? `setprop gsm.version.baseband ${sq(profile.build.baseband)}` : null,
    `setprop gsm.sim.network.type ${sq(s.networkType || 'LTE')}`,
    ids.imei ? `setprop gsm.imei ${sq(ids.imei)}` : null, // best-effort mirror
    ids.androidId ? `settings put secure android_id ${sq(ids.androidId)}` : null,
    loc.timezone ? `settings put global time_zone ${sq(loc.timezone)}` : null,
    // persist.* IS writable at runtime (unlike ro.*) and is what
    // TimeZone.getDefault()/most SDKs read — it stayed GMT without this.
    loc.timezone ? `setprop persist.sys.timezone ${sq(loc.timezone)}` : null,
    loc.locale ? `setprop persist.sys.locale ${sq(loc.locale.replace('-', '_'))}` : null,
    net.hostname ? `setprop net.hostname ${sq(net.hostname)}` : null,
    net.btName ? `settings put secure bluetooth_name ${sq(net.btName)}` : null,
    net.deviceName ? `settings put global device_name ${sq(net.deviceName)}` : null,
  ].filter(Boolean);
  return cmds;
}

function verifyCommands() {
  return [
    'getprop gsm.sim.state',
    'getprop gsm.sim.operator.numeric', 'getprop gsm.sim.operator.alpha',
    'getprop gsm.operator.numeric', 'getprop gsm.operator.alpha',
    'getprop gsm.sim.serial', 'getprop gsm.sim.imsi', 'getprop gsm.sim.line1',
    'settings get secure android_id', 'settings get secure bluetooth_name',
  'settings get global device_name',
    'getprop ro.product.model', 'getprop ro.build.fingerprint',
    'getprop ro.ril.oem.imei',
  ];
}

// Cross-checks that catch OUR OWN mismatches before an app fingerprinting SDK
// does. Each hit is a hard contradiction, not a missing value.
function validateConsistency(profile) {
  const b = profile.build || {}, sim = profile.sim || {}, ids = profile.ids || {};
  const out = [];
  const fp = String(b.fingerprint || '');
  const model = String(b.model || '');
  const osFromFp = (fp.match(/:(\d{2})\//) || [])[1];
  const API_OF_OS = { '9': '28', '10': '29', '11': '30', '12': '31', '13': '33', '14': '34' };
  if (osFromFp && b.api && API_OF_OS[osFromFp] && API_OF_OS[osFromFp] !== String(b.api)) {
    out.push(`fingerprint says Android ${osFromFp} (API ${API_OF_OS[osFromFp]}) but build.api=${b.api}`);
  }
  // The IMAGE is Android 13 (SDK 33): a fingerprint claiming another release
  // cannot match the real framework and would be a hard contradiction.
  if (osFromFp && osFromFp !== '13') {
    out.push(`fingerprint OS ${osFromFp} does not match the Android 13 image`);
  }
  if (osFromFp && b.osVersion && osFromFp !== String(b.osVersion)) {
    out.push(`fingerprint OS ${osFromFp} != build.osVersion ${b.osVersion}`);
  }
  if (model && fp && !fp.toLowerCase().includes(String(b.device || '').toLowerCase())) {
    out.push('fingerprint does not mention build.device');
  }
  if (b.securityPatch && osFromFp) {
    const patchYear = +String(b.securityPatch).slice(0, 4);
    const osYear = { '9': 2018, '10': 2019, '11': 2020, '12': 2021, '13': 2022, '14': 2023 }[osFromFp];
    if (osYear && (patchYear < osYear || patchYear > osYear + 3)) {
      out.push(`security patch ${b.securityPatch} implausible for Android ${osFromFp}`);
    }
  }
  // Patch date must not be newer than the build itself.
  const builtEpoch = epochOf(b.buildDate);
  if (b.securityPatch && builtEpoch) {
    const builtDay = new Date(+builtEpoch * 1000).toISOString().slice(0, 10);
    if (String(b.securityPatch) > builtDay) {
      out.push(`security patch ${b.securityPatch} is after build date ${b.buildDate}`);
    }
  }
  const stamp = `${b.description || ''} ${b.flavor || ''} ${b.fingerprint || ''}`.toLowerCase();
  for (const pat of ['redroid', 'test-keys', 'userdebug', 'goldfish', 'qemu', 'eng.']) {
    if (stamp.includes(pat)) out.push(`build identity still mentions ${pat}`);
  }
  // SIM country vs timezone region.
  const TZ_REGION = { us: ['America/', 'US/'], gb: ['Europe/London'], de: ['Europe/Berlin'],
    fr: ['Europe/Paris'], in: ['Asia/Kolkata', 'Asia/Calcutta'], jp: ['Asia/Tokyo'] };
  const want = TZ_REGION[String(sim.iso || '').toLowerCase()];
  if (want && profile.locale && profile.locale.timezone && !want.some(w => String(profile.locale.timezone).startsWith(w))) {
    out.push(`SIM country ${sim.iso} but timezone ${profile.locale.timezone}`);
  }
  // IMEI/ICCID/serial shape.
  if (ids.imei && !/^\d{15}$/.test(ids.imei)) out.push('imei not 15 digits');
  if (ids.imei && !luhnOk(ids.imei)) out.push('imei fails Luhn');
  if (sim.iccid && !/^\d{19,20}$/.test(sim.iccid)) out.push('iccid length');
  // Two different devices must never share an identity.
  if (ids.mac && /^02/i.test(String(ids.mac))) out.push('mac is locally administered (02:)');
  return out;
}

function luhnOk(num) {
  const s = String(num || '');
  if (!/^\d+$/.test(s)) return false;
  let sum = 0, alt = false;
  for (let i = s.length - 1; i >= 0; i--) {
    let d = +s[i];
    if (alt) { d *= 2; if (d > 9) d -= 9; }
    sum += d; alt = !alt;
  }
  return sum % 10 === 0;
}

// 0..100 — how clean this identity looks. Weighted by how loudly each tell
// speaks to device-fingerprinting SDKs.
function identityScore(profile) {
  const warns = validateConsistency(profile).length
    + bootWarnings(profile).filter(w => !w.startsWith('info:')).length;
  let score = 100 - warns * 12;
  if (!(profile.build || {}).securityPatch) score -= 5;
  return Math.max(0, Math.min(100, score));
}

// ---------------------------------------------------------------------------
// Identity doctor — every known tell, with severity and the real fix.
// Sources: Redroid can only override props on the kernel cmdline (spaces are
// lost), so anything needing resetprop/attestation is flagged rather than faked.
// ---------------------------------------------------------------------------
const CAPABILITY_LIMITS = [
  { id: 'abi', severity: 'high', area: 'cpu',
    issue: 'ro.product.cpu.abilist leads with x86_64 (real Redmi is arm64-v8a first)',
    fix: 'arm64 Redroid image + libndk, or accept (x86 host cannot pass as ARM).' },
  { id: 'kernel', severity: 'high', area: 'kernel',
    issue: 'uname -r reports the HOST kernel (e.g. 7.0.0-38-generic)',
    fix: 'custom kernel build only; containers share the host kernel.' },
  { id: 'debuggable', severity: 'medium', area: 'root',
    issue: 'ro.debuggable=1 (needed for adb root: cookie reads, pm clear)',
    fix: 'Magisk + DenyList hides root from apps; ro.debuggable=0 would break adb root.' },
  { id: 'egl', severity: 'medium', area: 'gpu',
    issue: 'EGL driver string (glGetString) is ANGLE/llvmpipe, not Mali/Adreno — the app asks the driver, not a prop',
    fix: 'docker --device /dev/dri GPU passthrough (renderer becomes the host GPU).' },
  { id: 'verifiedboot', severity: 'low', area: 'props',
    issue: 'verifiedbootstate/flash.locked are faked props, not a real vbmeta chain',
    fix: 'only a signed vbmeta/kernel gives a genuine green state.' },
  { id: 'integrity', severity: 'high', area: 'play',
    issue: 'Play Integrity: BASIC ok, DEVICE/STRONG fail (needs a Google-signed keybox since May 2025)',
    fix: 'Magisk + LSPosed + PlayStrong + pif.json + keybox.xml + Play Store 47.6.28 in denylist; community-only, fragile.' },
  { id: 'wifi', severity: 'medium', area: 'network',
    issue: 'ConnectivityManager reports ETHERNET, real phones report WIFI',
    fix: 'redroid-rockchip vendor_redroid_ext wifi HAL, or a fake-wifi Magisk module.' },
  { id: 'cmdline', severity: 'medium', area: 'props',
    issue: 'ro.boot.redroid_width/height/dpi/fps are mirrored into ro.boot.* from the kernel cmdline',
    fix: 'Magisk resetprop --delete at boot (Tier 2); /proc/cmdline itself needs an init patch.' },
  { id: 'sensors', severity: 'medium', area: 'hardware',
    issue: 'no accelerometer/gyroscope/proximity HAL (apps that enumerate sensors see an empty list)',
    fix: 'virtual sensor HAL (magisk module / vendor image).' },
  { id: 'camera', severity: 'low', area: 'hardware',
    issue: 'camera features exist but no capture; biometrics absent',
    fix: 'vendor camera HAL / not worth it unless the target app needs it.' },
];

function doctor(profile) {
  const out = [];
  const b = profile.build || {}, ids = profile.ids || {}, sim = profile.sim || {};
  // fixable-by-us problems first
  for (const m of validateConsistency(profile)) {
    out.push({ id: 'consistency', severity: 'high', area: 'profile', issue: m, fix: 'fix the profile (Apply + Recreate).' });
  }
  for (const w of bootWarnings(profile)) {
    out.push({ id: 'space', severity: 'medium', area: 'profile', issue: w, fix: 'pick a space-free device preset.' });
  }
  if (ids.mac && /^(..):/.test(ids.mac) && (parseInt(String(ids.mac).slice(0,2),16) & 2) !== 0) {
    out.push({ id: 'mac-laa', severity: 'high', area: 'network', issue: 'MAC is locally administered (LAA bit set)',
               fix: 'Recreate — a vendor OUI is generated automatically.' });
  }
  // structural limits of the platform
  out.push(...CAPABILITY_LIMITS);
  return { score: identityScore(profile), issues: out };
}

// Boot-prop values the kernel cmdline cannot carry (spaces) — surfaced so the
// dashboard can tell the operator instead of shipping a mismatched identity.
function bootWarnings(profile) {
  const b = profile.build || {};
  const out = [];
  for (const [k, v] of Object.entries({ 'model': b.model, 'fingerprint': b.fingerprint })) {
    if (v && /\s/.test(String(v))) {
      out.push(`info: build.${k} contains a space — needs a baked image (cmdline cannot carry it)`);
    }
  }
  return out;
}

// Real devices carry a GLOBALLY-administered MAC from the vendor's OUI pool.
// `02:xx` (locally administered) is itself an emulator tell, so build one from
// the spoofed vendor's prefixes instead.
function vendorMac(brandOrProfile) {
  let ouis = null;
  if (brandOrProfile && typeof brandOrProfile === 'object') {
    const b = brandOrProfile.build || {};
    const hit = DEVICES.find(d => d.model === b.model || d.device === b.device);
    if (hit) ouis = hit.macOui;
  }
  ouis = ouis || DEVICES[0].macOui;
  const oui = ouis[Math.floor(Math.random() * ouis.length)];
  const tail = [];
  for (let i = 0; i < 3; i++) {
    tail.push(Math.floor(Math.random() * 256).toString(16).padStart(2, '0'));
  }
  return `${oui}:${tail.join(':')}`.toLowerCase();
}

module.exports = {
  PRESETS, DEVICES, MCC_ISO, bootWarnings, vendorMac,
  validateConsistency, identityScore, luhnOk, doctor, CAPABILITY_LIMITS, profileFor, serialFor,
  defaultProfile, normalizeProfile, validateProfile,
  bootArgs, liveCommands, verifyCommands,
  randomImei, randomIccid, randomMsin, randomPhone,
  randHex, randDigits, isoForMcc, isoToTz, epochOf, buildStampFor,
};
