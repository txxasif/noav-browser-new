/* nova-igv4.js — "IG Creator - v4" panel (WEB route: AZ-bot number → instagram.com → cookies).
 *
 * Chain per creator (learned live 2026-11-09):
 *   1. NUMBER  — @aznumber87_bot (GET NUMBER → INSTAGRAM → Italy IG) via tg_numbers
 *   2. SIGNUP  — instagram.com → sign up → +39… → SMS code (10 s ladder + 3 resends → next number)
 *   3. PROFILE — password → birthday (MM/DD/YYYY) → name → username → I agree
 *   4. ONBOARD — /accounts/registered carousel: Skip / Not now until the feed (off-screen slides ignored)
 *   5. BANK    — cookies/igv4_<handle>.{header,json} (HttpOnly sessionid) + data/igv4_creds.txt
 *
 * Engine call: POST /api/igv4/start { creators, parallel, headless, numbers, tg, password }
 * SSE route tag: igv4 (own slot — never disturbs Meta/IG/TG/v2/v3 engines).
 */
(function () {
  'use strict';

  var root = null, timer = null;
  var state = { running: false, startedAt: 0 };
  var MAX_LOG = 500;
  var ROUTE = 'igv4';

  function $(id) { return document.getElementById(id); }
  var toast = NovaPoolPanel.toast;
  var statCard = NovaPoolPanel.statCard;
  var buf = NovaPoolPanel.logBuffer(MAX_LOG);

  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="margin-bottom:1rem;">' +
        '<div class="page-title-row" style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;flex-wrap:wrap;">' +
          '<div><h2 style="margin:0;display:flex;align-items:center;gap:.5rem;">' +
            '<i class="fa-brands fa-instagram" style="color:#a3e635;"></i> IG Creator - v4' +
            '<span class="nav-pill nav-pill--tool" style="background:rgba(163,230,53,.15);color:#a3e635;">WEB</span>' +
          '</h2>' +
          '<p style="margin:.4rem 0 0;color:var(--text-dim);font-size:.85rem;">Number → instagram.com signup → full onboarding → cookies. No Meta account, no emulator.</p></div>' +
          '<div class="creator-actions" style="display:flex;gap:.5rem;align-items:center;">' +
            '<button id="igv4-start" type="button" class="btn btn-primary"><i class="fa-solid fa-play"></i> Start v4</button>' +
            '<button id="igv4-stop" type="button" class="btn btn-danger" style="display:none;"><i class="fa-solid fa-stop"></i> Stop</button>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;">' +
        statCard('BANKED (accounts)', 'igv4-kpi-ok', '', '#a3e635') +
        statCard('RUNS (attempts)', 'igv4-kpi-total', '', '#a5b4fc') +
        statCard('COOKIE FILES', 'igv4-kpi-files', '', '#38bdf8') +
        statCard('ENGINE', 'igv4-kpi-status', 'idle', '#f59e0b') +
      '</div>' +

      '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .9rem;"><i class="fa-solid fa-sliders" style="color:#a3e635;"></i> v4 Settings</h3>' +
        '<div class="creator-grid">' +
          '<div class="creator-field"><label>Parallel</label>' +
            '<input id="igv4-creators" class="form-control" type="number" min="1" max="8" value="1"></div>' +
          '<div class="creator-field"><label>Target (0 = ∞)</label>' +
            '<input id="igv4-target" class="form-control" type="number" min="0" value="0"></div>' +
          '<div class="creator-field creator-field--switch"><label>Headless</label>' +
            '<label class="switch" title="Run browsers headless (no visible window)"><input type="checkbox" id="igv4-headless"><span class="slider"></span></label></div>' +
          '<div class="creator-field creator-field--switch"><label>ProtonVPN rotate</label>' +
            '<label class="switch" title="Swap to another Italian ProtonVPN server when the numbers stop delivering or IG suspends an account. The tunnel is system-wide, so the swap is queued until the creators in flight finish."><input type="checkbox" id="igv4-proton"><span class="slider"></span></label></div>' +
          '<div class="creator-field"><label for="igv4-proxy">Signup proxy <span id="igv4-proxy-badge" class="creator-option-hint">≈3.7 MB / signup</span></label>' +
            '<div style="display:flex;gap:6px;align-items:center;">' +
              '<select id="igv4-proxy" class="form-control" style="flex:1;min-width:0;"><option value="off">Off (Direct)</option><option value="auto">Auto — smart (best score)</option></select>' +
              '<button id="igv4-proxy-test" type="button" class="btn btn-secondary btn-sm" title="Test / probe proxies now"><i class="fa-solid fa-rotate"></i></button>' +
              '<button id="igv4-proxy-add-btn" type="button" class="btn btn-secondary btn-sm" title="Quick-add proxy (host:port:user:pass)" aria-expanded="false" aria-controls="igv4-proxy-add-box"><i class="fa-solid fa-plus"></i></button>' +
              '<button id="igv4-proxy-pool-btn" type="button" class="btn btn-secondary btn-sm" title="Open full Proxy Pool manager"><i class="fa-solid fa-arrow-up-right-from-square"></i></button>' +
            '</div>' +
            '<div id="igv4-proxy-add-box" style="display:none;margin-top:6px;gap:6px;align-items:center;">' +
              '<input id="igv4-proxy-input" class="form-control" type="text" placeholder="host:port:user:pass" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false" style="flex:1;font-family:var(--font-mono);font-size:.78rem;">' +
              '<button id="igv4-proxy-save" type="button" class="btn btn-primary btn-sm">Add &amp; test</button>' +
            '</div>' +
          '</div>' +
          '<div class="creator-field"><label for="igv4-proxy-country">Proxy exit</label>' +
            '<select id="igv4-proxy-country" class="form-control" title="Country exit pinned on compatible residential proxies">' +
              '<option value="">Match bot (IT / FR)</option>' +
              '<option value="IT">Italy (IT)</option>' +
              '<option value="FR">France (FR)</option>' +
              '<option value="US">United States (US)</option>' +
              '<option value="GB">United Kingdom (GB)</option>' +
              '<option value="DE">Germany (DE)</option>' +
              '<option value="ES">Spain (ES)</option>' +
            '</select></div>' +
          '<div class="creator-field"><label>Device <span class="creator-option-hint">fingerprint</span></label>' +
            '<select id="igv4-device" class="form-control" title="what the browser must look like">' +
              '<option value="auto" selected>Auto — random per slot</option>' +
              '<option value="samsung_s24">Galaxy S24 Ultra · Android 14 · Chrome</option>' +
              '<option value="samsung_s23">Galaxy S23 · Android 13 · Chrome</option>' +
              '<option value="pixel_8">Pixel 8 · Android 14 · Chrome</option>' +
              '<option value="pixel_7">Pixel 7 · Android 13 · Chrome</option>' +
              '<option value="redmi_note12">Redmi Note 12 · Android 13 · Chrome</option>' +
              '<option value="oneplus_11">OnePlus 11 · Android 13 · Chrome</option>' +
              '<option value="moto_g84">Moto G84 · Android 13 · Chrome</option>' +
              '<option value="iphone_15">iPhone 15 Pro · iOS 17.5 · Safari</option>' +
              '<option value="iphone_14">iPhone 14 · iOS 17.5 · Safari</option>' +
              '<option value="iphone_13_mini">iPhone 13 mini · iOS 17.5 · Safari</option>' +
              '<option value="iphone_se">iPhone SE 3 · iOS 17.5 · Safari</option>' +
              '<option value="ipad_air">iPad Air · iPadOS 17.5 · Safari</option>' +
            '</select></div>' +
            '<div class="creator-field"><label>Number bot</label>' +
            '<select id="igv4-bot" class="form-control">' +
              '<option value="az" selected>AzNumberBot — Italy IG</option>' +
              '<option value="otpreciver">OTP Reciver — Italy</option>' +
              '<option value="otpreciver|FR">OTP Reciver — France</option>' +
            '</select></div>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1.25rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;gap:.5rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-users" style="color:#a3e635;"></i> Created by v4</h3>' +
          '<div class="creator-results-tools" style="display:flex;gap:.5rem;align-items:center;">' +
            '<div style="min-width:170px;"><input type="search" id="igv4-filter" class="form-control" placeholder="Filter..." style="font-size:.8rem;padding:.35rem .75rem;"></div>' +
            '<button id="igv4-copy-all" type="button" class="btn btn-secondary btn-sm" title="Copy every account as username|password|cookies"><i class="fa-solid fa-copy"></i> Copy all u|p|c</button>' +
            '<button id="igv4-delete-all" type="button" class="btn btn-danger btn-sm" title="Delete every v4 account + its cookie files"><i class="fa-solid fa-trash"></i> Delete all</button>' +
          '</div>' +
        '</div>' +
        '<div class="table-wrap"><table class="metainsta-table"><thead><tr>' +
          '<th>#</th><th>Uname</th><th>Number</th><th>Password</th><th>Cookies</th><th>Status</th><th style="text-align:right;min-width:290px;">Actions</th>' +
        '</tr></thead><tbody id="igv4-rows"></tbody></table></div>' +
        '<p class="creator-option-hint" style="margin:.6rem 0 0;">uname|pass|cookies → <span class="mono">data/igv4_creds.txt</span> · header → <span class="mono">cookies/igv4_&lt;uname&gt;.header</span></p>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-terminal"></i> Live Engine Log (SSE)</h3>' +
          '<div style="display:flex;gap:.5rem;align-items:center;">' +
            '<label style="display:flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--text-dim);"><input type="checkbox" id="igv4-autoscroll" checked> Auto-scroll</label>' +
            '<button id="igv4-copy" type="button" class="btn btn-secondary btn-sm">Copy Log</button>' +
            '<button id="igv4-clear" type="button" class="btn btn-secondary btn-sm">Clear Log</button>' +
          '</div>' +
        '</div>' +
        '<div id="igv4-log" class="log-container" style="height:260px;overflow-y:auto;background:#060910;border:1px solid var(--border-color);' +
          'border-radius:8px;padding:.75rem;font-family:var(--font-mono);font-size:.78rem;white-space:pre-wrap;"></div>' +
      '</div>' +
      '<dialog id="igv4-cfm" class="nova-cfm" closedby="any" aria-labelledby="igv4-cfm-title" aria-describedby="igv4-cfm-msg">' +
        '<form method="dialog" style="padding:20px 22px;margin:0;">' +
          '<h3 id="igv4-cfm-title" style="margin:0;font-size:1rem;color:var(--text-main);">Confirm</h3>' +
          '<p id="igv4-cfm-msg" style="margin:8px 0 0;font-size:.85rem;line-height:1.5;color:var(--text-dim);white-space:pre-line;"></p>' +
          '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:18px;padding-top:12px;border-top:1px solid var(--border-color);">' +
            '<button type="submit" value="cancel" class="btn btn-secondary btn-sm" autofocus>Cancel</button>' +
            '<button type="submit" value="ok" id="igv4-cfm-ok" class="btn btn-danger btn-sm">Delete</button>' +
          '</div>' +
        '</form>' +
      '</dialog>';

    if (!document.getElementById('nova-cfm-css')) {
      var st = document.createElement('style');
      st.id = 'nova-cfm-css';
      st.textContent =
        'dialog.nova-cfm{border:1px solid var(--border-color,#2c364b);border-radius:14px;padding:0;background:var(--panel-bg,#12171f);color:var(--text-main,#e8ebf3);box-shadow:0 24px 60px -12px rgba(0,0,0,.85);width:min(420px,calc(100vw - 32px));max-width:none;}' +
        'dialog.nova-cfm:modal{overscroll-behavior:contain;margin:auto;}' +
        'dialog.nova-cfm::backdrop{overflow:hidden;overscroll-behavior:contain;background:rgba(3,5,9,.75);backdrop-filter:blur(4px);}';
      document.head.appendChild(st);
    }
    var dlg = $('igv4-cfm');
    if (dlg && !('closedBy' in HTMLDialogElement.prototype)) {
      var isOut = function (e) { var r = dlg.getBoundingClientRect(); return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom; };
      var downOut = false;
      dlg.addEventListener('pointerdown', function (e) { downOut = isOut(e); });
      dlg.addEventListener('pointerup', function (e) { if (downOut && isOut(e)) dlg.close(); });
    }
    wire();
  }

  function confirmModal(title, msg, okText) {
    return new Promise(function (resolve) {
      var dlg = $('igv4-cfm');
      if (!dlg || typeof dlg.showModal !== 'function') { resolve(window.confirm(msg || title)); return; }
      $('igv4-cfm-title').textContent = title || 'Confirm';
      $('igv4-cfm-msg').textContent = msg || '';
      $('igv4-cfm-ok').textContent = okText || 'Delete';
      dlg.addEventListener('close', function () {
        var ok = dlg.returnValue === 'ok';
        dlg.returnValue = '';
        resolve(ok);
      }, { once: true });
      dlg.returnValue = '';
      dlg.showModal();
    });
  }

  function esc(v) { return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }

  function append(line) {
    buf.push(line);
    var el = $('igv4-log');
    if (!el) return;
    el.textContent = buf.text();
    var auto = $('igv4-autoscroll');
    if (!auto || auto.checked) el.scrollTop = el.scrollHeight;
  }

  function post(url, body) { return NovaPoolPanel.postJson(url, body, append, refresh); }

  var rows = [];       // banked accounts only — failed runs are never listed
  var filter = '';
  var lastRowsSig = '';
  var lastProxySig = '';
  var proxyBusy = false;
  var PREF_KEY = 'nova_igv4_prefs_v1';

  function loadPrefs() {
    try { return JSON.parse(localStorage.getItem(PREF_KEY) || '{}') || {}; } catch (e) { return {}; }
  }
  function savePrefs() {
    try {
      localStorage.setItem(PREF_KEY, JSON.stringify({
        proxy: ($('igv4-proxy') || {}).value,
        proxyCountry: ($('igv4-proxy-country') || {}).value,
        device: ($('igv4-device') || {}).value,
        bot: ($('igv4-bot') || {}).value,
        creators: ($('igv4-creators') || {}).value,
        target: ($('igv4-target') || {}).value,
        headless: !!($('igv4-headless') || {}).checked,
        proton: !!($('igv4-proton') || {}).checked,
      }));
    } catch (e) {}
  }
  function applySavedPrefs() {
    var p = loadPrefs();
    if (p.device && $('igv4-device')) $('igv4-device').value = p.device;
    if (p.bot && $('igv4-bot')) $('igv4-bot').value = p.bot;
    if (p.proxyCountry != null && $('igv4-proxy-country')) $('igv4-proxy-country').value = p.proxyCountry;
    if (p.creators && $('igv4-creators')) $('igv4-creators').value = p.creators;
    if (p.target != null && $('igv4-target')) $('igv4-target').value = p.target;
    if (p.headless != null && $('igv4-headless')) $('igv4-headless').checked = !!p.headless;
    if (p.proton != null && $('igv4-proton')) $('igv4-proton').checked = !!p.proton;
  }

  function igv4Visible() {
    return !!(root && root.offsetParent !== null);
  }

  function drawRows(force) {
    var tb = $('igv4-rows');
    if (!tb) return;
    var list = rows.filter(function (r) {
      if (!filter) return true;
      return ((r.instagram_username || '') + ' ' + (r.phone || '') + ' ' + (r.password || '')).toLowerCase().indexOf(filter) >= 0;
    });
    var sig = filter + '|' + list.map(function (r) { return String(r.id) + ':' + String(r.instagram_username || '') + ':' + String(r.status || '') + ':' + String((r.cookies || '').length); }).join(',');
    if (!force && sig === lastRowsSig) return;
    lastRowsSig = sig;
    if (!list.length) {
      tb.innerHTML = '<tr><td colspan="7" class="muted" style="padding:1rem;">No v4 accounts yet — press Start.</td></tr>';
      return;
    }
    var html = list.map(function (r, i) {
      var h = String(r.instagram_username || '');
      var clen = String(r.cookies || '').length;
      return '<tr>' +
        '<td>' + (i + 1) + '</td>' +
        '<td class="mono">' + esc(h || '—') + '</td>' +
        '<td class="mono">' + esc(r.phone || '—') + '</td>' +
        '<td class="mono">' + esc(r.password || '—') + '</td>' +
        '<td class="mono">' + clen + ' B' + (String(r.cookies || '').indexOf('sessionid=') >= 0 ? ' <span style="color:#4ade80;">&#10003;</span>' : '') + '</td>' +
        '<td><span class="badge-pill" style="background:rgba(163,230,53,.15);color:#a3e635;">' + esc(String(r.status || 'Created').toUpperCase()) + '</span></td>' +
        '<td style="text-align:right;white-space:nowrap;">' +
          '<button class="btn btn-secondary btn-sm" data-copy="' + esc(h) + '" title="Copy the cookie header (cookies/igv4_' + esc(h) + '.header)"><i class="fa-solid fa-cookie-bite"></i> Cookies</button> ' +
          '<button class="btn btn-secondary btn-sm" data-pipe="' + esc(h) + '" title="Copy username|password|cookies"><i class="fa-solid fa-copy"></i> u|p|c</button> ' +
          '<button class="btn btn-danger btn-sm" data-del="' + esc(String(r.id || '')) + '" data-handle="' + esc(h) + '" title="Delete this account + its cookie files"><i class="fa-solid fa-trash"></i></button>' +
        '</td>' +
      '</tr>';
    }).join('');
    tb.innerHTML = html;
  }

  function refresh() {
    fetch('/api/igv4/status', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (!s) return;
        state.running = !!s.running;
        var k1 = $('igv4-kpi-ok'); if (k1) k1.textContent = String(s.accounts != null ? s.accounts : (s.ok || 0));
        var k2 = $('igv4-kpi-total'); if (k2) k2.textContent = String(s.total || 0);
        var st = $('igv4-kpi-status');
        if (st) { st.textContent = s.running ? 'LIVE' : 'IDLE'; st.style.color = s.running ? '#a3e635' : '#f59e0b'; }
        var sb = $('igv4-start'), sp = $('igv4-stop');
        if (sb) sb.style.display = s.running ? 'none' : 'inline-flex';
        if (sp) sp.style.display = s.running ? 'inline-flex' : 'none';
      })
      .catch(function () {});
    fetch('/api/igv4/cookies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        var k = $('igv4-kpi-files');
        if (k) k.textContent = String(((j && j.files) || []).length);
      })
      .catch(function () {});
    fetch('/api/igv4/accounts', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (a) {
        rows = (a && a.accounts) || [];
        var badge = $('igv4-badge');
        if (badge) badge.textContent = String(rows.length);
        var k = $('igv4-kpi-ok'); if (k) k.textContent = String(rows.length);
        drawRows(false);
      })
      .catch(function () {});
    loadProxies(false);
  }

  function proxyTag(p) {
    if (p.cooldown_left) return 'COOLING ' + Math.ceil(p.cooldown_left / 60) + 'm';
    if (p.status === 'ok') return 'READY';
    if (p.status === 'unknown') return 'UNCHECKED';
    if (p.status === 'balance') return 'NO QUOTA';
    if (p.status === 'auth') return 'AUTH FAIL';
    if (p.status === 'down') return 'DOWN';
    return String(p.status || 'UNKNOWN').toUpperCase();
  }

  function proxyGeo(p) {
    var m = String(p.user || '').match(/-(?:country|region)-([A-Za-z]{2})/i);
    return m ? m[1].toUpperCase() : '';
  }

  function loadProxies(force) {
    var sel = $('igv4-proxy');
    if (!sel) return;
    // Never replace <select> options while the user has focus / is choosing one
    if (!force && (proxyBusy || document.activeElement === sel)) return;
    fetch('/api/igv2/proxies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var list = (d && d.proxies) || [];
        var readyCount = list.filter(function (p) { return p.status === 'ok' && !p.cooldown_left; }).length;
        var b = $('igv4-proxy-badge');
        if (b) {
          b.textContent = list.length ? (readyCount + '/' + list.length + ' ready · ≈3.7 MB') : 'no proxies in pool';
          b.style.color = readyCount ? '#a3e635' : '#fbbf24';
        }
        var sig = list.map(function (p) {
          return [p.id, p.status, p.cooldown_left || 0, ((p.stats || {}).bytes || 0)].join(':');
        }).join('|');
        if (!force && sig === lastProxySig) return;
        if (!force && (proxyBusy || document.activeElement === sel)) return;
        lastProxySig = sig;
        var savedPref = loadPrefs().proxy;
        var keep = sel.dataset.userPicked ? sel.value : (savedPref || sel.value);
        sel.innerHTML = '<option value="off">Off (Direct)</option><option value="auto">Auto — smart (best ready' + (readyCount ? ', ' + readyCount + ' online' : '') + ')</option>';
        list.forEach(function (p) {
          var mb = (((p.stats || {}).bytes) || 0) / 1048576;
          var geo = proxyGeo(p);
          var o = document.createElement('option');
          o.value = p.id;
          o.textContent = '[' + proxyTag(p) + '] ' + p.host + ':' + p.port + (geo ? ' · ' + geo : '') + ' · ' + mb.toFixed(1) + ' MB';
          sel.appendChild(o);
        });
        var has = keep && [].some.call(sel.options, function (o) { return o.value === keep; });
        sel.value = has ? keep : (readyCount ? 'auto' : 'off');
      })
      .catch(function () {});
  }

  function copyPipe(handle, btn) {
    var row = rows.filter(function (r) { return String(r.instagram_username || '') === String(handle); })[0];
    if (!row) { toast('row not found', 'error', 8000); return; }
    var line = String(row.instagram_username || '') + '|' + String(row.password || '') + '|' + String(row.cookies || '');
    try { navigator.clipboard.writeText(line); toast('Copied username|password|cookies (' + line.length + ' chars)', 'success', 9000); } catch (e) {}
    if (btn) { btn.innerHTML = '<i class="fa-solid fa-check"></i> copied'; setTimeout(function () { btn.innerHTML = '<i class="fa-solid fa-copy"></i> u|p|c'; }, 1500); }
  }

  function copyAllPipe() {
    var lines = rows.map(function (r) {
      return String(r.instagram_username || '') + '|' + String(r.password || '') + '|' + String(r.cookies || '');
    }).filter(function (l) { return l.split('|')[0]; });
    if (!lines.length) { toast('nothing to copy', 'error', 8000); return; }
    try { navigator.clipboard.writeText(lines.join('\n')); toast('Copied ' + lines.length + ' lines (uname|pass|cookies)', 'success', 9000); } catch (e) {}
  }

  function delRows(ids, handles) {
    post('/api/igv4/delete', { ids: ids });
    rows = rows.filter(function (r) { return ids.indexOf(String(r.id)) < 0; });
    drawRows();
    append('[delete] ' + ids.length + ' account(s)' + (handles && handles.length ? ' + cookie files: ' + handles.join(', ') : ''));
  }

  function deleteOne(id, handle) {
    if (!id) return;
    confirmModal('Delete ' + (handle || id) + '?',
      'Removes the account row, its cookie files and its creds line.',
      'Delete account').then(function (ok) { if (ok) delRows([id], [handle]); });
  }

  function deleteAll() {
    var ids = rows.map(function (r) { return String(r.id || ''); }).filter(Boolean);
    var handles = rows.map(function (r) { return String(r.instagram_username || ''); }).filter(Boolean);
    if (!ids.length) { toast('no v4 accounts to delete', 'warn', 8000); return; }
    confirmModal('Delete ALL ' + ids.length + ' v4 account(s)?',
      'This removes every row, every cookies/igv4_*.header|json file and every creds line.',
      'Delete all (' + ids.length + ')').then(function (ok) {
        if (!ok) return;
        post('/api/igv4/delete', { all: true });
        rows = [];
        drawRows();
        append('[delete] ALL v4 accounts removed (' + handles.length + ' cookie file sets)');
      });
  }

  function copyHeader(handle) {
    if (!handle) return;
    var name = 'igv4_' + handle + '.header';
    fetch('/api/igv4/cookie?name=' + encodeURIComponent(name), { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.text() : ''; })
      .then(function (t) {
        if (!t) { toast('Cookie file not found for ' + handle, 'error', 9000); return; }
        try { navigator.clipboard.writeText(t); toast('Cookie header copied (' + t.length + ' chars)', 'success', 9000); } catch (e) {}
        append('[cookie] ' + name + ' → ' + t.length + ' chars');
      })
      .catch(function () {});
  }

  function wire() {
    if ($('igv4-start')) $('igv4-start').addEventListener('click', function () {
      var creators = parseInt(($('igv4-creators') || {}).value || 1, 10) || 1;
      var body = {
        creators: creators,
        parallel: (parseInt((($('igv4-creators') || {}).value) || '1', 10) || 1) > 1,
        headless: !!($('igv4-headless') || {}).checked,
        numbers: '',
        tg: (($('igv4-tg') || {}).value || 'auto').trim(),
        bot: ((($('igv4-bot') || {}).value || 'az').split('|')[0]),
        country: ((($('igv4-bot') || {}).value || 'az').split('|')[1] || ''),
        device: (($('igv4-device') || {}).value || 'auto'),
        forever: true,
        target: parseInt((($('igv4-target') || {}).value) || '0', 10) || 0,
        signupProxy: (($('igv4-proxy') || {}).value || 'off'),
        proxyCountry: (($('igv4-proxy-country') || {}).value || ''),
        protonRotate: !!($('igv4-proton') || {}).checked,


        vpnPair: 'IT,FR',
        rotateAfter: 3,
        password: ''
      };
      append('> start v4 creators=' + creators + ' parallel=' + body.parallel +
             ' proxy=' + body.signupProxy + (body.proxyCountry ? '(' + body.proxyCountry + ')' : '') +
             ' bot=' + body.bot + (body.country ? ' ' + body.country : '') + (body.protonRotate ? ' vpn=IT,FR' : ''));
      post('/api/igv4/start', body);
    });
    if ($('igv4-proxy')) {
      var pxSel = $('igv4-proxy');
      pxSel.addEventListener('mousedown', function () { proxyBusy = true; });
      pxSel.addEventListener('focus', function () { proxyBusy = true; });
      pxSel.addEventListener('blur', function () { proxyBusy = false; });
      pxSel.addEventListener('change', function () {
        pxSel.dataset.userPicked = '1';
        proxyBusy = false;
        savePrefs();
      });
    }
    ['igv4-proxy-country', 'igv4-device', 'igv4-bot', 'igv4-creators', 'igv4-target', 'igv4-headless', 'igv4-proton'].forEach(function (id) {
      var el = $(id);
      if (el) el.addEventListener('change', savePrefs);
    });
    if ($('igv4-proxy-pool-btn')) $('igv4-proxy-pool-btn').addEventListener('click', function () {
      location.hash = '#/proxy';
    });
    if ($('igv4-proxy-test')) $('igv4-proxy-test').addEventListener('click', function () {
      var btn = this, sel = $('igv4-proxy');
      var val = sel ? sel.value : 'auto';
      var id = (val && val !== 'off' && val !== 'auto') ? val : 'all';
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i>';
      fetch('/api/igv2/proxies/probe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: id }) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          var res = (j && j.results) || [];
          var ok = res.filter(function (x) { return x.status === 'ok'; }).length;
          toast(res.length ? ('Probed ' + res.length + ': ' + ok + ' ready') : 'Proxy probe complete', ok ? 'ok' : 'warning');
          loadProxies(true);
        })
        .catch(function (e) { toast('Probe failed: ' + e, 'error'); })
        .finally(function () { btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-rotate"></i>'; });
    });
    if ($('igv4-proxy-add-btn')) $('igv4-proxy-add-btn').addEventListener('click', function () {
      var box = $('igv4-proxy-add-box');
      if (!box) return;
      var open = box.style.display === 'none' || !box.style.display;
      box.style.display = open ? 'flex' : 'none';
      this.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open && $('igv4-proxy-input')) $('igv4-proxy-input').focus();
    });
    if ($('igv4-proxy-save')) $('igv4-proxy-save').addEventListener('click', function () {
      var btn = this, inp = $('igv4-proxy-input');
      var txt = (inp && inp.value || '').trim();
      if (!txt) { toast('Paste host:port:user:pass', 'warning'); if (inp) inp.focus(); return; }
      btn.disabled = true; btn.textContent = 'Testing…';
      fetch('/api/igv2/proxies', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: txt }) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          toast('Added ' + (j.added || 0) + ' · dup ' + (j.duplicate || 0) + ' · invalid ' + (j.invalid || 0), (j.added || j.duplicate) ? 'success' : 'warning');
          if (j.added || j.duplicate) {
            if (inp) inp.value = '';
            var box = $('igv4-proxy-add-box'), b = $('igv4-proxy-add-btn');
            if (box) box.style.display = 'none';
            if (b) b.setAttribute('aria-expanded', 'false');
          }
          loadProxies(true);
        })
        .catch(function (e) { toast('Add proxy failed: ' + e, 'error'); })
        .finally(function () { btn.disabled = false; btn.textContent = 'Add & test'; });
    });
    if ($('igv4-stop')) $('igv4-stop').addEventListener('click', function () { post('/api/igv4/stop', {}); });
    if ($('igv4-filter')) $('igv4-filter').addEventListener('input', function () {
      filter = String(this.value || '').toLowerCase(); drawRows(true);
    });
    if ($('igv4-clear')) $('igv4-clear').addEventListener('click', function () {
      buf.clear(); var el = $('igv4-log'); if (el) el.textContent = '';
    });
    if ($('igv4-copy')) $('igv4-copy').addEventListener('click', function () {
      try { navigator.clipboard.writeText(buf.text()); toast('Log copied', 'success'); } catch (e) {}
    });
    if ($('igv4-rows')) $('igv4-rows').addEventListener('click', function (ev) {
      var t = ev.target;
      var b = t.closest ? t.closest('button') : null;
      if (!b) return;
      if (b.hasAttribute('data-copy')) { copyHeader(b.getAttribute('data-copy')); return; }
      if (b.hasAttribute('data-pipe')) { copyPipe(b.getAttribute('data-pipe'), b); return; }
      if (b.hasAttribute('data-del')) { deleteOne(b.getAttribute('data-del'), b.getAttribute('data-handle')); return; }
    });
    if ($('igv4-copy-all')) $('igv4-copy-all').addEventListener('click', copyAllPipe);
    if ($('igv4-delete-all')) $('igv4-delete-all').addEventListener('click', deleteAll);
  }

  function handleEvent(ev) {
    if (!ev) return;
    if (ev.type === 'log' && ev.message != null) append(ev.message);
    else if (ev.type === 'status') { state.running = !!ev.running; refresh(); }
  }

  function boot() {
    root = $('igv4-root');
    if (!root) return;
    shell();
    applySavedPrefs();
    refresh();
    loadProxies(true);
    if (timer) clearInterval(timer);
    timer = setInterval(function () { if (igv4Visible()) refresh(); }, 4000);
    window.addEventListener('hashchange', function () { setTimeout(function () { if (igv4Visible()) { refresh(); loadProxies(true); } }, 50); });
    NovaPoolPanel.subscribe(handleEvent, 'igv4');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
