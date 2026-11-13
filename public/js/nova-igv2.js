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
              '<option value="ru">Russian signup → Via login → cookie</option>' +
              '<option value="es">Spanish signup → web login → cookie (new)</option>' +
              '<option value="mix">Mix: Arabic / Russian / Spanish (random per try)</option>' +
              '<option value="both">Legacy: app → browser cookies (both)</option>' +
              '<option value="web">Legacy: browser only (join + cookies)</option>' +
              '<option value="app">Legacy: app → browser cookies (same as both)</option>' +
            '</select></div>' +
          '<div class="creator-field"><label>Proxy <span class="creator-option-hint">route</span></label>' +
            '<select id="igv2-proxy" class="form-control" title="Proxy is only attached when connected from the Emulator UI">' +
              '<option value="off" selected>Off — direct connection (unless connected in Emulator UI)</option>' +
              '<option value="on">On — use the proxy pool</option>' +
            '</select></div>' +
          '<div class="creator-field"><label>Email provider <span class="creator-option-hint">signup inbox</span></label>' +
            '<select id="igv2-mail" class="form-control" title="Which temp-mail service receives the Instagram codes. grabmail has a 1000 requests/day/IP quota; priyo.email has none we hit; emailondesk.com has no inbox API yet.">' +
              '<option value="priyo">priyo.email (recommended)</option>' +
              '<option value="grabmail">grabmail.io</option>' +
              '<option value="mailtm">mail.tm</option>' +
              '<option value="emailondesk" disabled>emailondesk.com (no inbox API yet)</option>' +
            '</select></div>' +
          '<div class="creator-field"><label>Zenex API key <span class="creator-option-hint" id="igv2-zx-hint">for the phone wall</span></label>' +
            '<div style="display:flex;gap:6px;"><input id="igv2-zx-key" class="form-control" type="password" autocomplete="off" placeholder="ZNX_… (stored on this PC only)">' +
            '<button id="igv2-zx-save" class="btn btn-secondary" type="button">Save</button></div></div>' +
          '<div class="creator-field creator-field--switch"><label>Headless mint</label>' +
            '<label class="switch" title="Cookie-mint browser runs headless (recommended)."><input type="checkbox" id="igv2-headless" checked><span class="slider"></span></label></div>' +
        '</div>' +
        '<div class="creator-service-note" style="margin-top:.6rem;">' +
          '<i class="fa-solid fa-circle-info" style="color:#4ade80;"></i> ' +
          'Needs: <strong>adb</strong> on PATH + at least one booted Redroid (serial above, adb online, Instagram installed). ' +
          'Challenged accounts are set aside (not purged) with bounded retries.</div>' +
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
        post('/api/igv2/start', { concurrency: parseInt(($('igv2-conc') || {}).value || 1, 10) || 1, target: target, serials: serials, headless: headless, delay: delay, mode: mode, mail: ($('igv2-mail') || {}).value || 'priyo', proxy: ($('igv2-proxy') || {}).value !== 'off' });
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
    if ($('igv2-proxy') && !state.running && s.proxy !== undefined) {
      try { $('igv2-proxy').value = s.proxy === false ? 'off' : 'on'; } catch (e) {}
    }
    if (s.mail && $('igv2-mail') && !state.running) {
      try { $('igv2-mail').value = s.mail; } catch (e) {}
    }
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
        // Coin Miner instances are not IG devices: the server already drops them
        // (server/emu/fleet.js), and a serial they own must not survive in the
        // field either — a stale `localhost:5557` would sign accounts up on a
        // mining phone.
        var fleet = (list || []).filter(function (i) { return i.serial && !i.miner && !/^cm-/.test(i.name || ''); });
        var live = fleet.filter(function (i) { return i.running && i.adb; })
          .map(function (i) { return i.serial; });
        var known = fleet.map(function (i) { return i.serial; });
        _emuWant = live;
        var inp = $('igv2-serials');
        if (!inp) return;
        var cur = (inp.value || '').split(',').map(function (x) { return x.trim(); }).filter(Boolean);
        var valid = cur.filter(function (s) { return known.indexOf(s) >= 0; });
        if (!valid.length && live.length) {
          inp.value = live[0];
          try { localStorage.setItem('nova_igv2_serials', live[0]); } catch (e) {}
        } else if (valid.length !== cur.length) {
          inp.value = valid.join(',');
          try { localStorage.setItem('nova_igv2_serials', valid.join(',')); } catch (e) {}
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
        var live = (list || []).filter(function (i) { return i.running && i.serial && !i.miner && !/^cm-/.test(i.name || ''); })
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
    if ($('igv2-zx-save')) {
      var zxShow = function (j) {
        var h = $('igv2-zx-hint'), k = $('igv2-zx-key');
        if (h) h.textContent = j && j.set ? 'saved ' + j.hint + ' — used for the phone wall' : (j && j.error) || 'for the phone wall';
        if (k) k.value = '';
      };
      fetch('/api/igv2/zenex-key').then(function (r) { return r.json(); }).then(zxShow).catch(function () {});
      $('igv2-zx-save').addEventListener('click', function () {
        fetch('/api/igv2/zenex-key', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: ($('igv2-zx-key') || {}).value || '' }) })
          .then(function (r) { return r.json(); }).then(function (j) { zxShow(j); append('[zenex] key ' + (j.set ? 'saved' : 'cleared') + ' — applies to the next start'); })
          .catch(function (e) { append('[zenex] save failed: ' + e); });
      });
    }
    if ($('igv2-proxy')) {
      try {
        var pv = localStorage.getItem('nova_igv2_proxy');
        if (pv) $('igv2-proxy').value = pv;
      } catch (e) {}
      $('igv2-proxy').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv2_proxy', this.value); } catch (e) {}
        append('[proxy] ' + (this.value === 'off' ? 'OFF — direct connection' : 'ON — proxy pool') + ' — applies to the next start');
      });
    }
    if ($('igv2-mail')) {
      try {
        var ml = localStorage.getItem('nova_igv2_mail');
        if (ml) $('igv2-mail').value = ml;
      } catch (e) {}
      $('igv2-mail').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv2_mail', this.value); } catch (e) {}
        append('[mail] ' + this.value + ' — applies to the next start');
      });
    }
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
    timer = setInterval(function () { refresh(); syncSerials(); }, 4000);
    if (tick) clearInterval(tick);
    tick = setInterval(tickTimer, 1000);
    NovaPoolPanel.subscribe(handleEvent, 'igv2');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
