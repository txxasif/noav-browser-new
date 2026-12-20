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

const fs = require('fs');
const path = require('path');

const COUNTRIES_PATH = path.join(__dirname, '..', '..', 'emu', 'countries.json');
let COUNTRIES_RAW = { countries: [] };
try {
  COUNTRIES_RAW = JSON.parse(fs.readFileSync(COUNTRIES_PATH, 'utf8'));
} catch (e) {
  throw new Error('emu/countries.json is required (country/carrier registry): ' + e.message);
}
if (!Array.isArray(COUNTRIES_RAW.countries) || !COUNTRIES_RAW.countries.length) {
  throw new Error('emu/countries.json has no countries');
}

const COUNTRIES = COUNTRIES_RAW.countries.map(c => ({
  iso: String(c.iso || '').toLowerCase(),
  name: c.name,
  dialCode: c.dial_code || '+1',
  phoneLen: Number(c.phone_len || 10),
  phonePrefixes: Array.isArray(c.phone_prefixes) ? c.phone_prefixes : [],
  iccidPrefix: String(c.iccid_prefix || '89'),
  timezone: c.timezone || 'America/New_York',
  tzPrefixes: Array.isArray(c.tz_prefixes) && c.tz_prefixes.length ? c.tz_prefixes : [c.timezone || 'America/New_York'],
  locale: c.locale || 'en-US',
  smsExample: c.sms_example || '+15551234567',
  carriers: Array.isArray(c.carriers) ? c.carriers.map(ca => ({
    id: ca.id,
    label: ca.label,
    mcc: String(ca.mcc),
    mnc: String(ca.mnc),
    operator: ca.operator,
    network: ca.network,
    iin: String(ca.iin || c.iccid_prefix || '89'),
    iso: String(c.iso || '').toLowerCase(),
  })) : [],
}));

const COUNTRY_BY_ISO = Object.fromEntries(COUNTRIES.map(c => [c.iso, c]));

const PRESETS = COUNTRIES.flatMap(c => c.carriers.map(ca => ({
  id: ca.id,
  label: ca.label,
  mcc: ca.mcc,
  mnc: ca.mnc,
  operator: ca.operator,
  network: ca.network,
  iin: ca.iin,
  iso: c.iso,
  countryName: c.name,
  timezone: c.timezone,
  locale: c.locale,
  dialCode: c.dialCode,
  smsExample: c.smsExample,
})));

const MCC_ISO = {
  '310': 'us', '311': 'us', '312': 'us', '313': 'us', '316': 'us',
  '234': 'gb', '235': 'gb',
  '262': 'de', '208': 'fr', '222': 'it', '214': 'es', '204': 'nl',
  '440': 'jp', '450': 'kr', '460': 'cn', '3101': 'us',
  '404': 'in', '405': 'in', '502': 'my', '520': 'th', '655': 'za',
  '724': 'br', '722': 'ar', '334': 'mx', '505': 'au', '302': 'ca',
  '260': 'pl', '286': 'tr', '510': 'id', '424': 'ae', '525': 'sg', '250': 'ru',
};
for (const p of PRESETS) {
  if (p.mcc && !MCC_ISO[p.mcc]) MCC_ISO[p.mcc] = p.iso;
}

// ---------------------------------------------------------------- catalogue
// ONE catalogue for python (emu/fingerprint.py) and this dashboard. A device
// created from either side must report the same model, SoC, panel and
// first_api_level, or `verify` on one side compares against a different phone
// than the other side booted (that mismatch shipped: a live Pixel 6 was
// checked against an SM-A546E identity and the gate failed open).

const CATALOGUE_PATH = path.join(__dirname, '..', '..', 'emu', 'devices.json');
let CATALOGUE = { devices: [], socs: {} };
try {
  CATALOGUE = JSON.parse(fs.readFileSync(CATALOGUE_PATH, 'utf8'));
} catch (e) {
  throw new Error('emu/devices.json is required (device catalogue): ' + e.message);
}
if (!Array.isArray(CATALOGUE.devices) || !CATALOGUE.devices.length) {
  throw new Error('emu/devices.json has no devices');
}

// Map the shared catalogue onto the shape the dashboard/profile code uses.
// `fingerprint` and `description` are derived here, never authored separately:
// a model whose fingerprint disagrees with its props is trivially detectable.
function deviceFromCatalogue(d) {
  const fp = `${d.brand}/${d.product}/${d.device}:13/${d.build_id}/${d.incremental}:user/release-keys`;
  return {
    id: d.id, label: `${d.model} (${d.device})`,
    brand: d.brand, manufacturer: d.manufacturer, model: d.model,
    device: d.device, product: d.product, hardware: d.hardware || d.device,
    board: d.board, platform: d.platform, chipname: d.chipname,
    soc: d.soc, socManufacturer: d.soc_manufacturer, socModel: d.soc_model,
    bootloader: d.bootloader, baseband: d.baseband,
    buildId: d.build_id, displayId: d.incremental,
    securityPatch: d.patch, buildDate: d.date,
    firstApiLevel: String(d.first_api_level), vendorPatch: d.vendor_patch,
    osVersion: '13', api: '33',
    width: d.width, height: d.height, dpi: d.dpi, fps: d.fps || 60,
    gpu: d.gpu || '', macOui: d.mac_oui || [],
    fingerprint: fp,
    description: `${d.product}-user 13 ${d.build_id} ${d.incremental} release-keys`,
  };
}

const DEVICES = CATALOGUE.devices.map(deviceFromCatalogue);
const SOCS = CATALOGUE.socs || {};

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
function countryInfo(target) {
  const key = String(target || '').trim().toLowerCase();
  if (!key) return { country: COUNTRIES[0], carrier: COUNTRIES[0].carriers[0] };
  if (COUNTRY_BY_ISO[key]) {
    const c = COUNTRY_BY_ISO[key];
    return { country: c, carrier: c.carriers[0] };
  }
  const byPreset = PRESETS.find(p => p.id.toLowerCase() === key || p.id.toLowerCase().replace(/_/g, '-') === key.replace(/_/g, '-'));
  if (byPreset) {
    const c = COUNTRY_BY_ISO[byPreset.iso];
    const ca = c.carriers.find(x => x.id === byPreset.id) || byPreset;
    return { country: c, carrier: ca };
  }
  const byMcc = PRESETS.find(p => p.mcc === key);
  if (byMcc) {
    const c = COUNTRY_BY_ISO[byMcc.iso];
    return { country: c, carrier: c.carriers.find(x => x.id === byMcc.id) || byMcc };
  }
  const byName = COUNTRIES.find(c => c.name.toLowerCase() === key);
  if (byName) return { country: byName, carrier: byName.carriers[0] };
  return null;
}

function randomIccid(isoOrCountry, mnc) {
  const c = COUNTRY_BY_ISO[String(isoOrCountry || '').toLowerCase()];
  let prefix = c ? c.iccidPrefix : '89';
  if (c && mnc !== undefined && mnc !== null) {
    const ca = c.carriers.find(x => x.mnc === String(mnc));
    if (ca && ca.iin) prefix = ca.iin;
  }
  prefix = String(prefix || '89').replace(/\D/g, '').slice(0, 10) || '89';
  const body = prefix + randDigits(Math.max(1, 18 - prefix.length)); // 18 digits -> +1 Luhn = 19
  return body + luhnComplete(body);
}
function randomMsin(mnc, mcc) {
  const mncLen = String(mnc || '').length;
  const mccLen = String(mcc || '310').length || 3;
  const len = mncLen ? Math.max(8, Math.min(10, 15 - mccLen - mncLen)) : 9;
  return randDigits(len);
}
function randomPhone(iso) {
  const c = COUNTRY_BY_ISO[String(iso || '').toLowerCase()];
  if (c) {
    const pfx = c.phonePrefixes.length
      ? c.phonePrefixes[Math.floor(Math.random() * c.phonePrefixes.length)]
      : '';
    const rem = Math.max(4, c.phoneLen - pfx.length);
    return c.dialCode + pfx + randDigits(rem);
  }
  const cc = { us: '1', gb: '44', de: '49', fr: '33', in: '91', jp: '81', br: '55' }[iso] || '1';
  const len = Math.max(6, 11 - cc.length);
  return '+' + cc + randDigits(len);
}

// The build block of one catalogue device, in profile shape.
function deviceBuild(d) {
  return {
    brand: d.brand, manufacturer: d.manufacturer, model: d.model,
    device: d.device, product: d.product, hardware: d.hardware, board: d.board,
    platform: d.platform, chipname: d.chipname,
    soc: d.soc, socManufacturer: d.socManufacturer, socModel: d.socModel,
    bootloader: d.bootloader, baseband: d.baseband,
    fingerprint: d.fingerprint, description: d.description,
    buildId: d.buildId, displayId: d.displayId,
    securityPatch: d.securityPatch, buildDate: d.buildDate,
    firstApiLevel: d.firstApiLevel, vendorPatch: d.vendorPatch,
    osVersion: d.osVersion, api: d.api,
    width: d.width, height: d.height, dpi: d.dpi, fps: d.fps,
    gpu: d.gpu, macOui: d.macOui,
  };
}

function defaultProfile() {
  const p = PRESETS[0];
  const msin = randomMsin(p.mnc, p.mcc);
  const imei = randomImei();
  const dev = DEVICES[0];
  const build = { ...deviceBuild(dev), tags: 'release-keys', type: 'user' };
  return {
    sim: {
      mcc: p.mcc, mnc: p.mnc,
      operator: p.operator, network: p.network, iso: p.iso,
      msin, imsi: p.mcc + p.mnc + msin,
      iccid: randomIccid(p.iso, p.mnc),
      phone: randomPhone(p.iso),
      state: 'READY', networkType: 'LTE',
    },
    ids: {
      imei, imei2: randomImei(), meid: randHex(14).toUpperCase(),
      androidId: randHex(16),
      serialno: serialFor(dev.brand, hashCode(String(dev.device))),
    },
    build,
    locale: { locale: p.locale || 'en-US', timezone: isoToTz(p.iso) },
    // Android generates `android-` + 16 hex chars; 6 was a length no build
    // produces and `net.hostname` is a documented fingerprinting input.
    net: {
      hostname: 'android-' + randHex(16),
      btName: dev.model, deviceName: dev.model,
    },
  };
}

// Coherence heal: a profile saved before catalogue v4 carries merge leftovers
// (Pixel 6 with `platform=mt6833`, bootloader from another Pixel). Any model
// present in the catalogue is rewritten from it; a custom model keeps its
// values but loses SoC fields that contradict its brand.
function healBuild(build) {
  const b = { ...(build || {}) };
  // Guard every comparison: `undefined === undefined` matched DEVICES[0] for
  // a profile that only carried a model, silently healing it to the wrong phone.
  const hit = (b.id && DEVICES.find(d => d.id === b.id))
    || (b.device && DEVICES.find(d => d.device === b.device))
    || (b.model && DEVICES.find(d => d.model === b.model))
    || null;
  if (hit) {
    const want = deviceBuild(hit);
    for (const [k, v] of Object.entries(want)) if (v !== undefined && v !== '') b[k] = v;
    return b;
  }
  const brand = String(b.brand || '').toLowerCase();
  const mtk = ['xiaomi', 'redmi', 'poco', 'realme', 'oppo', 'vivo'].includes(brand);
  if (!mtk) {
    for (const k of ['mtkHardware', 'mtkPlatform']) delete b[k];
    if (/^mt\d{4}$/i.test(String(b.platform || '')) || !b.platform) {
      b.platform = b.board || b.device || b.model || 'unknown';
    }
    if (/^mt\d{4}$/i.test(String(b.chipname || '')) || !b.chipname) {
      b.chipname = b.platform;
    }
  }
  return b;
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
  const c = COUNTRY_BY_ISO[String(iso || '').toLowerCase()];
  return (c && c.timezone) || 'America/New_York';
}
function isoToLocale(iso) {
  const c = COUNTRY_BY_ISO[String(iso || '').toLowerCase()];
  return (c && c.locale) || 'en-US';
}
function isoForMcc(mcc) {
  return MCC_ISO[mcc] || 'us';
}

// Align an entire profile (SIM + IMSI + ICCID + phone + timezone + locale + optional device)
// to one country ISO or carrier preset ID in a single atomic transformation.
function alignProfileCountry(profile, target, opts = {}) {
  const hit = countryInfo(target);
  if (!hit) throw new Error(`unknown country/carrier target: ${target}`);
  const c = hit.country;
  let ca = hit.carrier;
  if (opts.carrierId) {
    const picked = c.carriers.find(x => x.id === opts.carrierId);
    if (picked) ca = picked;
  }
  const cur = normalizeProfile(profile || defaultProfile());
  const next = JSON.parse(JSON.stringify(cur));
  const sim = next.sim;
  sim.mcc = ca.mcc;
  sim.mnc = ca.mnc;
  sim.iso = c.iso;
  sim.operator = ca.operator;
  sim.network = ca.network;
  const needMsinLen = Math.max(8, Math.min(10, 15 - sim.mcc.length - sim.mnc.length));
  if (opts.rerollSim || !sim.msin || String(sim.msin).length !== needMsinLen || cur.sim.iso !== c.iso || cur.sim.mnc !== ca.mnc) {
    sim.msin = randomMsin(sim.mnc, sim.mcc);
  }
  sim.imsi = sim.mcc + sim.mnc + sim.msin;
  if (opts.rerollSim || cur.sim.iso !== c.iso || cur.sim.mnc !== ca.mnc || !String(sim.iccid || '').startsWith(ca.iin || c.iccidPrefix)) {
    sim.iccid = randomIccid(c.iso, sim.mnc);
  }
  if (opts.rerollSim || cur.sim.iso !== c.iso || !String(sim.phone || '').startsWith(c.dialCode)) {
    sim.phone = randomPhone(c.iso);
  }
  next.locale.timezone = c.timezone;
  next.locale.locale = c.locale;
  if (opts.deviceId) {
    const dev = DEVICES.find(d => d.id === opts.deviceId || d.model === opts.deviceId);
    if (dev) {
      const oldBrand = String((next.build || {}).brand || '').toLowerCase();
      next.build = { ...deviceBuild(dev), tags: 'release-keys', type: 'user' };
      next.net.btName = dev.model;
      next.net.deviceName = dev.model;
      if (oldBrand !== String(dev.brand || '').toLowerCase() || opts.rerollIds) {
        next.ids.serialno = serialFor(dev.brand, hashCode(String(next.ids.androidId || dev.device)));
      }
    }
  }
  return normalizeProfile(next);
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
  // Spread the input first: normalizeProfile must not DROP keys it does not
  // know (the saved proxy lives beside sim/ids/build — dropping it made a
  // restart silently reconnect from the host's own IP).
  const p = {
    ...(input || {}),
    sim: { ...d.sim, ...(input.sim || {}) },
    ids: { ...d.ids, ...(input.ids || {}) },
    // Only merge the default build when the caller supplied NO identity:
    // merging it under a partial one is exactly what put a Pixel's device on a
    // Redmi's SoC (`device` came from the default, `model` from the caller).
    build: (input.build && (input.build.model || input.build.device || input.build.id))
      ? healBuild(input.build)
      : healBuild({ ...d.build, ...(input.build || {}) }),
    locale: { ...d.locale, ...(input.locale || {}) },
    net: { ...d.net, ...(input.net || {}) },
  };
  if (input && input.proxy && typeof input.proxy === 'object') {
    p.proxy = { ...input.proxy };
  }
  // Derive dependent fields when the user changed the base, and enforce 15-digit IMSI.
  const needMsinLen = Math.max(8, Math.min(10, 15 - String(p.sim.mcc || '').length - String(p.sim.mnc || '').length));
  if (!input.sim || input.sim.msin === undefined || String(p.sim.msin || '').length !== needMsinLen) {
    p.sim.msin = randomMsin(p.sim.mnc, p.sim.mcc);
  }
  if (!input.sim || input.sim.iso === undefined) {
    p.sim.iso = isoForMcc(p.sim.mcc);
    if (!input.locale || input.locale.timezone === undefined) p.locale.timezone = isoToTz(p.sim.iso);
    if (!input.locale || input.locale.locale === undefined) p.locale.locale = isoToLocale(p.sim.iso);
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
  // Android generates `android-` + 16 hex. A profile saved with 6 hex (or a
  // hostname unrelated to the device) keeps the wrong shape forever otherwise.
  if (!/^android-[0-9a-f]{16}$/.test(String(p.net.hostname || ''))) {
    const seed = String(p.ids.androidId || p.ids.serialno || p.build.device || 'android');
    const a = (hashCode(seed) >>> 0).toString(16).padStart(8, '0');
    const b = (hashCode(seed + '|host') >>> 0).toString(16).padStart(8, '0');
    p.net.hostname = 'android-' + a + b;
  }
  // Serial SHAPE is vendor-specific (`R5C2582227` is Samsung, never a Pixel).
  // Heal only a clearly foreign shape, and derive it deterministically so the
  // value does not churn between loads.
  const serial = String(p.ids.serialno || '');
  const brand = String(p.build.brand || '').toLowerCase();
  const wantHex = ['xiaomi', 'redmi', 'poco', 'oneplus'].includes(brand)
    ? 8 : (brand === 'samsung' ? 12 : 14);
  const foreign = brand === 'samsung' ? !/^R[0-9A-Z]{11}$/.test(serial)
    : ['xiaomi', 'redmi', 'poco', 'oneplus'].includes(brand) ? !/^[0-9a-f]{8}$/.test(serial)
      : !(serial.length === wantHex && /^[0-9A-Z]{14}$/i.test(serial));
  if (!serial || foreign) {
    p.ids.serialno = serialFor(brand, hashCode(String(p.ids.androidId || p.build.device || serial)));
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
    kv('ro.product.brand', b.brand),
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
    kv('ro.soc.manufacturer', b.socManufacturer),
    // Coherence surface. Without these the device keeps the image's
    // `redroid` board/platform while reporting a Pixel fingerprint — one
    // getprop away from being caught.
    kv('ro.chipname', b.chipname),
    kv('ro.hardware.chipname', b.chipname),
    kv('ro.product.first_api_level', b.firstApiLevel),
    kv('ro.vendor.product.first_api_level', b.firstApiLevel),
    kv('ro.vendor.build.security_patch', b.vendorPatch),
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
    // ro.phone.number deliberately NOT set: the SIM "number" is display-only
    // (no modem can serve it), and Google signup reads it to pre-fill a line
    // whose SMS can never arrive. See liveCommands below.
    (b.hardware ? kv('androidboot.hardware', b.hardware) : null),
    // init maps androidboot.{bootloader,baseband} to ro.bootloader/ro.baseband
    // and reports "unknown" otherwise — setting the ro.* prop is ignored.
    kv('androidboot.bootloader', b.bootloader),
    kv('androidboot.baseband', b.baseband),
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
    // NETWORK registration is deliberately NOT faked: TelephonyManager reads
    // ServiceState from the (absent) radio, so `gsm.operator.*` told the
    // opposite of the truth — props said T-Mobile/LTE while the framework
    // reported OUT_OF_SERVICE with a null signal. SIM identity stays (an
    // inserted SIM with no service is a real, common state).

    `setprop gsm.sim.serial ${sq(s.iccid || '')}`,
    `setprop gsm.sim.imsi ${sq(s.imsi || '')}`,
    // NO line1 / line1Number / ro.phone.number. The profile's sim.phone is a
    // display-only value: no modem can serve that MSISDN, so advertising it
    // only makes Google pre-fill a number whose SMS can never arrive, and
    // hands READ_PHONE_NUMBERS apps a dead line. Empty is the honest answer.

    (profile.build || {}).baseband ? `setprop gsm.version.baseband ${sq(profile.build.baseband)}` : null,

    ids.imei ? `setprop gsm.imei ${sq(ids.imei)}` : null, // best-effort mirror
    ids.androidId ? `settings put secure android_id ${sq(ids.androidId)}` : null,
    loc.timezone ? `settings put global time_zone ${sq(loc.timezone)}` : null,
    // persist.* IS writable at runtime (unlike ro.*) and is what
    // TimeZone.getDefault()/most SDKs read — it stayed GMT without this.
    loc.timezone ? `setprop persist.sys.timezone ${sq(loc.timezone)}` : null,
    loc.locale ? `setprop persist.sys.locale ${sq(loc.locale)}` : null,
    loc.locale ? `settings put system system_locales ${sq(loc.locale)}` : null,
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
    'getprop gsm.sim.serial', 'getprop gsm.sim.imsi',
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
  // SIM country vs timezone region & dial code & IMSI length.
  const cMeta = COUNTRY_BY_ISO[String(sim.iso || '').toLowerCase()];
  if (cMeta && profile.locale && profile.locale.timezone &&
      !cMeta.tzPrefixes.some(w => String(profile.locale.timezone).startsWith(w))) {
    out.push(`SIM country ${sim.iso} but timezone ${profile.locale.timezone}`);
  }
  if (cMeta && sim.phone && !String(sim.phone).startsWith(cMeta.dialCode)) {
    out.push(`SIM country ${sim.iso} expects ${cMeta.dialCode} phone but got ${sim.phone}`);
  }
  if (sim.imsi && !/^\d{15}$/.test(String(sim.imsi))) {
    out.push(`sim.imsi is ${String(sim.imsi).length} digits (must be 15)`);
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

// Manually entered proxy -> the shape emu/proxy_hold.py consumes.
// The instance card lets the operator type any provider (http or socks5),
// not only what the IG v2 pool happens to hold.
function normalizeProxy(p) {
  const raw = p || {};
  const kind = String(raw.kind || raw.type || 'http').toLowerCase().startsWith('socks')
    ? 'socks5' : 'http';
  const host = String(raw.host || '').trim();
  let port = parseInt(raw.port, 10);
  if (!Number.isFinite(port) || port <= 0 || port > 65535) port = kind === 'socks5' ? 1080 : 8080;
  const bad = [];
  if (!/^[a-zA-Z0-9._-]+$/.test(host)) bad.push('host must be a hostname or IP');
  if (/\s/.test(String(raw.user || '')) || /\s/.test(String(raw.pass || ''))) {
    bad.push('proxy credentials must not contain spaces');
  }
  const country = String(raw.country || '').replace(/[^a-zA-Z]/g, '').toUpperCase().slice(0, 2);
  return { kind, host, port, user: String(raw.user || '').trim(),
    pass: String(raw.pass || ''), country: country.length === 2 ? country : '', errors: bad };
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
  { id: 'kernel', severity: 'low', area: 'kernel',
    issue: 'uname(2) still returns the HOST kernel; /proc/version + /proc/cpuinfo are bind-mounted per device by emu/realism.py',
    fix: 'only a custom kernel closes uname(2); every /proc reader is already covered.' },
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
  { id: 'sim', severity: 'medium', area: 'telephony',
    issue: 'SIM identity is props only (gsm.sim.state/operator/iccid/imsi): Redroid ships no RIL, so TelephonyManager.getSimState() stays 0 and isub has no subscription — props say "SIM inserted", framework says "none"',
    fix: 'Magisk + Zygisk + LSPosed module hooking TelephonyManager/SubscriptionManager; a prop cannot satisfy a Java API. line1/IMSI are unreadable anyway (READ_PHONE_STATE not granted).' },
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
  COUNTRIES, COUNTRY_BY_ISO, PRESETS, DEVICES, MCC_ISO, bootWarnings, vendorMac, normalizeProxy,
  validateConsistency, identityScore, luhnOk, doctor, CAPABILITY_LIMITS, profileFor, serialFor,
  defaultProfile, normalizeProfile, validateProfile,
  countryInfo, alignProfileCountry,
  bootArgs, liveCommands, verifyCommands,
  randomImei, randomIccid, randomMsin, randomPhone,
  randHex, randDigits, isoForMcc, isoToTz, isoToLocale, epochOf, buildStampFor,
};
