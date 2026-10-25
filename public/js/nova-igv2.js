/* nova-igv2.js — "IG Creator - v2" panel (EMULATOR route).
 *
 * Takes Meta accounts from the Meta list, onboards Instagram NATIVELY on a
 * Redroid emulator (no browser phone wall), mints the web cookie header, and
 * banks everything for later use by the TG tasks (pool drain needs cookies).
 *
 * Pipeline per account:
 *   1. META LIST  — pop the oldest MetaCreated account (crash-safe claim)
 *   2. EMULATOR   — hygiene (pm clear + android_id rotate) → Meta login in the
 *                   native IG app → join card → name → username → consent →
 *                   permission denies → skips → home (this is the ONLY path
 *                   that survives the 96% browser phone-wall rate)
 *   3. COOKIES    — host-browser login with the SAME creds -> sessionid header
 *                   (gated: sessionid present + >=100 chars, never faked)
 *   4. BANKED     — platform Meta+Instagram, status Created, cookies stored ->
 *                   TG cookie tasks can drain it later
 *
 * Engine call: POST /api/igv2/start { target, serials, headless, delay }
 * SSE route tag: igv2 (own slot — never disturbs Meta/IG/TG engines).
 */
(function () {
  'use strict';

  var root = null, timer = null, tick = null;
  var state = {
    running: false,
    banked: 0,
    startedAt: 0,
    isMine: false
  };
  var MAX_LOG = 500;
  var ROUTE = 'igv2';

  function $(id) { return document.getElementById(id); }

  var toast = NovaPoolPanel.toast;
  var statCard = NovaPoolPanel.statCard;
  var buf = NovaPoolPanel.logBuffer(MAX_LOG);

  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="margin-bottom:1rem;">' +
        '<div class="page-title-row" style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;flex-wrap:wrap;">' +
          '<div>' +
            '<h2 style="margin:0;display:flex;align-items:center;gap:.5rem;">' +
              '<i class="fa-brands fa-instagram" style="color:#4ade80;"></i> IG Creator - v2' +
              '<span class="nav-pill nav-pill--tool" style="background:rgba(74,222,128,.15);color:#4ade80;">EMULATOR</span>' +
            '</h2>' +
            '<p style="margin:.35rem 0 0;">Meta list &rarr; <strong>native-app onboarding on Redroid</strong> ' +
              '(no browser phone wall) &rarr; cookie mint &rarr; banked for the <strong>TG tasks</strong> ' +
              '(pool drain needs cookies). Each Meta account is claimed once.</p>' +
          '</div>' +
          '<div class="creator-actions" style="display:flex;gap:.5rem;align-items:center;">' +
            '<button id="igv2-start" type="button" class="btn btn-primary"><i class="fa-solid fa-play"></i> Start v2</button>' +
            '<button id="igv2-stop" type="button" class="btn btn-danger" style="display:none;"><i class="fa-solid fa-stop"></i> Stop</button>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;">' +
        statCard('META LIST', 'igv2-kpi-meta', 'MetaCreated accounts ready to onboard', '#a5b4fc') +
        statCard('BANKED (cookies)', 'igv2-kpi-banked', 'IG profiles ready for TG tasks', '#4ade80') +
        statCard('IG POOL', 'igv2-kpi-pool', 'pooled accounts with cookies', '#38bdf8') +
        statCard('ENGINE', 'igv2-kpi-status', 'idle', '#f59e0b') +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .6rem;"><i class="fa-solid fa-diagram-project" style="color:#4ade80;"></i> Pipeline</h3>' +
        '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:10px;">' +
          '<div style="background:var(--bg-card);border:1px solid var(--border-color);border-radius:10px;padding:12px;">' +
            '<div style="font-size:.7rem;color:var(--text-muted);font-weight:700;">1 · META LIST</div>' +
            '<div style="font-size:.82rem;color:var(--text-main);margin-top:.25rem;">Claim oldest <strong>MetaCreated</strong> account (crash-safe).</div></div>' +
          '<div style="background:var(--bg-card);border:1px solid var(--border-color);border-radius:10px;padding:12px;">' +
            '<div style="font-size:.7rem;color:var(--text-muted);font-weight:700;">2 · EMULATOR</div>' +
            '<div style="font-size:.82rem;color:var(--text-main);margin-top:.25rem;">Hygiene (pm clear) &rarr; Meta login in-app &rarr; join card &rarr; profile &rarr; <strong>home</strong>.</div></div>' +
          '<div style="background:var(--bg-card);border:1px solid var(--border-color);border-radius:10px;padding:12px;">' +
            '<div style="font-size:.7rem;color:var(--text-muted);font-weight:700;">3 · COOKIES</div>' +
            '<div style="font-size:.82rem;color:var(--text-main);margin-top:.25rem;">Same-creds browser login &rarr; <strong>sessionid</strong> header (&ge;100 chars).</div></div>' +
          '<div style="background:var(--bg-card);border:1px solid var(--border-color);border-radius:10px;padding:12px;">' +
            '<div style="font-size:.7rem;color:var(--text-muted);font-weight:700;">4 · BANKED</div>' +
            '<div style="font-size:.82rem;color:var(--text-main);margin-top:.25rem;">Stored as <strong>Meta+Instagram / Created</strong> &rarr; TG pool later.</div></div>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.9rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-sliders" style="color:#4ade80;"></i> v2 Settings</h3>' +
        '</div>' +
        '<div class="creator-grid">' +
          '<div class="creator-field"><label>Emulator serial(s, comma-separated)<span class="creator-option-hint">adb serials, e.g. localhost:5555</span></label>' +
            '<input id="igv2-serials" class="form-control" type="text" value="" placeholder="auto — first online emulator" title="One worker thread per serial (capped at 10). Each needs a booted Redroid with adb online.">' +
            '<span class="creator-option-hint" id="igv2-serial-hint">checking emulators…</span></div>' +
          '<div class="creator-field"><label>Creators (parallel)<span class="creator-option-hint">capped by number of serials</span></label>' +
            '<input id="igv2-conc" class="form-control" type="number" min="1" max="10" value="1"></div>' +
          '<div class="creator-field"><label>Target (0 = &infin;)</label>' +
            '<input id="igv2-target" class="form-control" type="number" min="0" value="0"></div>' +
          '<div class="creator-field"><label>Delay between slots (s)</label>' +
            '<input id="igv2-delay" class="form-control" type="number" min="0" value="4"></div>' +
          '<div class="creator-field"><label>Login mode <span class="creator-option-hint">switch anytime</span></label>' +
            '<select id="igv2-mode" class="form-control" title="ar = Arabic app signup (email only) then cookie from the app session; ru = Russian app signup, logout, web login in the emulator browser (Via) for the cookie; app/both/web = legacy Meta-list flows">' +
              '<option value="ar">Arabic signup → cookie (recommended)</option>' +
              '<option value="ru">Russian signup → Via login → cookie (new)</option>' +
              '<option value="both">Legacy: app → browser cookies (both)</option>' +
              '<option value="web">Legacy: browser only (join + cookies)</option>' +
              '<option value="app">Legacy: app → browser cookies (same as both)</option>' +
            '</select></div>' +
          '<div class="creator-field creator-field--switch"><label>Headless mint</label>' +
            '<label class="switch" title="Cookie-mint browser runs headless (recommended)."><input type="checkbox" id="igv2-headless" checked><span class="slider"></span></label></div>' +
        '</div>' +
        '<div class="creator-service-note" style="margin-top:.6rem;">' +
          '<i class="fa-solid fa-circle-info" style="color:#4ade80;"></i> ' +
          'Needs: <strong>adb</strong> on PATH + at least one booted Redroid (serial above, adb online, Instagram installed). ' +
          'Challenged accounts are set aside (not purged) with bounded retries.</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;gap:.5rem;flex-wrap:wrap;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-network-wired" style="color:#60a5fa;"></i> Proxies <span class="muted" style="font-weight:400;">(smart distribution — best / idlest / not rate-limited first)</span></h3>' +
          '<div style="display:flex;gap:.5rem;align-items:center;">' +
            '<span class="muted" id="igv2-px-sum" style="font-size:.8rem;"></span>' +
            '<button id="igv2-px-probe" type="button" class="btn btn-secondary btn-sm"><i class="fa-solid fa-rotate"></i> Test all</button>' +
          '</div>' +
        '</div>' +
        '<textarea id="igv2-px-text" class="form-control" rows="3" spellcheck="false" ' +
          'placeholder="Paste proxies, one per line:  host:port:user:pass   (e.g. proxy.h143.xyz:8080:USER-country-US:PASS)" ' +
          'style="font-family:var(--font-mono);font-size:.78rem;"></textarea>' +
        '<div style="display:flex;gap:.5rem;align-items:center;margin:.5rem 0;">' +
          '<button id="igv2-px-add" type="button" class="btn btn-primary btn-sm"><i class="fa-solid fa-plus"></i> Add proxies</button>' +
          '<span class="muted" id="igv2-px-msg" style="font-size:.8rem;"></span>' +
        '</div>' +
        '<div id="igv2-px-list" style="overflow:auto;font-size:.8rem;"><span class="muted">Loading…</span></div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-database" style="color:#a5b4fc;"></i> Meta pool queue <span class="muted" style="font-weight:400;">(oldest first — v2 claims from the top)</span></h3>' +
          '<span class="muted" id="igv2-queue-count"></span>' +
        '</div>' +
        '<div id="igv2-queue" style="max-height:220px;overflow:auto;font-size:.82rem;">' +
          '<span class="muted">Loading…</span></div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-terminal"></i> Live Engine Log (SSE)</h3>' +
          '<div style="display:flex;gap:.5rem;align-items:center;">' +
            '<label style="display:flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--text-dim);"><input type="checkbox" id="igv2-autoscroll" checked> Auto-scroll</label>' +
            '<button id="igv2-copy" type="button" class="btn btn-secondary btn-sm">Copy Log</button>' +
            '<button id="igv2-clear" type="button" class="btn btn-secondary btn-sm">Clear Log</button>' +
          '</div>' +
        '</div>' +
        '<div id="igv2-log" class="log-container" style="height:260px;overflow-y:auto;background:#060910;border:1px solid var(--border-color);' +
          'border-radius:8px;padding:.75rem;font-family:var(--font-mono);font-size:.78rem;white-space:pre-wrap;"></div>' +
      '</div>' +

      (window.NovaDiag ? NovaDiag.renderHtml('igv2', 'igv2') : '');

    wire();
  }

  function append(line) {
    buf.push(line);
    var el = $('igv2-log');
    if (!el) return;
    el.textContent = buf.text();
    var auto = $('igv2-autoscroll');
    if (!auto || auto.checked) el.scrollTop = el.scrollHeight;
  }

  function post(url, body) { return NovaPoolPanel.postJson(url, body, append, refresh); }

  function start() {
    var btn = $('igv2-start');
    if (btn) btn.disabled = true;
    fetch('/api/igv2/status', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (btn) btn.disabled = false;
        if (!s) throw new Error('status unavailable');
        if (!s.meta_list_available) { toast('Meta list is empty — create Meta accounts first.', 'error', 12000); return; }
        var serials = (($('igv2-serials') || {}).value || '').trim();
        if (!serials) { toast('No emulator online — start one in the Emulator page first.', 'error', 12000); return; }
        var target = parseInt(($('igv2-target') || {}).value || 0, 10) || 0;
        var delay = parseInt(($('igv2-delay') || {}).value || 0, 10) || 0;
        var headless = $('igv2-headless') ? $('igv2-headless').checked : true;
        append('> start (meta=' + s.meta_list_available + ', target=' + (target || '∞') +
               ', creators=' + (($('igv2-conc') || {}).value || 1) + ', serials=' + serials + ', mint=' + (headless ? 'headless' : 'visible') + ')');
        var mode = ($('igv2-mode') || {}).value || 'ar';
        append('> login mode: ' + mode);
        post('/api/igv2/start', { concurrency: parseInt(($('igv2-conc') || {}).value || 1, 10) || 1, target: target, serials: serials, headless: headless, delay: delay, mode: mode });
      })
      .catch(function (e) { if (btn) btn.disabled = false; toast('Could not verify the Meta list: ' + e, 'error', 12000); });
  }

  function stop() {
    if (!state.isMine) { toast('Another task is running — stop it from its own page.', 'warn', 10000); return; }
    post('/api/igv2/stop', {});
  }

  function setRunning(running, cfg) {
    state.running = !!running;
    if (running && !state.startedAt) state.startedAt = Date.now();
    if (!running) state.startedAt = 0;
    cfg = cfg || {};
    // Own slot: live exactly when THIS engine runs (never another panel's).
    var isMine = !!running;
    var isOther = false;
    state.isMine = isMine;
    var startBtn = $('igv2-start'), stopBtn = $('igv2-stop');
    if (startBtn) startBtn.style.display = running ? 'none' : 'inline-flex';
    if (stopBtn) stopBtn.style.display = isMine ? 'inline-flex' : 'none';
    if (s.mode && $('igv2-mode') && !state.running) {
      try { $('igv2-mode').value = s.mode; } catch (e) {}
    }
    var kpi = $('igv2-kpi-status');
    if (kpi) {
      kpi.textContent = isMine ? 'LIVE' : (running ? 'BUSY' : 'IDLE');
      kpi.style.color = isMine ? '#4ade80' : '#f59e0b';
    }
    if (kpi && kpi.nextElementSibling) kpi.nextElementSibling.textContent = isMine ? 'onboarding on emulator' : 'idle';
    var badge = $('igv2-badge');
    if (badge) badge.textContent = String(state.banked || 0);
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function tickTimer() {
    // Reserved for an execution-time tile (kept for panel parity).
    void pad;
    return;
  }

  var _emuWant = null;
  function syncSerials() {
    // The panel used to default to localhost:5555 forever; after instances are
    // recreated on new ports that serial is dead and every run fails at once.
    fetch('/api/emu/instances', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (list) {
        var live = (list || []).filter(function (i) { return i.running && i.adb && i.serial; })
          .map(function (i) { return i.serial; });
        _emuWant = live;
        var inp = $('igv2-serials');
        if (!inp) return;
        var cur = (inp.value || '').split(',').map(function (x) { return x.trim(); }).filter(Boolean);
        var valid = cur.filter(function (s) { return live.indexOf(s) >= 0; });
        if (!valid.length && live.length) {
          inp.value = live[0];
          try { localStorage.setItem('nova_igv2_serials', live[0]); } catch (e) {}
        } else if (valid.length && valid.length !== cur.length) {
          inp.value = valid.join(',');
        }
        var hint = $('igv2-serial-hint');
        if (hint) hint.textContent = live.length ? ('online: ' + live.join(', ')) : 'no emulator online — start one in Emulator';
      })
      .catch(function () {});
  }

  function refresh() {
    fetch('/api/igv2/status', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (!s) return;
        setRunning(s.running, s.engine || null);
        var m = $('igv2-kpi-meta'); if (m) m.textContent = String(s.meta_list_available || 0);
        var p = $('igv2-kpi-pool'); if (p) p.textContent = String(s.ig_pool_available || 0);
      })
      .catch(function () {});
    fetch('/api/meta-insta/accounts', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (a) {
        var q = $('igv2-queue'); if (!q) return;
        var all = ((a && a.accounts) || []).filter(function (x) {
          return String((x && x.target) || '') !== 'telegram' && String(x.status || '') === 'MetaCreated';
        });
        var c = $('igv2-queue-count');
        if (c) c.textContent = all.length + ' waiting';
        if (!all.length) { q.innerHTML = '<span class="muted">Meta list is empty — create Meta accounts first.</span>'; return; }
        q.innerHTML = all.slice(0, 15).map(function (x, i) {
          var em = String(x.email || '—');
          var dt = '';
          try { dt = x.created_at ? new Date(x.created_at * 1000).toLocaleDateString() : ''; } catch (e) {}
          return '<div style="display:flex;gap:.75rem;padding:6px 0;border-bottom:1px solid var(--border-color);">' +
            '<span class="muted" style="min-width:2em;">' + (i + 1) + '</span>' +
            '<span class="mono" style="flex:1;word-break:break-all;">' + em.replace(/&/g, '&amp;').replace(/</g, '&lt;') + '</span>' +
            '<span>@' + String(x.username || x.instagram_username || '—').replace(/&/g, '&amp;').replace(/</g, '&lt;') + '</span>' +
            '<span class="muted">' + dt + '</span></div>';
        }).join('') + (all.length > 15 ? '<div class="muted" style="padding-top:6px;">…+' + (all.length - 15) + ' more</div>' : '');
      })
      .catch(function () {});
  }

  function handleEvent(d) {
    if (!d) return;
    if (d.route && d.route !== ROUTE) return;
    if (d.engine && d.engine !== ROUTE) return;
    if (d.pipeline && d.pipeline !== 'meta') return;
    var msg = d.message ||
      (d.type === 'slot_event' && d.detail ? ('[Slot ' + (d.slot_id || '?') + '] ' + d.detail) : null);
    if (msg) append(String(msg));
    if (d.type === 'account_created') {
      state.banked++;
      var b = $('igv2-kpi-banked'); if (b) b.textContent = String(state.banked);
      var badge = $('igv2-badge'); if (badge) badge.textContent = String(state.banked);
    }
    if (d.type === 'loop_stopped') { append('[engine] loop stopped' + (d.exit_code != null ? ' (code ' + d.exit_code + ')' : '')); refresh(); }
  }


  // ---- proxy manager -------------------------------------------------------------------
  function fmtBytes(n) {
    n = n || 0;
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
    if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
    return Math.round(n / 1024) + ' KB';
  }
  function fmtAgo(ts) {
    if (!ts) return 'never';
    var d = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    return d < 90 ? d + 's ago' : d < 5400 ? Math.round(d / 60) + 'm ago' : Math.round(d / 3600) + 'h ago';
  }
  function esc(t) { return String(t == null ? '' : t).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  var STATUS_COL = { ok: '#4ade80', unknown: '#fbbf24', balance: '#f87171', auth: '#f87171', down: '#f87171' };

  function loadProxies() {
    fetch('/api/igv2/proxies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.proxies) renderProxies(d); })
      .catch(function () {});
  }

  function renderProxies(d) {
    var list = $('igv2-px-list'), sum = $('igv2-px-sum');
    if (!list) return;
    var t = d.summary || {};
    if (sum) sum.textContent = (t.usable || 0) + '/' + (t.proxies || 0) + ' usable \u00b7 ' + (t.cooling || 0) + ' cooling \u00b7 ' +
      (t.banked || 0) + ' banked / ' + (t.tries || 0) + ' tries \u00b7 ' + fmtBytes(t.bytes);
    if (!d.proxies.length) { list.innerHTML = '<span class="muted">No proxies yet — paste some above. Without proxies the creator runs direct.</span>'; return; }
    var rows = d.proxies.map(function (p) {
      var st = p.stats || {};
      var rate = st.tries ? Math.round(100 * st.banked / st.tries) + '%' : '\u2014';
      var cool = p.cooldown_left ? '<span style="color:#fbbf24;" title="rate-limited, resting">cooling ' + Math.ceil(p.cooldown_left / 60) + 'm</span>' : '';
      return '<tr>' +
        '<td><span style="color:' + (STATUS_COL[p.status] || '#94a3b8') + ';">\u25cf</span> ' + esc(p.status) + ' ' + cool + '</td>' +
        '<td class="mono">' + esc(p.host) + ':' + esc(p.port) + '</td>' +
        '<td class="mono muted" title="password hidden">' + esc(p.user) + (p.sticky ? ' <span class="muted">(sticky)</span>' : '') + '</td>' +
        '<td>' + (st.tries || 0) + '</td>' +
        '<td style="color:#4ade80;">' + (st.banked || 0) + ' <span class="muted">(' + rate + ')</span></td>' +
        '<td>' + (st.phone || 0) + '</td>' +
        '<td style="color:' + (st.preblock ? '#fbbf24' : 'inherit') + ';">' + (st.preblock || 0) + '</td>' +
        '<td>' + fmtBytes(st.bytes) + '</td>' +
        '<td class="muted">' + fmtAgo(p.last_used) + '</td>' +
        '<td style="white-space:nowrap;">' +
          '<button type="button" class="btn btn-secondary btn-sm" data-pxtest="' + esc(p.id) + '" title="Test now"><i class="fa-solid fa-rotate"></i></button> ' +
          '<button type="button" class="btn btn-danger btn-sm" data-pxdel="' + esc(p.id) + '" title="Remove"><i class="fa-solid fa-trash"></i></button>' +
        '</td></tr>';
    }).join('');
    list.innerHTML = '<table style="width:100%;border-collapse:collapse;"><thead><tr class="muted" style="text-align:left;">' +
      '<th>Status</th><th>Host</th><th>User</th><th>Tries</th><th>Banked</th><th>Phone wall</th><th>Rate-limit</th><th>Data</th><th>Last used</th><th></th>' +
      '</tr></thead><tbody>' + rows + '</tbody></table>';
  }

  function proxyCall(url, body, msg) {
    var m = $('igv2-px-msg');
    if (m) m.textContent = msg || '';
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json(); })
      .then(function (j) { loadProxies(); return j; })
      .catch(function (e) { if (m) m.textContent = 'failed: ' + e; });
  }

  function wireProxies() {
    var add = $('igv2-px-add');
    if (add) add.addEventListener('click', function () {
      var ta = $('igv2-px-text');
      var text = ta ? ta.value.trim() : '';
      if (!text) { toast('Paste at least one proxy line', 'warning'); return; }
      proxyCall('/api/igv2/proxies', { text: text }, 'adding + testing\u2026').then(function (j) {
        if (!j) return;
        var m = $('igv2-px-msg');
        if (m) m.textContent = 'added ' + (j.added || 0) + ', duplicates ' + (j.duplicate || 0) + ', invalid ' + (j.invalid || 0);
        if (j.added && ta) ta.value = '';
      });
    });
    var pr = $('igv2-px-probe');
    if (pr) pr.addEventListener('click', function () { proxyCall('/api/igv2/proxies/probe', { id: 'all' }, 'testing all\u2026').then(function () { var m = $('igv2-px-msg'); if (m) m.textContent = 'tested'; }); });
    var list = $('igv2-px-list');
    if (list) list.addEventListener('click', function (ev) {
      var b = ev.target.closest('button');
      if (!b) return;
      if (b.dataset.pxdel) { if (confirm('Remove this proxy?')) proxyCall('/api/igv2/proxies/remove', { id: b.dataset.pxdel }, 'removed'); }
      else if (b.dataset.pxtest) proxyCall('/api/igv2/proxies/probe', { id: b.dataset.pxtest }, 'testing\u2026');
    });
    loadProxies();
  }

  function wire() {
    if ($('igv2-start')) $('igv2-start').addEventListener('click', start);
    if ($('igv2-stop')) $('igv2-stop').addEventListener('click', stop);
    if ($('igv2-clear')) $('igv2-clear').addEventListener('click', function () {
      buf.clear(); var el = $('igv2-log'); if (el) el.textContent = '';
    });
    if ($('igv2-copy')) $('igv2-copy').addEventListener('click', function () {
      try { navigator.clipboard.writeText(buf.text()); toast('Log copied', 'success'); } catch (e) {}
    });
    try {
      var saved = localStorage.getItem('nova_igv2_serials');
      if (saved && $('igv2-serials')) $('igv2-serials').value = saved;
    } catch (e) {}
    // The saved/default serial (localhost:5555) goes stale when instances are
    // recreated on other ports: sync it with the instances that are running now.
    fetch('/api/emu/instances', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : []; })
      .then(function (list) {
        var live = (list || []).filter(function (i) { return i.running && i.serial; })
          .map(function (i) { return i.serial; });
        var el = $('igv2-serials');
        if (!el || !live.length) return;
        var cur = el.value.split(',').map(function (x) { return x.trim(); }).filter(Boolean);
        if (!cur.length || cur.some(function (x) { return live.indexOf(x) < 0; })) {
          el.value = live.join(',');
          var c = $('igv2-conc'); if (c) c.value = String(Math.min(live.length, 10));
          try { localStorage.setItem('nova_igv2_serials', el.value); } catch (e) {}
        }
      }).catch(function () {});
    if ($('igv2-serials')) $('igv2-serials').addEventListener('change', function () {
      try { localStorage.setItem('nova_igv2_serials', this.value); } catch (e) {}
    });
    wireProxies();
    if ($('igv2-mode')) {
      try {
        var mv = localStorage.getItem('nova_igv2_mode');
        if (mv) $('igv2-mode').value = mv;
      } catch (e) {}
      $('igv2-mode').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv2_mode', this.value); } catch (e) {}
        append('[mode] ' + this.value + ' — applies to the next start');
      });
    }
  }

  function boot() {
    root = $('igv2-root');
    if (!root) return;
    shell();
    if (window.NovaDiag) { NovaDiag.refreshReasons(); NovaDiag.refreshLogs(); }
    refresh();
    syncSerials();
    if (timer) clearInterval(timer);
    timer = setInterval(function () { refresh(); syncSerials(); loadProxies(); }, 4000);
    if (tick) clearInterval(tick);
    tick = setInterval(tickTimer, 1000);
    NovaPoolPanel.subscribe(handleEvent, 'igv2');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
