'use strict';
const assert = require('assert');
const spoof = require('../server/emu/spoof');

assert(Array.isArray(spoof.COUNTRIES) && spoof.COUNTRIES.length >= 15, 'countries loaded');

for (const c of spoof.COUNTRIES) {
  for (const ca of c.carriers) {
    const base = spoof.defaultProfile();
    base.proxy = { host: '1.2.3.4', port: 8080, kind: 'http', country: c.iso.toUpperCase() };
    const aligned = spoof.alignProfileCountry(base, ca.id, { deviceId: 'pixel7' });
    assert.strictEqual(aligned.sim.iso, c.iso, `${ca.id} iso`);
    assert.strictEqual(aligned.sim.mcc, ca.mcc, `${ca.id} mcc`);
    assert.strictEqual(aligned.sim.mnc, ca.mnc, `${ca.id} mnc`);
    assert.match(aligned.sim.imsi, /^\d{15}$/, `${ca.id} 15-digit imsi (${aligned.sim.imsi})`);
    assert.ok(aligned.sim.iccid.startsWith(ca.iin), `${ca.id} iccid starts with ${ca.iin} (got ${aligned.sim.iccid})`);
    assert.ok(aligned.sim.phone.startsWith(c.dialCode), `${ca.id} phone starts with ${c.dialCode}`);
    assert.strictEqual(aligned.locale.timezone, c.timezone, `${ca.id} timezone`);
    assert.strictEqual(aligned.locale.locale, c.locale, `${ca.id} locale`);
    assert.strictEqual(aligned.build.model, 'Pixel 7');
    assert.strictEqual(aligned.net.btName, 'Pixel 7');
    assert.strictEqual(aligned.net.deviceName, 'Pixel 7');
    assert.deepStrictEqual(aligned.proxy, base.proxy, 'proxy preserved through alignProfileCountry');

    const errs = spoof.validateConsistency(aligned);
    assert.strictEqual(errs.length, 0, `${ca.id} consistency errors: ${errs.join('; ')}`);
    const verrs = spoof.validateProfile(aligned);
    assert.strictEqual(verrs.length, 0, `${ca.id} validation errors: ${verrs.join('; ')}`);
  }
}

// Simulate ig4.json before fix (FR SIM with 9-digit MSIN + US proxy) -> normalizeProfile heals IMSI & keeps proxy
const broken = {
  sim: { mcc: '208', mnc: '01', iso: 'fr', operator: 'Orange', network: 'Orange', msin: '926411509', iccid: '8933011234567890123', phone: '+33612345678' },
  proxy: { poolId: '0d41ddec51', country: 'FR' },
};
const healed = spoof.normalizeProfile(broken);
assert.match(healed.sim.imsi, /^20801\d{10}$/, 'normalizeProfile fixes 9-digit msin to 10-digit for 2-digit mnc');
assert.deepStrictEqual(healed.proxy, { poolId: '0d41ddec51', country: 'FR' }, 'normalizeProfile keeps proxy');

console.log(`emu_country_spoof: ok (${spoof.PRESETS.length} presets across ${spoof.COUNTRIES.length} countries)`);
