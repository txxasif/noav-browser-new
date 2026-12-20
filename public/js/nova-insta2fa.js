/* nova-insta2fa.js — "Create Insta 2FA" workspace (PayGo only).
 *
 * Turbo-style operations surface:
 *   - live worker cards with every stage (Lease → Task → Creds → Browser →
 *     Signup → 2FA → 2FA Mail → 2FA Key → OTP → Register → Done)
 *   - TG pool accounts with per-run selection + worker count
 *   - fixed-height execution log with colored lines
 *   - live KPIs and a single Start/Stop action
 *
 * API: /api/insta2fa/* (status, start, stop) + /api/tg/manager/status (pool)
 * SSE tag: route / engine / pipeline "insta2fa".
 */
(function () {
  'use strict';

  var root = null;
  var NP = window.NovaPoolPanel || {};
  var esc = NP.esc || function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var toast = NP.toast || function () {};

  var STAGES = [
    { id: 'lease', label: 'Lease' },
    { id: 'task', label: 'Task' },
    { id: 'creds', label: 'Creds' },
    { id: 'browser', label: 'Browser' },
    { id: 'signup', label: 'Signup' },
    { id: '2fa', label: '2FA' },
    { id: '2fa_mail', label: '2FA Mail' },
    { id: '2fa_key', label: '2FA Key' },
    { id: 'confirm', label: 'OTP' },
    { id: 'register', label: 'Register' },
    { id: 'done', label: 'Done' }
  ];
  var STAGE_INDEX = {};
  for (var si = 0; si < STAGES.length; si++) STAGE_INDEX[STAGES[si].id] = si;

  var S = {
    running: false,
    stats: { done: 0, failed: 0, active: 0, target: 0 },
    slots: [],
    slotMap: {},
    failReasons: {},
    workersSig: '',
    config: null,
    accounts: [],
    poolSig: '',
    selected: null,            // null = all eligible; array = explicit ids
    settings: { parallel: 2, target: 0, visible: true, nordRotate: false, useProxy: false, keepProxyFull: false, proxyCountry: 'DEFAULT' },
    proxyTotal: 0,
    proxyUsable: 0,
    globalProxies: [],
    proxyCountries: [
      'DEFAULT', 'RANDOM', 'US', 'CA', 'GB', 'DE', 'FR', 'IT',
      'NL', 'ES', 'SG', 'JP', 'AU', 'BD', 'PK', 'IN', 'PH', 'BR'
    ],
    logs: [],
    logsLoaded: false,
    statusInFlight: false,
    poolInFlight: false,
    workersRequest: 0
  };

  function $(id) { return document.getElementById(id); }
  function load(k, d) {
    try { var v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; }
  }
  function save(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {}
  }
  function h(v) { return esc(v == null ? '' : String(v)); }
  function clamp(n, lo, hi) { n = parseInt(n, 10); if (isNaN(n)) n = lo; return Math.max(lo, Math.min(hi, n)); }
  function pad2(n) { return n < 10 ? '0' + n : '' + n; }
  function clock() {
    var d = new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }
  function icon(name) {
    if (name === 'play') return '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
    if (name === 'stop') return '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="1.5"/></svg>';
    // Instagram-style rounded camera mark (owned stroke icon, no glyph stand-in)
    return '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.4" cy="6.6" r=".9" fill="currentColor" stroke="none"/></svg>';
  }
  function logClass(text) {
    var s = String(text || '').toLowerCase();
    if (/(fail|error|exception|traceback|dead end|❌|rejected|unavailable)/.test(s)) return 'is-err';
    if (/(submitted|accepted|2fa enabled|account registered|exited code=0|✔|success| ok:)/.test(s)) return 'is-ok';
    if (/(warn|⚠️|skip|retry|timeout|busy|waiting)/.test(s)) return 'is-warn';
    if (/^\[(insta2fa|native|tg:|slot)/.test(s)) return 'is-info';
    return '';
  }

  /* ---------- logs ---------- */
  var logFrame = 0;
  function pushLog(text, stamp) {
    text = String(text == null ? '' : text);
    if (!text) return;
    text.split(/\r?\n/).forEach(function (line) {
      if (!line) return;
      S.logs.push({ text: (stamp === false ? '' : '[' + clock() + '] ') + line, cls: logClass(line) });
    });
    if (S.logs.length > 800) S.logs = S.logs.slice(-800);
    if (!logFrame) {
      logFrame = requestAnimationFrame(function () { logFrame = 0; renderLog(); });
    }
  }
  function renderLog() {
    var el = $('i2f-log');
    var cnt = $('i2f-log-count');
    if (cnt) cnt.textContent = S.logs.length + (S.logs.length === 1 ? ' line' : ' lines');
    if (!el) return;
    var stick = (el.scrollHeight - el.scrollTop - el.clientHeight) < 90;
    var slice = S.logs.slice(-700);
    if (!slice.length) {
      el.innerHTML = '<div class="i2f-log-line is-info">Ready. Select TG pool accounts and press Start.</div>';
    } else {
      var html = '';
      for (var i = 0; i < slice.length; i++) {
        html += '<div class="i2f-log-line ' + slice[i].cls + '">' + h(slice[i].text) + '</div>';
      }
      el.innerHTML = html;
    }
    if (stick) el.scrollTop = el.scrollHeight;
  }

  /* ---------- HTML shell ---------- */
  function statCell(label, id, cls, title) {
    return '<div class="i2f-stat"' + (title ? ' title="' + h(title) + '"' : '') +
      '><div class="i2f-stat-label">' + h(label) + '</div>' +
      '<div class="i2f-stat-value ' + cls + '" id="' + id + '">0</div></div>';
  }
  function field(id, label, input, hint) {
    return '<div class="i2f-field"><label for="' + id + '">' + h(label) + '</label>' + input +
      (hint ? '<div class="i2f-hintline">' + h(hint) + '</div>' : '') + '</div>';
  }

  function shell() {
    root.innerHTML = [
      '<div class="i2f-head">',
        '<div class="i2f-title">',
          '<h1>' + icon('ig') + 'Create Insta 2FA <span class="i2f-paygo">PAYGO</span></h1>',
          '<p class="i2f-sub">PayGo <strong>Create Inst (2FA)</strong> → Android Web Engine native Instagram signup → bot-coded 2FA → <strong>Account registered</strong>. Runs in parallel on the TG pool accounts you select.</p>',
        '</div>',
        '<div class="i2f-live" id="i2f-live" role="status" aria-live="polite"><span class="i2f-orb"></span><span id="i2f-live-text">IDLE</span></div>',
      '</div>',

      '<div class="i2f-stats">',
        statCell('Created', 'i2f-stat-done', 'is-ok', 'Lifetime accounts created — persists across runs and server restarts'),
        statCell('Failed', 'i2f-stat-failed', 'is-err', 'Lifetime failed attempts — persists across runs and server restarts'),
        statCell('Active', 'i2f-stat-active', 'is-active', 'Workers currently active'),
        statCell('Target', 'i2f-stat-target', 'is-target', 'Target for the current/last run (0 = unlimited)'),
        statCell('TG Free', 'i2f-stat-free', 'is-free', 'Ready TG pool accounts that are free right now'),
      '</div>',

      '<div class="i2f-main">',
        '<section class="i2f-card i2f-config" aria-labelledby="i2f-config-title">',
          '<h2 id="i2f-config-title"><span>Run Configuration</span><span class="i2f-hint">PayGo · Create Inst (2FA)</span></h2>',
          '<form id="i2f-form" novalidate>',
            '<div class="i2f-row2">',
              field('i2f-parallel', 'Workers (parallel)',
                '<input id="i2f-parallel" name="parallel" type="number" min="1" max="20" step="1" value="2" inputmode="numeric" required>',
                'Simultaneous TG accounts'),
              field('i2f-target', 'Target (0 = ∞)',
                '<input id="i2f-target" name="target" type="number" min="0" step="1" value="0" inputmode="numeric">',
                'Successful accounts to create'),
            '</div>',

            '<div class="i2f-switchrow">',
              '<div><strong>Visible browser</strong><span class="i2f-hintline">Off = headless. On shows each Android Web Engine window.</span></div>',
              '<label class="switch" title="Show the Android Web Engine browser windows">',
                '<input id="i2f-visible" type="checkbox" name="visible" checked>',
                '<span class="slider"></span>',
              '</label>',
            '</div>',
            '<div class="i2f-switchrow">',
              '<div><strong>NordVPN rotate</strong><span class="i2f-hintline">USA ↔ Canada on Instagram IP blocks. Running cycles drain, then the next server is used.</span></div>',
              '<label class="switch" title="Rotate NordVPN between USA and Canada when Instagram blocks the IP (same core.vpn_rotate engine as Meta Creator)">',
                '<input id="i2f-nord" type="checkbox" name="nord_rotate" aria-label="NordVPN rotate between USA and Canada">',
                '<span class="slider"></span>',
              '</label>',
            '</div>',

            '<div class="i2f-switchrow">',
              '<div><strong>Use proxy (auto-off after IG session)</strong><span class="i2f-hintline">Routes signup through proxy, then disconnects right after "I agree" creates the IG session to save proxy data.</span></div>',
              '<label class="switch" title="Use proxy pool for signup, disconnect once IG sessionid is created">',
                '<input id="i2f-use-proxy" type="checkbox" name="use_proxy" aria-label="Use proxy with auto-disconnect after Instagram session">',
                '<span class="slider"></span>',
              '</label>',
            '</div>',

            '<div id="i2f-proxy-box" class="i2f-proxy-box" hidden>',
              '<div class="i2f-poolnote" style="margin:0 0 8px;">',
                '<span>Global Proxy Pool: <b id="i2f-proxy-usable">0</b> ready / <span id="i2f-proxy-count">0</span> total</span>',
                '<a href="#/proxy" style="color:var(--accent-cyan);text-decoration:none;font-size:11px;">Manage Global Proxy &rarr;</a>',
              '</div>',
              '<div id="i2f-proxy-preview" class="i2f-proxy-preview"></div>',
              '<div class="i2f-field">',
                '<label for="i2f-proxy-country">Proxy Country (Kukie-style -country-XX rewrite)</label>',
                '<select id="i2f-proxy-country" name="proxy_country" class="i2f-select"></select>',
              '</div>',
              '<div class="i2f-switchrow" style="margin:0 0 10px;">',
                '<div><strong>Keep proxy ON after "I agree"</strong><span class="i2f-hintline">ON = keep proxy through 2FA (no IP switch). OFF = auto-disconnect proxy after "I agree" / clean feed to save data.</span></div>',
                '<label class="switch" title="Enable or disable keeping the proxy connected after I agree / clean feed">',
                  '<input id="i2f-keep-proxy" type="checkbox" name="keep_proxy_full" aria-label="Keep proxy ON after I agree">',
                  '<span class="slider"></span>',
                '</label>',
              '</div>',
              '<div class="i2f-field" style="margin-bottom:0;">',
                '<label for="i2f-proxy-list">Quick-add to Global Proxy Pool (1 per line)</label>',
                '<textarea id="i2f-proxy-list" class="i2f-textarea" rows="2" placeholder="host:port:user:pass or http://user:pass@host:port"></textarea>',
                '<div class="i2f-proxy-bar">',
                  '<span class="i2f-hintline" id="i2f-proxy-status">Connected to Global Proxy Pool</span>',
                  '<button type="button" class="i2f-btn-ghost" id="i2f-save-proxies">Add to Global Pool</button>',
                '</div>',
              '</div>',
            '</div>',

            '<div class="i2f-poolnote">',
              '<span>Using <b id="i2f-sel-count">0</b> of <span id="i2f-ready-count">0</span> ready TG profiles</span>',
              '<a href="#/manager" style="color:var(--accent-cyan);text-decoration:none;font-size:11px;">Manage pool &rarr;</a>',
            '</div>',

            '<div class="i2f-actions">',
              '<button type="submit" id="i2f-start" class="btn btn-primary">' + icon('play') + 'Start</button>',
              '<button type="button" id="i2f-stop" class="btn btn-danger" hidden>' + icon('stop') + 'Stop</button>',
            '</div>',
          '</form>',
          '<dl class="i2f-runtime" aria-label="Workspace runtime">',
            '<div><dt>Engine</dt><dd>Android Web Engine</dd></div>',
            '<div><dt>2FA email</dt><dd>Requested from PayGo bot</dd></div>',
            '<div><dt>Follow pass</dt><dd>Skipped</dd></div>',
            '<div><dt>NordVPN</dt><dd id="i2f-runtime-vpn">Off</dd></div>',
            '<div><dt>Proxy</dt><dd id="i2f-runtime-proxy">Off</dd></div>',
          '</dl>',
        '</section>',

        '<section class="i2f-card i2f-logcard" aria-labelledby="i2f-log-title">',
          '<h2 id="i2f-log-title"><span>Execution Log</span>',
            '<span style="display:flex;align-items:center;gap:8px;">',
              '<span class="i2f-hint" id="i2f-log-count">0 lines</span>',
              '<button type="button" class="i2f-btn-ghost" id="i2f-clear-log">Clear</button>',
            '</span>',
          '</h2>',
          '<div id="i2f-log" class="i2f-log log-container" role="log" aria-live="polite" aria-label="Create Insta 2FA execution log"></div>',
        '</section>',
      '</div>',

      '<section class="i2f-card" style="margin-bottom:16px;" aria-labelledby="i2f-workers-title">',
        '<h2 id="i2f-workers-title"><span>Workers</span><span class="i2f-hint" id="i2f-workers-hint"></span></h2>',
        '<div id="i2f-fail-reasons" class="i2f-fail-list" hidden></div>',
        '<div id="i2f-workers" class="i2f-workers"></div>',
      '</section>',

      '<section class="i2f-card" aria-labelledby="i2f-pool-title">',
        '<h2 id="i2f-pool-title"><span>TG Pool <span class="i2f-hint" id="i2f-pool-hint"></span></span>',
          '<span style="display:flex;align-items:center;gap:6px;">',
            '<button type="button" class="i2f-btn-ghost" id="i2f-pool-all" title="Use every connected MTProto account in the pool">All ready</button>',
            '<button type="button" class="i2f-btn-ghost" id="i2f-pool-none" title="Deselect every TG account">None</button>',
          '</span>',
        '</h2>',
        '<div id="i2f-pool" class="i2f-pool"></div>',
      '</section>'
    ].join('');

    var par = $('i2f-parallel'), tgt = $('i2f-target'), vis = $('i2f-visible');
    if (par) par.value = S.settings.parallel;
    if (tgt) tgt.value = S.settings.target;
    if (vis) vis.checked = !!S.settings.visible;
    populateProxyCountries();
    syncNordUi();
    syncProxyUi();
  }

  function populateProxyCountries() {
    var sel = $('i2f-proxy-country');
    if (!sel) return;
    var labels = {
      DEFAULT: 'As-is (Default)',
      RANDOM: 'Random Country',
      US: 'United States (US)', CA: 'Canada (CA)', GB: 'United Kingdom (GB)',
      DE: 'Germany (DE)', FR: 'France (FR)', IT: 'Italy (IT)',
      NL: 'Netherlands (NL)', ES: 'Spain (ES)', SG: 'Singapore (SG)',
      JP: 'Japan (JP)', AU: 'Australia (AU)', BD: 'Bangladesh (BD)',
      PK: 'Pakistan (PK)', IN: 'India (IN)', PH: 'Philippines (PH)', BR: 'Brazil (BR)'
    };
    sel.innerHTML = (S.proxyCountries || []).map(function (cc) {
      return '<option value="' + h(cc) + '">' + h(labels[cc] || cc) + '</option>';
    }).join('');
    sel.value = S.settings.proxyCountry || 'DEFAULT';
  }

  function syncNordUi() {
    var n = $('i2f-nord');
    if (n) n.checked = !!S.settings.nordRotate;
    var r = $('i2f-runtime-vpn');
    if (r) r.textContent = S.settings.nordRotate ? 'USA ↔ Canada · on blocks' : 'Off';
  }

  function syncProxyUi() {
    var up = $('i2f-use-proxy');
    if (up) up.checked = !!S.settings.useProxy;
    var kp = $('i2f-keep-proxy');
    if (kp) kp.checked = !!S.settings.keepProxyFull;
    var box = $('i2f-proxy-box');
    if (box) box.hidden = !S.settings.useProxy;
    var sel = $('i2f-proxy-country');
    if (sel && sel.value !== S.settings.proxyCountry) sel.value = S.settings.proxyCountry || 'DEFAULT';
    var cnt = $('i2f-proxy-count');
    if (cnt) cnt.textContent = String(S.proxyTotal || 0);
    var us = $('i2f-proxy-usable');
    if (us) us.textContent = String(S.proxyUsable || 0);
    var rp = $('i2f-runtime-proxy');
    if (rp) {
      rp.textContent = S.settings.useProxy
        ? ((S.settings.proxyCountry || 'DEFAULT') + ' · Global (' + (S.proxyUsable || 0) + ' ready) · ' + (S.settings.keepProxyFull ? 'kept ON after I agree' : 'auto-off after I agree'))
        : 'Off';
    }
    var prev = $('i2f-proxy-preview');
    if (prev) {
      var list = S.globalProxies || [];
      if (!list.length) {
        prev.innerHTML = '<div class="i2f-hintline">No proxies in Global Pool yet — add below or in Proxy tab.</div>';
      } else {
        prev.innerHTML = list.slice(0, 8).map(function (p) {
          var ok = p.status === 'ok' || p.status === 'unknown';
          return '<div class="i2f-proxy-row">' +
            '<span class="i2f-proxy-dot ' + (ok ? 'is-ok' : 'is-bad') + '"></span>' +
            '<span class="i2f-proxy-host">' + h(p.host) + ':' + h(p.port) + '</span>' +
            '<span class="i2f-proxy-user">' + h(p.user || '') + '</span>' +
          '</div>';
        }).join('') + (list.length > 8 ? '<div class="i2f-hintline" style="margin-top:4px;">+ ' + (list.length - 8) + ' more in Global Proxy Pool</div>' : '');
      }
    }
  }

  function loadProxiesFromServer() {
    var pGlobal = fetch('/api/igv2/proxies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j) return;
        var list = Array.isArray(j.proxies) ? j.proxies : [];
        S.globalProxies = list;
        var sum = j.summary || {};
        S.proxyTotal = Number(sum.proxies != null ? sum.proxies : list.length) || 0;
        S.proxyUsable = Number(sum.usable != null ? sum.usable : list.filter(function (p) {
          return p && (p.status === 'ok' || p.status === 'unknown');
        }).length) || 0;
      })
      .catch(function () {});

    var pPref = fetch('/api/insta2fa/proxies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j || !j.ok) return;
        if (Array.isArray(j.countries) && j.countries.length) {
          S.proxyCountries = j.countries;
          populateProxyCountries();
        }
        if (j.country) S.settings.proxyCountry = String(j.country).toUpperCase();
        if (!S.globalProxies.length && j.count) {
          S.proxyTotal = Number(j.count) || 0;
          S.proxyUsable = Number(j.usable) || 0;
        }
      })
      .catch(function () {});

    return Promise.all([pGlobal, pPref]).then(function () { syncProxyUi(); });
  }

  function saveProxiesToServer(silent) {
    var ta = $('i2f-proxy-list');
    var raw = ta ? ta.value.trim() : '';
    var prefReq = fetch('/api/insta2fa/proxies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !!S.settings.useProxy, country: S.settings.proxyCountry || 'DEFAULT' })
    }).then(function (r) { return r.json(); }).catch(function () { return null; });

    if (!raw) {
      return prefReq.then(function () { return loadProxiesFromServer(); });
    }
    return fetch('/api/igv2/proxies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: raw })
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (ta) ta.value = '';
      var added = (j && typeof j.added === 'number') ? j.added : 0;
      var dup = (j && typeof j.duplicate === 'number') ? j.duplicate : 0;
      var stEl = $('i2f-proxy-status');
      if (stEl) stEl.textContent = 'Added ' + added + (dup ? (' (' + dup + ' dup)') : '') + ' to Global Pool';
      if (!silent) toast('Added ' + added + ' proxy' + (added === 1 ? '' : 'ies') + ' to Global Proxy Pool.', 'success', 3500);
      return prefReq.then(function () { return loadProxiesFromServer(); });
    }).catch(function (e) {
      if (!silent) toast('Failed to add proxies: ' + e, 'error', 6000);
    });
  }

  /* ---------- pool ---------- */
  function eligibleAccounts() {
    return (S.accounts || []).filter(function (a) {
      return a && a.logged_in === true && a.enabled !== false &&
        String(a.mode || '').toLowerCase() === 'mtproto';
    });
  }
  function selectedIds() {
    var elig = eligibleAccounts();
    if (S.selected === null) return elig.map(function (a) { return a.id; });
    var set = {};
    (S.selected || []).forEach(function (id) { set[String(id)] = 1; });
    return elig.filter(function (a) { return set[String(a.id)]; }).map(function (a) { return a.id; });
  }
  function poolHint() {
    var elig = eligibleAccounts();
    var free = elig.filter(function (a) { return a.free === true; }).length;
    var busy = elig.filter(function (a) { return a.status === 'busy'; }).length;
    return elig.length + ' ready · ' + free + ' free · ' + busy + ' busy';
  }
  function updatePoolSummary() {
    var elig = eligibleAccounts();
    var sel = selectedIds();
    var sc = $('i2f-sel-count'), rc = $('i2f-ready-count'), ph = $('i2f-pool-hint');
    if (sc) sc.textContent = String(sel.length);
    if (rc) rc.textContent = String(elig.length);
    if (ph) ph.textContent = poolHint();
    var sf = $('i2f-stat-free');
    if (sf) sf.textContent = String(elig.filter(function (a) { return a.free === true; }).length);
    renderControls();
  }
  function accountCard(a, selected) {
    var elig = a.logged_in === true && a.enabled !== false && String(a.mode || '').toLowerCase() === 'mtproto';
    var busy = a.status === 'busy';
    var cls = 'i2f-account' +
      (selected ? ' is-selected' : '') +
      (busy ? ' is-busy' : '') +
      (!elig ? ' is-off' : (busy ? '' : ' is-free'));
    var state = busy ? 'BUSY' : (!a.logged_in ? 'OFFLINE' : (a.enabled === false ? 'OFF' : 'READY'));
    var sub = busy
      ? ('busy' + (a.busy_bot ? ' · ' + a.busy_bot : ''))
      : (a.tasks_done ? (a.tasks_done + ' tasks done') : 'idle');
    if (a.mode && String(a.mode).toLowerCase() !== 'mtproto') sub = a.mode + ' · not usable here';
    return '<label class="' + cls + '" title="' + h((a.name || a.id) + (busy ? ' — busy in ' + (a.busy_bot || 'worker') : '')) + '">' +
      '<input type="checkbox" class="i2f-acct-check" data-account-id="' + h(a.id) + '"' +
        (selected ? ' checked' : '') + (elig ? '' : ' disabled') + '>' +
      '<span class="i2f-acct-top">' +
        '<span class="i2f-acct-dot"></span>' +
        '<span class="i2f-acct-name">' + h(a.name || a.label || a.id) + '</span>' +
        '<span class="i2f-acct-state">' + h(state) + '</span>' +
      '</span>' +
      '<span class="i2f-acct-meta"><span>' + h(a.id) + '</span><span>' + h(a.phone || '') + '</span></span>' +
      '<span class="i2f-acct-sub">' + h(sub) + '</span>' +
    '</label>';
  }
  function renderPool(force) {
    var accounts = S.accounts || [];
    var sig = accounts.map(function (a) {
      return [a.id, a.name || a.label || '', a.phone || '', a.status || '', a.busy_bot || '',
        a.logged_in ? 1 : 0, a.enabled === false ? 0 : 1, a.mode || '', a.tasks_done || 0].join(':');
    }).join('|');
    var selKey = JSON.stringify(S.selected);
    if (!force && sig === S.poolSig && selKey === S._poolSelKey) {
      updatePoolSummary();
      return;
    }
    S.poolSig = sig;
    S._poolSelKey = selKey;
    var el = $('i2f-pool');
    if (!el) return;
    if (!accounts.length) {
      el.innerHTML = '<div class="i2f-empty">TG pool is empty. <a href="#/manager" style="color:var(--accent-cyan);text-decoration:none;">Connect an account in TG Manager &rarr;</a></div>';
    } else {
      var sel = {};
      selectedIds().forEach(function (id) { sel[String(id)] = 1; });
      el.innerHTML = accounts.map(function (a) { return accountCard(a, !!sel[String(a.id)]); }).join('');
    }
    updatePoolSummary();
  }
  function onAccountToggle(id, checked) {
    var elig = eligibleAccounts();
    var selIds = selectedIds();
    var set = {};
    selIds.forEach(function (x) { set[String(x)] = 1; });
    if (checked) set[String(id)] = 1; else delete set[String(id)];
    var arr = elig.filter(function (a) { return set[String(a.id)]; }).map(function (a) { return a.id; });
    S.selected = arr.length === elig.length ? null : arr;
    save('i2f_accounts', S.selected);
    var card = document.querySelector('#i2f-pool .i2f-account input[data-account-id="' + (window.CSS && CSS.escape ? CSS.escape(String(id)) : String(id)) + '"]');
    if (card && card.closest) card.closest('.i2f-account').classList.toggle('is-selected', checked && elig.length > 0);
    S._poolSelKey = JSON.stringify(S.selected);
    updatePoolSummary();
  }
  function refreshPool() {
    if (S.poolInFlight) return Promise.resolve();
    S.poolInFlight = true;
    return fetch('/api/tg/manager/status', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        S.accounts = (j && Array.isArray(j.accounts)) ? j.accounts : [];
        renderPool(false);
      })
      .catch(function () {})
      .then(function () { S.poolInFlight = false; });
  }

  /* ---------- workers ---------- */
  function slotStateLabel(s) {
    if (!s) return 'IDLE';
    if (s.state === 'done') return 'DONE';
    if (s.state === 'error') return 'FAILED';
    if (s.state === 'active') return (s.stage === 'lease' && !s.tg) ? 'WAITING' : 'RUNNING';
    return 'IDLE';
  }
  function workerCard(s, idx) {
    var state = s.state || 'idle';
    var stateCls = state === 'done' ? 'is-done' : (state === 'error' ? 'is-error' : (state === 'active' ? 'is-active' : ''));
    var stage = String(s.stage || 'lease');
    var cur = STAGE_INDEX[stage];
    if (cur == null) cur = 0;
    var done = state === 'done' || stage === 'done';
    var failed = state === 'error';
    var pct = done ? 100 : Math.max(4, Math.round(((cur + 1) / STAGES.length) * 100));
    var pills = '';
    for (var i = 0; i < STAGES.length; i++) {
      var pc = 'i2f-stage';
      if (done || i < cur) pc += ' is-passed';
      else if (failed && i === cur) pc += ' is-fail';
      else if (!failed && i === cur) pc += ' is-now';
      pills += '<span class="' + pc + '">' + h(STAGES[i].label) + '</span>';
    }
    var tg = s.tg ? '<span class="i2f-w-tg">' + h(s.tg) + '</span>' : '';
    var user = s.login ? '<span class="i2f-w-user">@' + h(s.login) + '</span>' : '';
    var detail = s.detail || (state === 'active' ? 'Working…' : '');
    return '<div class="i2f-worker ' + stateCls + '">' +
      '<div class="i2f-w-top">' +
        '<div class="i2f-w-id"><span>Worker ' + pad2(idx + 1) + '</span>' + tg + user + '</div>' +
        '<span class="i2f-w-state">' + h(slotStateLabel(s)) + '</span>' +
      '</div>' +
      '<div class="i2f-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + pct + '"><span style="width:' + pct + '%"></span></div>' +
      '<div class="i2f-stages">' + pills + '</div>' +
      '<div class="i2f-w-msg" title="' + h(detail) + '">' + h(detail) + '</div>' +
    '</div>';
  }
  function renderWorkers(force) {
    var el = $('i2f-workers');
    if (!el) return;
    var slots = (S.slots || []).slice().sort(function (a, b) {
      return parseInt(a.slot_id, 10) - parseInt(b.slot_id, 10);
    });
    var sig = JSON.stringify(slots.map(function (s) {
      return [s.slot_id, s.state, s.stage, s.tg, s.login, s.detail, s.email];
    }));
    if (!force && sig === S.workersSig) return;
    S.workersSig = sig;
    var hint = $('i2f-workers-hint');
    if (hint) {
      var active = slots.filter(function (s) { return s.state === 'active'; }).length;
      hint.textContent = slots.length ? (active + ' active · ' + slots.length + ' worker' + (slots.length === 1 ? '' : 's')) : '';
    }
    if (!slots.length) {
      el.innerHTML = '<div class="i2f-empty">No workers yet. Select TG accounts and press <b>Start</b> — each card tracks <b>Lease → Task → Creds → Browser → Signup → 2FA → 2FA Mail → 2FA Key → OTP → Register → Done</b>.</div>';
      return;
    }
    el.innerHTML = slots.map(workerCard).join('');
  }
  function renderFailReasons() {
    var el = $('i2f-fail-reasons');
    if (!el) return;
    var rows = Object.keys(S.failReasons || {}).map(function (k) {
      return { why: k, n: Number(S.failReasons[k]) || 0 };
    }).filter(function (x) { return x.n > 0; }).sort(function (a, b) { return b.n - a.n; });
    if (!rows.length) { el.hidden = true; el.innerHTML = ''; return; }
    el.hidden = false;
    el.innerHTML = '<div class="i2f-fail-head">Failure reasons · this run</div>' +
      rows.slice(0, 5).map(function (x) {
        return '<div class="i2f-fail-row"><span class="i2f-fail-n">×' + x.n + '</span>' +
          '<span class="i2f-fail-why" title="' + h(x.why) + '">' + h(x.why) + '</span></div>';
      }).join('');
  }
  function setSlotFromEvent(ev) {
    var sid = String(ev.slot_id || '');
    if (!sid) return;
    var cur = S.slotMap[sid];
    if (!cur) {
      cur = { slot_id: sid, state: 'active', stage: 'lease', detail: '', tg: '', login: '', email: '' };
    }
    if (ev.stage === 'error') {
      cur.state = 'error';
      cur.detail = ev.detail || 'Failed';
    } else {
      cur.stage = ev.stage;
      cur.detail = ev.detail || '';
      cur.state = ev.stage === 'done' ? 'done' : 'active';
      if (ev.stage === 'lease' && !ev.tg) {
        cur.tg = ''; cur.login = ''; cur.email = '';
      }
    }
    if (ev.tg) cur.tg = ev.tg;
    if (ev.login) cur.login = ev.login;
    if (ev.email) cur.email = ev.email;
    cur.updated_at = Date.now();
    S.slotMap[sid] = cur;
    S.slots = Object.keys(S.slotMap).sort(function (a, b) { return parseInt(a, 10) - parseInt(b, 10); })
      .map(function (k) { return S.slotMap[k]; });
    renderWorkers(false);
    renderStats();
  }

  /* ---------- stats / controls ---------- */
  function renderStats() {
    var d = $('i2f-stat-done'), f = $('i2f-stat-failed'), a = $('i2f-stat-active'), t = $('i2f-stat-target');
    var done = Number(S.stats.done) || 0, fail = Number(S.stats.failed) || 0;
    var active = (S.slots || []).filter(function (s) { return s.state === 'active'; }).length;
    if (!active && S.running && Number(S.stats.active)) active = Number(S.stats.active) || 0;
    if (d) d.textContent = String(done);
    if (f) f.textContent = String(fail);
    if (a) a.textContent = String(active);
    if (t) {
      var tgt = Number(S.stats.target) || Number(S.settings.target) || 0;
      t.textContent = tgt ? String(tgt) : '∞';
    }
    var badge = $('insta2fa-badge');
    if (badge) badge.textContent = String(done);
  }
  function renderControls() {
    var running = !!S.running;
    var start = $('i2f-start'), stop = $('i2f-stop');
    var selN = selectedIds().length;
    if (start) {
      start.hidden = running;
      start.disabled = running || selN === 0;
      start.title = selN === 0 ? 'Select at least one ready TG account in the pool below' : 'Start Create Insta 2FA';
    }
    if (stop) {
      stop.hidden = !running;
      stop.disabled = !running;
    }
    ['i2f-parallel', 'i2f-target', 'i2f-visible', 'i2f-nord', 'i2f-use-proxy', 'i2f-keep-proxy', 'i2f-proxy-country', 'i2f-proxy-list', 'i2f-save-proxies'].forEach(function (id) {
      var el = $(id); if (el) el.disabled = running;
    });
    var live = $('i2f-live'), lt = $('i2f-live-text');
    if (live) live.classList.toggle('is-on', running);
    if (lt) lt.textContent = running ? 'RUNNING' : 'IDLE';
    var allBtn = $('i2f-pool-all'), noneBtn = $('i2f-pool-none');
    if (allBtn) allBtn.disabled = running;
    if (noneBtn) noneBtn.disabled = running;
    root.setAttribute('aria-busy', running ? 'true' : 'false');
  }

  /* ---------- run control ---------- */
  function readSettings() {
    var par = $('i2f-parallel'), tgt = $('i2f-target'), vis = $('i2f-visible'), nord = $('i2f-nord');
    var up = $('i2f-use-proxy'), kp = $('i2f-keep-proxy'), pc = $('i2f-proxy-country');
    S.settings.parallel = clamp(par ? par.value : S.settings.parallel, 1, 20);
    S.settings.target = clamp(tgt ? tgt.value : S.settings.target, 0, 100000);
    S.settings.visible = vis ? !!vis.checked : true;
    S.settings.nordRotate = nord ? !!nord.checked : !!S.settings.nordRotate;
    S.settings.useProxy = up ? !!up.checked : !!S.settings.useProxy;
    S.settings.keepProxyFull = kp ? !!kp.checked : !!S.settings.keepProxyFull;
    S.settings.proxyCountry = pc ? String(pc.value || 'DEFAULT').toUpperCase() : (S.settings.proxyCountry || 'DEFAULT');
    if (par) par.value = S.settings.parallel;
    if (tgt) tgt.value = S.settings.target;
    save('i2f_parallel', S.settings.parallel);
    save('i2f_target', S.settings.target);
    save('i2f_visible', S.settings.visible);
    save('i2f_nord', S.settings.nordRotate);
    save('i2f_use_proxy', S.settings.useProxy);
    save('i2f_keep_proxy_full', S.settings.keepProxyFull);
    save('i2f_proxy_country', S.settings.proxyCountry);
    syncNordUi();
    syncProxyUi();
  }
  function start() {
    if (S.running) return;
    readSettings();
    var ids = selectedIds();
    if (!ids.length) {
      toast('Select at least one ready TG account in the pool below.', 'error', 7000);
      return;
    }
    var launchNow = function () {
      var body = {
        parallel: S.settings.parallel,
        target: S.settings.target,
        headless: !S.settings.visible,
        nord_rotate: !!S.settings.nordRotate,
        use_proxy: !!S.settings.useProxy,
        keep_proxy_full: !!S.settings.keepProxyFull,
        proxy_country: S.settings.proxyCountry || 'DEFAULT',
        accounts: ids
      };
      S.logs = [];
      renderLog();
      pushLog('Starting PayGo • 📱 Create Inst (2FA) — ' + body.parallel + ' worker' +
        (body.parallel === 1 ? '' : 's') + ' · target ' + (body.target || '∞') + ' · ' +
        (body.headless ? 'headless' : 'visible browser') +
        (body.use_proxy ? (' · proxy ' + body.proxy_country + ' (auto-off after IG)') : '') +
        ' · ' + ids.length + ' TG account' + (ids.length === 1 ? '' : 's'));
      fetch('/api/insta2fa/start', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
      }).then(function (r) { return r.json(); }).then(function (j) {
        if (j && (j.ok || j.status === 'SUCCESS')) {
          S.running = true;
          S.config = j.config || body;
          S.stats = Object.assign({}, S.stats, { active: body.parallel, target: body.target });
          S.slots = [];
          S.slotMap = {};
          for (var i = 0; i < body.parallel; i++) {
            var sid = String(700 + i);
            S.slotMap[sid] = { slot_id: sid, state: 'active', stage: 'lease',
              detail: 'Waiting for a free TG profile…', tg: '', login: '', email: '' };
            S.slots.push(S.slotMap[sid]);
          }
          S.workersSig = '';
          renderStats(); renderWorkers(true); renderControls();
          setTimeout(refreshStatus, 500);
        } else {
          toast((j && j.error) || 'Could not start Create Insta 2FA.', 'error', 8000);
        }
      }).catch(function (e) {
        toast('Start failed: ' + e, 'error', 8000);
      });
    };
    if (S.settings.useProxy) {
      saveProxiesToServer(true).then(launchNow);
    } else {
      launchNow();
    }
  }
  function stop() {
    fetch('/api/insta2fa/stop', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function (r) { return r.json(); }).then(function () {
      toast('Stopping Create Insta 2FA…', 'info');
    }).catch(function () {});
  }

  /* ---------- polling / SSE ---------- */
  function refreshStatus() {
    if (S.statusInFlight) return Promise.resolve();
    S.statusInFlight = true;
    return fetch('/api/insta2fa/status', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j) return;
        var was = S.running;
        S.running = !!j.running;
        S.config = j.config || null;
        if (S.running && S.config && typeof S.config.nord_rotate === 'boolean') {
          S.settings.nordRotate = S.config.nord_rotate;
          syncNordUi();
        }
        S.stats = Object.assign({ done: 0, failed: 0, active: 0, target: 0 }, j.stats || {});
        S.failReasons = (j && j.fail_reasons && typeof j.fail_reasons === 'object') ? j.fail_reasons : {};
        if (Array.isArray(j.slots)) {
          S.slots = j.slots;
          S.slotMap = {};
          for (var i = 0; i < S.slots.length; i++) {
            var s = S.slots[i];
            if (s && s.slot_id) S.slotMap[String(s.slot_id)] = s;
          }
        }
        if (!S.logsLoaded) {
          S.logsLoaded = true;
          if (j.logs && j.logs.length && !S.logs.length) {
            j.logs.forEach(function (line) { pushLog(line, false); });
          }
        }
        renderStats(); renderWorkers(false); renderFailReasons(); renderControls();
        if (was && !S.running) {
          pushLog('— run ended —');
          refreshPool();
        }
      })
      .catch(function () {})
      .then(function () { S.statusInFlight = false; });
  }

  function onEvent(d) {
    if (!d) return;
    if (d.route !== 'insta2fa' && d.engine !== 'insta2fa' && d.pipeline !== 'insta2fa') return;
    if (d.type === 'log' && d.message) {
      pushLog(d.message);
      return;
    }
    if (d.type === 'insta2fa_step') {
      setSlotFromEvent(d);
      return;
    }
    if (d.type === 'insta2fa_slots' && Array.isArray(d.slots)) {
      S.slots = d.slots;
      S.slotMap = {};
      for (var i = 0; i < S.slots.length; i++) {
        if (S.slots[i] && S.slots[i].slot_id) S.slotMap[String(S.slots[i].slot_id)] = S.slots[i];
      }
      renderWorkers(false);
      renderStats();
      return;
    }
    if (d.type === 'insta2fa_stats') {
      S.stats.done = Number(d.done) || 0;
      S.stats.failed = Number(d.failed) || 0;
      S.stats.target = Number(d.target) || 0;
      if (d.running === false) S.running = false;
      renderStats(); renderControls();
      return;
    }
    if (d.type === 'insta2fa_status' && d.running === false) {
      S.running = false; renderControls(); refreshStatus();
      return;
    }
    if (d.type === 'status' && d.running === false) {
      S.running = false; renderControls(); refreshStatus();
    }
  }

  function wire() {
    var form = $('i2f-form');
    if (form) form.addEventListener('submit', function (e) { e.preventDefault(); start(); });
    var stopBtn = $('i2f-stop');
    if (stopBtn) stopBtn.addEventListener('click', function (e) { e.preventDefault(); stop(); });
    var clearBtn = $('i2f-clear-log');
    if (clearBtn) clearBtn.addEventListener('click', function () { S.logs = []; renderLog(); });
    var allBtn = $('i2f-pool-all');
    if (allBtn) allBtn.addEventListener('click', function () {
      S.selected = null; save('i2f_accounts', null); renderPool(true);
    });
    var noneBtn = $('i2f-pool-none');
    if (noneBtn) noneBtn.addEventListener('click', function () {
      S.selected = []; save('i2f_accounts', []); renderPool(true);
    });
    var saveProxBtn = $('i2f-save-proxies');
    if (saveProxBtn) saveProxBtn.addEventListener('click', function () {
      readSettings();
      saveProxiesToServer(false);
    });
    root.addEventListener('change', function (e) {
      var t = e.target;
      if (!t) return;
      if (t.id === 'i2f-parallel' || t.id === 'i2f-target' || t.id === 'i2f-visible' ||
          t.id === 'i2f-nord' || t.id === 'i2f-use-proxy' || t.id === 'i2f-keep-proxy' || t.id === 'i2f-proxy-country') {
        readSettings();
        if (t.id === 'i2f-use-proxy' || t.id === 'i2f-proxy-country') saveProxiesToServer(true);
      } else if (t.classList && t.classList.contains('i2f-acct-check')) {
        onAccountToggle(t.getAttribute('data-account-id'), t.checked);
      }
    });
    root.addEventListener('input', function (e) {
      if (e.target && (e.target.id === 'i2f-parallel' || e.target.id === 'i2f-target')) {
        // Live summary while typing; do not persist a half-typed number.
        S.settings.parallel = clamp($('i2f-parallel').value, 1, 20);
        S.settings.target = clamp($('i2f-target').value, 0, 100000);
      }
    });
  }

  function boot() {
    root = $('insta2fa-root');
    if (!root || root.getAttribute('data-i2f-booted') === '1') return;
    root.setAttribute('data-i2f-booted', '1');
    S.settings.parallel = load('i2f_parallel', 2);
    S.settings.target = load('i2f_target', 0);
    S.settings.visible = load('i2f_visible', true);
    S.settings.nordRotate = load('i2f_nord', false);
    S.settings.useProxy = load('i2f_use_proxy', false);
    S.settings.keepProxyFull = load('i2f_keep_proxy_full', false);
    S.settings.proxyCountry = load('i2f_proxy_country', 'DEFAULT');
    S.selected = load('i2f_accounts', null);
    if (!Array.isArray(S.selected) && S.selected !== null) S.selected = null;
    shell();
    wire();
    loadProxiesFromServer();
    renderStats();
    renderPool(true);
    renderWorkers(true);
    renderFailReasons();
    renderLog();
    renderControls();
    refreshStatus();
    refreshPool();
    if (NP.subscribe) NP.subscribe(onEvent, 'insta2fa');
    else {
      // Fallback SSE connection if the shared helper is absent.
      try {
        var es = new EventSource('/api/meta-insta/events');
        es.onmessage = function (ev) {
          try {
            var d = JSON.parse(ev.data);
            if (d && d.type === 'batch' && Array.isArray(d.items)) d.items.forEach(onEvent);
            else onEvent(d);
          } catch (err) {}
        };
      } catch (err) {}
    }
    setInterval(function () {
      if (root && root.offsetParent !== null && !document.hidden) refreshStatus();
    }, 1200);
    setInterval(function () {
      if (root && root.offsetParent !== null && !document.hidden) refreshPool();
    }, 4000);
    window.addEventListener('nova:view-changed', function (e) {
      if (e && e.detail && e.detail.viewId === 'view-insta2fa') {
        refreshStatus(); refreshPool(); loadProxiesFromServer();
      }
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
