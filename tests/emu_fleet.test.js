// Run: node tests/emu_fleet.test.js
// The Coin Miner fleet must never leak into the IG Creator fleet: the split is
// `cm-` NAME or `redroid.miner=1` LABEL, and BOTH are needed because an IG
// bake/recreate rebuilds the container argv and can drop the label.
const assert = require('assert');
const fleet = require('../server/emu/fleet');

// --- name key ---------------------------------------------------------------
assert.strictEqual(fleet.isMinerName('cm-coinsta1'), true);
assert.strictEqual(fleet.isMinerName('/cm-coinsta1'), true, 'docker inspect names carry a leading /');
assert.strictEqual(fleet.isMinerName('ig1'), false);
assert.strictEqual(fleet.isMinerName('coinsta1'), false, 'display name (prefix stripped) is not a container name');
assert.strictEqual(fleet.isMinerName(''), false);
assert.strictEqual(fleet.isMinerName(undefined), false);

// --- label key, all three shapes docker hands us ----------------------------
assert.strictEqual(fleet.hasMinerLabel({ 'redroid.miner': '1' }), true);
assert.strictEqual(fleet.hasMinerLabel('1'), true, 'docker ps --format {{.Label "redroid.miner"}}');
assert.strictEqual(fleet.hasMinerLabel('redroid.miner=1'), true);
assert.strictEqual(fleet.hasMinerLabel('redroid.dashboard=1,redroid.miner=1'), true);
assert.strictEqual(fleet.hasMinerLabel(''), false);
assert.strictEqual(fleet.hasMinerLabel('0'), false);
assert.strictEqual(fleet.hasMinerLabel({ 'redroid.dashboard': '1' }), false);
assert.strictEqual(fleet.hasMinerLabel(null), false);
assert.strictEqual(fleet.hasMinerLabel(undefined), false);

// --- the union: either key is enough ---------------------------------------
assert.strictEqual(fleet.isMiner('cm-x', {}), true, 'name only (label lost on recreate)');
assert.strictEqual(fleet.isMiner('ig1', { 'redroid.miner': '1' }), true, 'renamed miner keeps the label');
assert.strictEqual(fleet.isMiner('ig1', { 'redroid.dashboard': '1' }), false);

// --- docker inspect rows ---------------------------------------------------
const insp = [
  { Name: '/ig1', Config: { Labels: { 'redroid.dashboard': '1' } } },
  { Name: '/ig7', Config: { Labels: {} } },
  { Name: '/coinsta1', Config: { Labels: { 'redroid.miner': '1', 'redroid.dashboard': '1' } } },
  { Name: '/cm-coinsta2', Config: { Labels: { 'redroid.dashboard': '1' } } },
  { Name: '/cm-coinsta3', Config: {} },
];
assert.deepStrictEqual(fleet.igOnly(insp).map(c => c.Name), ['/ig1', '/ig7']);
assert.deepStrictEqual(fleet.igOnly([]), []);
assert.deepStrictEqual(fleet.igNames(['ig1', 'cm-a', '/cm-b', '']), ['ig1']);

// --- write paths refuse a miner -------------------------------------------
assert.throws(() => fleet.assertNotMiner('cm-coinsta1', {}), /Coin Miner/);
assert.throws(() => fleet.assertNotMiner('ig1', { 'redroid.miner': '1' }), /Coin Miner/);
assert.doesNotThrow(() => fleet.assertNotMiner('ig1', { 'redroid.dashboard': '1' }));

console.log('emu_fleet: ok');
