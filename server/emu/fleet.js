// server/emu/fleet.js — ONE place that decides "is this container a Coin Miner?".
//
// The emulator page has two fleets: the IG Creator fleet (identity-baked Redroid
// phones, `server/emu/dash.js`) and the Coin Miner fleet (plain instances,
// `server/emu/miner.js`). They live in the same docker namespace, so the split
// has to be explicit:
//
//   * NAME   — every miner container is created as `cm-<name>`.
//   * LABEL  — every miner container is created with `redroid.miner=1`.
//
// The name is the durable key, the label the portable one. A container recreated
// through the IG bake paths (`bake-all`, `recreateContainer`, `reset`) is rebuilt
// from `docker inspect` argv and used to come back WITHOUT `redroid.miner=1`
// while gaining `redroid.dashboard=1` — i.e. a miner that looks like an IG
// instance to every label-based query. Both tests are therefore applied
// everywhere the IG fleet is enumerated: a miner is a miner by name OR by label.
'use strict';

const MINER_PREFIX = 'cm-';
const MINER_LABEL_KEY = 'redroid.miner';
const MINER_LABEL = `${MINER_LABEL_KEY}=1`;

const bareName = (n) => String(n || '').replace(/^\/+/, '');

function isMinerName(name) {
  return bareName(name).startsWith(MINER_PREFIX);
}

// docker inspect labels (a plain object) OR `docker ps --format {{.Label "x"}}`
// (a bare "1"/"" string) OR the raw "a=1,b=2" form.
function hasMinerLabel(labels) {
  if (labels === undefined || labels === null) return false;
  if (typeof labels === 'string') {
    const raw = labels.trim();
    if (!raw) return false;
    if (!raw.includes('=')) return raw === '1';
    return raw.split(',').some(kv => {
      const i = kv.indexOf('=');
      return i > 0 && kv.slice(0, i).trim() === MINER_LABEL_KEY && kv.slice(i + 1).trim() === '1';
    });
  }
  if (typeof labels === 'object') return String(labels[MINER_LABEL_KEY] || '') === '1';
  return false;
}

function isMiner(name, labels) {
  return isMinerName(name) || hasMinerLabel(labels);
}

// `docker inspect` entry -> miner?
function isMinerInspect(c) {
  if (!c) return false;
  return isMiner(bareName(c.Name), c.Config && c.Config.Labels);
}

// Keep only IG-fleet inspect entries.
function igOnly(inspectList) {
  return (inspectList || []).filter(c => !isMinerInspect(c));
}

// Keep only IG-fleet names out of a `docker ps` name list.
function igNames(names) {
  return (names || []).map(bareName).filter(n => n && !isMinerName(n));
}

function minerError(name) {
  return new Error(`"${bareName(name)}" belongs to the Coin Miner section (${MINER_PREFIX}* / ${MINER_LABEL}) — ` +
    'it is not an IG Creator instance. Manage it in Emulator → Coin Miner.');
}

function assertNotMiner(name, labels) {
  if (isMiner(name, labels)) throw minerError(name);
}

module.exports = {
  MINER_PREFIX, MINER_LABEL, MINER_LABEL_KEY,
  bareName, isMinerName, hasMinerLabel, isMiner, isMinerInspect, igOnly, igNames,
  minerError, assertNotMiner,
};
