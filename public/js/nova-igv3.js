/* nova-igv3.js — "IG Creator - v3" panel (EMULATOR route).
 *
 * Chain per account (learned manually 2026-10-28):
 *   1. META LIST  — pop the oldest MetaCreated account (crash-safe claim)
 *   2. APP LOGIN  — Meta email+password in the native IG app → join card
 *                   (email row) → name (from Horizon profile) → username →
 *                   Allow and create → denies → skips → home
 *   3. LOGOUT     — profile → Options → Log out (double confirm)
 *   4. BROWSER    — WebView-shell login, same creds (priyo email code) →
 *                   sessionid header (gated: sessionid + >=100 chars)
 *   5. BANKED     — platform Meta+Instagram, status Created, cookies stored
 *
 * Engine call: POST /api/igv3/start { target, serials, headless, delay }
 * SSE route tag: igv3 (own slot — never disturbs Meta/IG/TG/v2 engines).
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
  var ROUTE = 'igv3';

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
              '<i class="fa-brands fa-instagram" style="color:#38bdf8;"></i> IG Creator - v3' +
              '<span class="nav-pill nav-pill--tool" style="background:rgba(56,189,248,.15);color:#38bdf8;">EMULATOR</span>' +
            '</h2>' +
          '</div>' +
          '<div class="creator-actions" style="display:flex;gap:.5rem;align-items:center;">' +
            '<button id="igv3-start" type="button" class="btn btn-primary"><i class="fa-solid fa-play"></i> Start v3</button>' +
            '<button id="igv3-stop" type="button" class="btn btn-danger" style="display:none;"><i class="fa-solid fa-stop"></i> Stop</button>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;">' +
        statCard('META LIST', 'igv3-kpi-meta', '', '#a5b4fc') +
        statCard('BANKED (cookies)', 'igv3-kpi-banked', '', '#38bdf8') +
        statCard('IG POOL', 'igv3-kpi-pool', '', '#4ade80') +
        statCard('ENGINE', 'igv3-kpi-status', 'idle', '#f59e0b') +
      '</div>' +

      '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.9rem;flex-wrap:wrap;gap:.6rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-sliders" style="color:#38bdf8;"></i> v3 Settings</h3>' +
          '<div class="insta-tab-row" id="igv3-src-tabs">' +
            '<button type="button" class="insta-tab active" data-src="meta"><span>Meta list</span></button>' +
            '<button type="button" class="insta-tab" data-src="direct"><span>Direct email</span></button>' +
          '</div>' +
        '</div>' +
        '<div class="creator-grid" id="igv3-direct-opts" style="display:none;">' +
          '<div class="creator-services" style="grid-column:1/-1;"><div class="creator-service">' +
            '<div class="creator-service-title"><i class="fa-solid fa-envelope" style="color: var(--accent-cyan);"></i> Mail Inbox</div>' +
            '<input type="hidden" id="igv3-provider" value="grabmail">' +
            '<div class="creator-options">' +
              '<label class="creator-option"><input type="radio" name="igv3-mail" value="priyo"><i class="fa-solid fa-paper-plane" style="color:#34d399;"></i> priyo.email</label>' +
              '<label class="creator-option"><input type="radio" name="igv3-mail" value="grabmail" checked><i class="fa-solid fa-envelope-open-text" style="color:#a3e635;"></i> grabmail.io</label>' +
            '</div></div></div>' +
          '<div class="creator-field"><label>Display name </label>' +
            '<input id="igv3-display" class="form-control" type="text" value="" placeholder="e.g. Maya Roche"></div>' +
          '<div class="creator-field creator-field--switch"><label>Proton rotate </label>' +
            '<label class="switch" title="System-wide tunnel (same as Meta creator). Affects every slot when it swaps."><input type="checkbox" id="igv3-proton"><span class="slider"></span></label></div>' +
          '<div class="creator-field creator-field--switch"><label>Auto-switch mail </label>' +
            '<label class="switch" title="Restrict-domain flag retries once on the other provider with a fresh inbox."><input type="checkbox" id="igv3-rotatemail"><span class="slider"></span></label></div>' +
          '<div class="creator-field"><label>VPN country <span class="creator-option-hint">USA-only pool by default</span></label>' +
            '<input id="igv3-vpncountry" class="form-control" type="text" value="" placeholder="US (default)"></div>' +
        '</div>' +
        '<div class="creator-grid">' +
          '<input id="igv3-serials" type="hidden" value="">' +
          '<span class="creator-option-hint" id="igv3-serial-hint">auto — first online emulator</span>' +
          '<div class="creator-field"><label>Creators (parallel)</label>' +
            '<input id="igv3-conc" class="form-control" type="number" min="1" max="10" value="1"></div>' +
          '<div class="creator-field"><label>Target (0 = &infin;)</label>' +
            '<input id="igv3-target" class="form-control" type="number" min="0" value="0"></div>' +
          '<div class="creator-field"><label>Delay between slots (s)</label>' +
            '<input id="igv3-delay" class="form-control" type="number" min="0" value="4"></div>' +
          '<div class="creator-option"><span class="creator-option-icon"><i class="fa-solid fa-clock" style="color:#f59e0b;"></i></span>' +
            '<label class="creator-option-label" title="How long to wait for the SMS. No code inside the window = the Meta account is deleted and the slot moves on.">SMS wait (s)</label>' +
            '<input id="igv3-smswait" class="form-control" type="number" min="10" max="600" value="40"></div>' +
          '<div class="creator-option"><span class="creator-option-icon"><i class="fa-solid fa-globe" style="color:#38bdf8;"></i></span>' +
            '<label class="creator-option-label" title="Zenex range to buy the SMS number from — same format as OTP Lab. One or many, comma separated. Empty = Guinea default (224651XXX/224657XXX/224655XXX).">SMS range</label>' +
            '<input id="igv3-smsrange" class="form-control" type="text" value="" placeholder="393XXX7006 (empty = Guinea)"></div>' +
          '<div class="creator-field creator-field--switch"><label>Headless mint</label>' +
            '<label class="switch" title="Browser leg runs headless (recommended)."><input type="checkbox" id="igv3-headless" checked><span class="slider"></span></label></div>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1.25rem;">' +
        '<div class="insta-results-header">' +
          '<div class="insta-tab-row" id="igv3-tabs">' +
            '<button type="button" class="insta-tab active" data-tab="all"><span>All</span> <span class="badge-pill bg-muted" id="igv3-n-all">0</span></button>' +
            '<button type="button" class="insta-tab" data-tab="banked"><span>Banked</span> <span class="badge-pill bg-muted" id="igv3-n-banked">0</span></button>' +
            '<button type="button" class="insta-tab" data-tab="appeal"><span>Appeal</span> <span class="badge-pill bg-muted" id="igv3-n-appeal">0</span></button>' +
          '</div>' +
          '<div class="creator-results-tools">' +
            '<select class="form-control" id="igv3-pp" style="font-size:.8rem;padding:.35rem .6rem;width:auto;">' +
              '<option value="10" selected>10 / page</option><option value="25">25 / page</option><option value="50">50 / page</option></select>' +
            '<div style="min-width:170px;"><input type="search" id="igv3-filter" autocomplete="off" class="form-control" placeholder="Filter results..." style="font-size:.8rem;padding:.35rem .75rem;"></div>' +
          '</div>' +
        '</div>' +
        '<div class="table-wrap"><table class="metainsta-table"><thead><tr>' +
          '<th>#</th><th>Uname</th><th>Email</th><th>Password</th><th>Phone</th><th>Status</th><th>Created</th><th style="text-align:right;">Actions</th>' +
        '</tr></thead><tbody id="igv3-done"></tbody></table></div>' +
        '<div class="metainsta-pagination" id="igv3-pager"></div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-terminal"></i> Live Engine Log (SSE)</h3>' +
          '<div style="display:flex;gap:.5rem;align-items:center;">' +
            '<label style="display:flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--text-dim);"><input type="checkbox" id="igv3-autoscroll" checked> Auto-scroll</label>' +
            '<button id="igv3-copy" type="button" class="btn btn-secondary btn-sm">Copy Log</button>' +
            '<button id="igv3-clear" type="button" class="btn btn-secondary btn-sm">Clear Log</button>' +
          '</div>' +
        '</div>' +
        '<div id="igv3-log" class="log-container" style="height:260px;overflow-y:auto;background:#060910;border:1px solid var(--border-color);' +
          'border-radius:8px;padding:.75rem;font-family:var(--font-mono);font-size:.78rem;white-space:pre-wrap;"></div>' +
      '</div>' +

      (window.NovaDiag ? NovaDiag.renderHtml('igv3', 'igv3') : '');

    wire();
  }

  function append(line) {
    buf.push(line);
    var el = $('igv3-log');
    if (!el) return;
    el.textContent = buf.text();
    var auto = $('igv3-autoscroll');
    if (!auto || auto.checked) el.scrollTop = el.scrollHeight;
  }

  function post(url, body) { return NovaPoolPanel.postJson(url, body, append, refresh); }

  var inbox = {};   // email -> { txt, code, provider } — survives the 4s table redraw

  function otpHtml(email) {
    var r = inbox[email];
    if (!r) return '<span class="mono muted" data-otpres></span>';
    if (r.code) return '<span class="mono" data-otpres data-copy="' + esc(r.code) + '" title="' + esc(r.provider || '') + ' — click to copy" style="color:#34d399;font-weight:700;letter-spacing:.1em;cursor:pointer;">' + esc(r.code) + '</span>';
    return '<span class="mono muted" data-otpres>' + esc(r.txt) + '</span>';
  }

  // Same multi-provider lookup as the Mail OTP page (/api/otpcheck).
  function otpFor(email, el, prov) {
    inbox[email] = { txt: '…' };
    if (el) el.textContent = '…';
    fetch('/api/otpcheck', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ emails: [email], hints: prov ? (function () { var h = {}; h[String(email).toLowerCase()] = prov; return h; })() : {} }) })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        var r = j && j.ok && j.results && j.results[0];
        var txt = !r ? 'unavailable' : (r.code ? r.code : ('no code (' + (r.messages || 0) + ' mail)'));
        inbox[email] = { txt: txt, code: r && r.code, provider: r && r.provider };
        drawDone();
        append('[inbox] ' + email + ' → ' + txt + (r && r.provider ? (' (' + r.provider + ')') : '') + (r && r.subject ? (' — ' + r.subject) : ''));
        if (r && r.code) toast('OTP for ' + email + ': ' + r.code, 'success', 15000);
      })
      .catch(function () { inbox[email] = { txt: 'failed' }; drawDone(); });
  }

  function otpBtn(email) {
    return '<button class="btn btn-secondary btn-sm" data-otp="' + String(email).replace(/&/g, '&amp;').replace(/"/g, '&quot;') + '">OTP</button>' +
      ' <span class="mono muted" data-otpres></span>';
  }

  var srcTab = 'meta';
  try { srcTab = localStorage.getItem('nova_igv3_source') || 'meta'; } catch (e) {}
  if (srcTab !== 'direct') srcTab = 'meta';

  function paintSrc() {
    var tabs = root.querySelectorAll('#igv3-src-tabs .insta-tab');
    for (var i = 0; i < tabs.length; i++) tabs[i].classList.toggle('active', tabs[i].getAttribute('data-src') === srcTab);
    var d = $('igv3-direct-opts'); if (d) d.style.display = srcTab === 'direct' ? '' : 'none';
    var t = $('igv3-src-note-txt');
    if (t) t.textContent = srcTab === 'direct'
      ? 'Direct chain: native email signup → code → birthday → captcha (auto) → Zenex Guinea SMS → selfie upload → appeal park. No Meta account needed.'
      : 'Meta-list chain: app login → join → logout → bank. Human-checked accounts log out and park for appeal.';
    var btn = $('igv3-start');
    if (btn) btn.innerHTML = '<i class="fa-solid fa-play"></i> Start v3' + (srcTab === 'direct' ? ' (direct)' : '');
  }

  function start() {
    var btn = $('igv3-start');
    if (btn) btn.disabled = true;
    fetch('/api/igv3/status', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (btn) btn.disabled = false;
        if (!s) throw new Error('status unavailable');
        if (srcTab === 'meta' && !s.meta_list_available) { toast('Meta list is empty — create Meta accounts first.', 'error', 12000); return; }
        var serials = (($('igv3-serials') || {}).value || '').trim();
        var conc = parseInt(($('igv3-conc') || {}).value || 1, 10) || 1;
        var proceed = function (resolved) {
          serials = (resolved || '').trim();
          if ($('igv3-serials')) $('igv3-serials').value = serials;
          var target = parseInt(($('igv3-target') || {}).value || 0, 10) || 0;
        var delay = parseInt(($('igv3-delay') || {}).value || 0, 10) || 0;
        var headless = $('igv3-headless') ? $('igv3-headless').checked : true;
        var provider = ($('igv3-provider') || {}).value || 'grabmail';
        var display = srcTab !== 'direct' ? '' : (($('igv3-display') || {}).value || '').trim().slice(0, 60);
        var direct = srcTab === 'direct'; // these controls are hidden on the Meta-list tab — don't send their stale values
        var proton = direct && $('igv3-proton') ? $('igv3-proton').checked : false;
        var rotmail = direct && $('igv3-rotatemail') ? $('igv3-rotatemail').checked : false;
        var vpnc = !direct ? '' : (($('igv3-vpncountry') || {}).value || '').trim().toUpperCase().slice(0, 60);
        append('> start ' + srcTab + ' (meta=' + s.meta_list_available + ', target=' + (target || '∞') +
               ', creators=' + conc + ', sms=' + smsWait + 's, range=' + (smsRange || 'default') + ', serials=' + (serials || 'auto') +
               (srcTab === 'direct' ? (', via=' + provider) : '') + ')');
        try { if (window.location.hash !== '#/igv3') window.location.hash = '#/igv3'; var lg = $('igv3-log'); if (lg && lg.scrollIntoView) lg.scrollIntoView({ block: 'nearest' }); } catch (e) {}
        var smsWait = parseInt((($('igv3-smswait') || {}).value || 40), 10) || 40;
        var smsRange = String((($('igv3-smsrange') || {}).value || '')).trim();
        if (smsRange && !/^\d{3,}X*$/i.test(smsRange.split(',')[0].trim())) {
          append('[sms range] "' + smsRange + '" looks wrong — expected digits + X wildcard, e.g. 393XXX7006'); 
        }
        post('/api/igv3/start', { concurrency: conc, target: target, serials: serials, headless: headless, delay: delay, sms_wait: smsWait, sms_range: smsRange, source: srcTab, provider: provider, display: display, proton_rotate: proton, rotate_mail: rotmail, vpn_country: vpnc });
        };
        if (serials) { proceed(serials); return; }
        fetch('/api/emu/instances', { cache: 'no-store' })
          .then(function (r) { return r.ok ? r.json() : []; })
          .then(function (list) {
            var all = (list || []).filter(function (i) { return i.serial && !i.miner && !/^cm-/.test(i.name || ''); });
            var running = all.filter(function (i) { return i.running && i.adb && !i.miner && !/^cm-/.test(i.name || ''); }).map(function (i) { return i.serial; });
            var stopped = all.filter(function (i) { return !(i.running && i.adb); }).map(function (i) { return i.serial; });
            proceed(running.concat(stopped).slice(0, conc).join(','));
          })
          .catch(function () { proceed(''); });
      })
      .catch(function (e) { if (btn) btn.disabled = false; toast('Could not verify the Meta list: ' + e, 'error', 12000); });
  }

  function stop() {
    if (!state.isMine) { toast('Another task is running — stop it from its own page.', 'warn', 10000); return; }
    post('/api/igv3/stop', {});
  }

  function setRunning(running, cfg) {
    state.running = !!running;
    if (running && !state.startedAt) state.startedAt = Date.now();
    if (!running) state.startedAt = 0;
    cfg = cfg || {};
    var isMine = !!running;
    state.isMine = isMine;
    var startBtn = $('igv3-start'), stopBtn = $('igv3-stop');
    if (startBtn) startBtn.style.display = running ? 'none' : 'inline-flex';
    if (stopBtn) stopBtn.style.display = isMine ? 'inline-flex' : 'none';
    var kpi = $('igv3-kpi-status');
    if (kpi) {
      kpi.textContent = isMine ? 'LIVE' : (running ? 'BUSY' : 'IDLE');
      kpi.style.color = isMine ? '#38bdf8' : '#f59e0b';
    }
    if (kpi && kpi.nextElementSibling) kpi.nextElementSibling.textContent = isMine ? 'app → logout → browser' : 'idle';
    var badge = $('igv3-badge');
    if (badge) badge.textContent = String(state.banked || 0);
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function tickTimer() {
    void pad;
    return;
  }

  function syncSerials() {
    fetch('/api/emu/instances', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (list) {
        var all = (list || []).filter(function (i) { return i.serial && !i.miner && !/^cm-/.test(i.name || ''); });
        var running = all.filter(function (i) { return i.running && i.adb && !i.miner && !/^cm-/.test(i.name || ''); }).map(function (i) { return i.serial; });
        var stopped = all.filter(function (i) { return !(i.running && i.adb); }).map(function (i) { return i.serial; });
        var ordered = running.concat(stopped);
        var inp = $('igv3-serials');
        if (inp) {
          var conc = parseInt(($('igv3-conc') || {}).value || 1, 10) || 1;
          inp.value = ordered.slice(0, conc).join(',');
        }
        var hint = $('igv3-serial-hint');
        if (hint) hint.textContent = running.length ? ('auto: ' + ordered.slice(0, conc).join(', ')) : 'auto — starting first emulator';
      })
      .catch(function () {});
  }

  function refresh() {
    fetch('/api/igv3/status', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (!s) return;
        setRunning(s.running, s.engine || null);
        var m = $('igv3-kpi-meta'); if (m) m.textContent = String(s.meta_list_available || 0);
        var p = $('igv3-kpi-pool'); if (p) p.textContent = String(s.ig_pool_available || 0);
      })
      .catch(function () {});
    fetch('/api/meta-insta/accounts', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (a) { if (a) renderDone(a.accounts || []); })
      .catch(function () {});
  }

  function esc(v) { return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }

  // Free emulator = an online serial the running creator is not using.
  function openSession(id, btn) {
    fetch('/api/emu/instances', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : []; }).then(function (list) {
      var busy = (($('igv3-serials') || {}).value || '').split(',').map(function (x) { return x.trim(); });
      var live = (list || []).filter(function (i) { return i.running && i.adb && i.serial && !i.miner && !/^cm-/.test(i.name || ''); }).map(function (i) { return i.serial; });
      var free = live.filter(function (s) { return !state.running || busy.indexOf(s) < 0; });
      if (!free.length) { toast('No free emulator online — start another one in Emulator.', 'error', 8000); return; }
      // Same-to-same: prefer the device the session was saved on, if it is free.
      var pref = btn ? btn.getAttribute('data-pref') : '';
      var serial = (pref && free.indexOf(pref) >= 0) ? pref : free[free.length - 1];
      if (pref && serial !== pref) toast('Original device ' + pref + ' is busy/offline — restoring on ' + serial + ' (different device identity).', 'warn', 8000);
      if (btn) btn.disabled = true;
      append('> open ' + id + ' on ' + serial);
      return fetch('/api/igv3/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: id, serial: serial }) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          if (btn) btn.disabled = false;
          toast(j.status === 'SUCCESS' ? ('Logging in on ' + serial + ' — watch the log') : (j.error || 'failed'), j.status === 'SUCCESS' ? 'success' : 'error', 8000);
        });
    }).catch(function (e) { if (btn) btn.disabled = false; toast('open failed: ' + e, 'error', 8000); });
  }

  // The accounts API returns `extra` as an object OR a JSON string.
  function exOf(x) {
    var e = x && x.extra;
    if (typeof e === 'string') { try { e = JSON.parse(e); } catch (er) { e = null; } }
    return e && typeof e === 'object' ? e : {};
  }

  var done = { all: [], tab: 'all', page: 1 };

  function copyBtn(v, title) {
    return '<button type="button" class="btn btn-secondary btn-sm" data-copy="' + esc(v) + '" title="' + title + '" style="padding:.15rem .45rem;"><i class="fa-solid fa-copy"></i></button>';
  }

  function renderDone(all) {
    done.all = (all || []).filter(function (x) {
      var ex = exOf(x);
      // v3 owns every row it claimed (igv3_route), plus the older shapes that
      // predate the tag. Without the tag, in-progress/failed rows fell through
      // to the Meta/IG page and looked like they "moved" there.
      if (ex.igv3_route === 'v3') return true;
      return (ex.igv3_banked && String(x.status || '') === 'Created') || String(x.status || '') === 'Needs_Rest';
    }).sort(function (a, b) {
      return Number((exOf(b).igv3_banked_at || b.created_at || 0)) - Number((exOf(a).igv3_banked_at || a.created_at || 0));
    });
    drawDone();
  }

  function drawDone() {
    var body = $('igv3-done'); if (!body) return;
    var isAppeal = function (x) { return String(x.status || '') === 'Needs_Rest'; };
    var set = function (id, n) { var e = $(id); if (e) e.textContent = String(n); };
    set('igv3-n-all', done.all.length);
    set('igv3-n-banked', done.all.filter(function (x) { return !isAppeal(x); }).length);
    set('igv3-n-appeal', done.all.filter(isAppeal).length);
    var q = String((($('igv3-filter') || {}).value) || '').toLowerCase().trim();
    var rows = done.all.filter(function (x) {
      if (done.tab === 'banked' && isAppeal(x)) return false;
      if (done.tab === 'appeal' && !isAppeal(x)) return false;
      if (!q) return true;
      return [x.email, x.username, x.instagram_username, x.name].join(' ').toLowerCase().indexOf(q) >= 0;
    });
    var pp = parseInt((($('igv3-pp') || {}).value) || 10, 10) || 10;
    var pages = Math.max(1, Math.ceil(rows.length / pp));
    if (done.page > pages) done.page = pages;
    var start = (done.page - 1) * pp;
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="8"><div class="insta-empty-state"><i class="fa-solid fa-inbox" style="font-size:2rem;color:var(--text-muted);opacity:.5;margin-bottom:.5rem;"></i>' +
        '<p>Nothing processed yet. Click <strong>Start v3</strong>.</p></div></td></tr>';
    } else {
      body.innerHTML = rows.slice(start, start + pp).map(function (x, i) {
        var ex = exOf(x);
        var em = String(x.email || ex.priyo_email || (x.mail_tokens || {}).grabmail_email || '');
        var pw = String(x.meta_password || x.password || '');
        var ph = String(x.phone || ex.phone || '');
        var un = String(x.instagram_username || x.username || '');
        var at = ex.igv3_banked_at || ex.igv2_appeal_at || x.created_at || '';
        var when = '';
        try { when = typeof at === 'number' ? new Date(at * 1000).toLocaleString() : String(at || ''); } catch (e) {}
        var badge = isAppeal(x)
          ? '<span class="badge-pill" style="background:rgba(245,158,11,.15);color:#fbbf24;" title="Human check → appeal pending (~1h)">Appeal</span>'
          : '<span class="badge-pill bg-emerald" title="Onboarded, logged out">Banked</span>';
        return '<tr>' +
          '<td style="color:var(--text-muted);font-variant-numeric:tabular-nums;">' + (start + i + 1) + '</td>' +
          '<td class="mono"><span>' + esc(un || '—') + '</span> ' + copyBtn(un, 'Copy username') + '</td>' +
          '<td class="mono"><span>' + esc(em || '—') + '</span> ' + copyBtn(em, 'Copy email') + '</td>' +
          '<td class="mono"><span>' + esc(pw.replace(/.(?=.{3})/g, '•') || '—') + '</span> ' + copyBtn(pw, 'Copy password') + '</td>' +
          '<td class="mono"><span>' + esc(ph || '—') + '</span> ' + (ph ? copyBtn(ph, 'Copy phone') : '') + '</td>' +
          '<td>' + badge + '</td>' +
          '<td style="color:var(--text-muted);font-size:.78rem;white-space:nowrap;">' + esc(when || '—') + '</td>' +
          '<td><div class="metainsta-actions">' +
            (em ? '<button type="button" class="btn btn-secondary btn-sm" data-otp="' + esc(em) + '" data-prov="' + esc(x.mail_provider || '') + '" title="Read the latest code from this inbox"><i class="fa-solid fa-envelope"></i> Inbox</button> ' + otpHtml(em) : '') +
            '<button type="button" class="btn btn-primary btn-sm" data-sess="' + esc(x.id) + '" data-pref="' + esc(ex.app_session_serial || '') + '" title="' + (ex.app_session ? 'Restore the saved app session (same device when free)' : 'Log this account into the IG app on a free emulator') + '"><i class="fa-brands fa-instagram"></i> Open' + (ex.app_session ? ' <span style="font-size:.65rem;opacity:.8;">session</span>' : '') + '</button>' +
            copyBtn(un + '|' + pw + '|' + em, 'Copy uname|pass|email') +
            '<button type="button" class="btn btn-danger btn-sm" data-del="' + esc(x.id) + '" title="Delete this account (record + pin + saved session)"><i class="fa-solid fa-trash"></i></button>' +
          '</div></td></tr>';
      }).join('');
    }
    var pg = $('igv3-pager');
    if (pg) {
      var from = rows.length ? start + 1 : 0, to = Math.min(rows.length, start + pp);
      pg.innerHTML = '<span>Showing ' + from + '–' + to + ' of ' + rows.length + '</span><div class="metainsta-page-btns">' +
        '<button type="button" class="btn btn-secondary btn-sm" data-pg="prev"' + (done.page <= 1 ? ' disabled' : '') + '>‹ Prev</button>' +
        '<span style="padding:0 .5rem;">' + done.page + ' / ' + pages + '</span>' +
        '<button type="button" class="btn btn-secondary btn-sm" data-pg="next"' + (done.page >= pages ? ' disabled' : '') + '>Next ›</button></div>';
    }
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
      var b = $('igv3-kpi-banked'); if (b) b.textContent = String(state.banked);
      var badge = $('igv3-badge'); if (badge) badge.textContent = String(state.banked);
    }
    if (d.type === 'loop_stopped') { append('[engine] loop stopped' + (d.exit_code != null ? ' (code ' + d.exit_code + ')' : '')); refresh(); }
  }

  function wire() {
    if ($('igv3-start')) $('igv3-start').addEventListener('click', start);
    if ($('igv3-stop')) $('igv3-stop').addEventListener('click', stop);
    paintSrc();
    document.addEventListener('click', function (e) {
      if (!e.target || !e.target.closest) return;
      var st = e.target.closest('[data-src]');
      if (st && root.contains(st)) {
        srcTab = st.getAttribute('data-src') === 'direct' ? 'direct' : 'meta';
        try { localStorage.setItem('nova_igv3_source', srcTab); } catch (er) {}
        paintSrc(); return;
      }
    });
    var mailRadios = root.querySelectorAll('input[name="igv3-mail"]');
    function paintMail() {
      var v = ($('igv3-provider') || {}).value || 'grabmail';
      for (var i = 0; i < mailRadios.length; i++) mailRadios[i].checked = mailRadios[i].value === v;
    }
    for (var mi = 0; mi < mailRadios.length; mi++) {
      mailRadios[mi].addEventListener('change', function () {
        if (!this.checked) return;
        $('igv3-provider').value = this.value;
        try { localStorage.setItem('nova_igv3_provider', this.value); } catch (e) {}
      });
    }
    if ($('igv3-provider')) {
      try { var pv = localStorage.getItem('nova_igv3_provider'); if (pv) $('igv3-provider').value = pv; } catch (e) {}
      paintMail();
      $('igv3-provider').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv3_provider', this.value); } catch (e) {}
      });
    }
    if ($('igv3-display')) {
      try { var dv = localStorage.getItem('nova_igv3_display'); if (dv) $('igv3-display').value = dv; } catch (e) {}
      $('igv3-display').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv3_display', this.value); } catch (e) {}
      });
    }
    ['igv3-proton', 'igv3-rotatemail'].forEach(function (id, i) {
      var el = $(id);
      if (!el) return;
      try { var v = localStorage.getItem('nova_' + id); if (v !== null) el.checked = v === '1'; } catch (e) {}
      el.addEventListener('change', function () {
        try { localStorage.setItem('nova_' + id, this.checked ? '1' : '0'); } catch (e) {}
      });
    });
    // ---- SMS range: preset chips (Guinea/Togo/Italy) + live Zenex ranges ----
    if ($('igv3-smsrange')) {
      var PRESETS = [['224651XXX', 'Guinea'], ['224655XXX', 'Guinea'], ['224657XXX', 'Guinea'],
                     ['228979XXX', 'Togo'], ['393XXX7006', 'Italy']];
      var wrap = $('igv3-smsrange').parentElement;
      if (wrap && !$('igv3-smsrange-presets')) {
        var html = '<div id="igv3-smsrange-presets" style="display:flex;flex-wrap:wrap;gap:.35rem;margin-top:.4rem;">';
        html += PRESETS.map(function (p) {
          return '<button type="button" class="btn btn-secondary btn-sm" data-range="' + p[0] + '" ' +
                 'title="Add ' + p[1] + ' range ' + p[0] + '"><i class="fa-solid fa-plus"></i> ' + p[0] +
                 ' <span class="muted" style="font-weight:400">' + p[1] + '</span></button>';
        }).join('');
        html += '<button type="button" class="btn btn-secondary btn-sm" id="igv3-smsrange-live">' +
                '<i class="fa-solid fa-tower-cell"></i> Live ranges</button></div>';
        html += '<select id="igv3-smsrange-pick" class="form-control" style="display:none;margin-top:.35rem;"></select>';
        wrap.insertAdjacentHTML('afterend', html);
      }
      var rr = function () {
        return String(($('igv3-smsrange') || {}).value || '').split(',')
          .map(function (x) { return x.trim(); }).filter(Boolean);
      };
      var paintChips = function () {
        var cur = rr();
        var btns = root.querySelectorAll('#igv3-smsrange-presets [data-range]');
        for (var i = 0; i < btns.length; i++) {
          var on = cur.indexOf(btns[i].getAttribute('data-range')) >= 0;
          btns[i].classList.toggle('btn-primary', on);
          btns[i].classList.toggle('btn-secondary', !on);
        }
      };
      var setRanges = function (list) {
        var seen = {}, out = [];
        list.forEach(function (x) { x = String(x || '').trim(); if (x && !seen[x]) { seen[x] = 1; out.push(x); } });
        $('igv3-smsrange').value = out.join(',');
        try { localStorage.setItem('nova_igv3_smsrange', out.join(',')); } catch (e) {}
        paintChips();
      };
      try {
        var savedR = localStorage.getItem('nova_igv3_smsrange');
        if (savedR) $('igv3-smsrange').value = savedR;
      } catch (e) {}
      $('igv3-smsrange').addEventListener('change', function () { setRanges(rr()); });
      paintChips();
      document.addEventListener('click', function (e) {
        var b = e.target && e.target.closest ? e.target.closest('#igv3-smsrange-presets [data-range]') : null;
        if (!b || !root.contains(b)) return;
        var rg = b.getAttribute('data-range'), cur = rr(), i = cur.indexOf(rg);
        if (i >= 0) cur.splice(i, 1); else cur.push(rg);
        setRanges(cur);
      });
      var liveBtn = $('igv3-smsrange-live');
      if (liveBtn) liveBtn.addEventListener('click', function () {
        var sel = $('igv3-smsrange-pick');
        liveBtn.disabled = true;
        fetch('/api/otp/ranges', { cache: 'no-store' })
          .then(function (r) { return r.ok ? r.json() : { rows: [] }; })
          .then(function (d) {
            var rows = (d && d.rows) || [];
            if (!rows.length) { toast('No live Zenex ranges right now', 'error'); return; }
            sel.innerHTML = '<option value="">— pick a live range (' + rows.length + ') —</option>' +
              rows.map(function (x) {
                return '<option value="' + esc(x.range) + '">' + esc(x.range) + ' · ' +
                       esc(x.tag || x.service || '') + ' · ' + (x.hits || 0) + ' hits</option>';
              }).join('');
            sel.style.display = '';
          })
          .catch(function () { toast('Could not load live ranges', 'error'); })
          .then(function () { liveBtn.disabled = false; });
      });
      if ($('igv3-smsrange-pick')) {
        $('igv3-smsrange-pick').addEventListener('change', function () {
          if (!this.value) return;
          setRanges(rr().concat([this.value]));
          this.value = '';
        });
      }
      if ($('igv3-smswait')) {
        try { var sw = localStorage.getItem('nova_igv3_smswait'); if (sw) $('igv3-smswait').value = sw; } catch (e) {}
        $('igv3-smswait').addEventListener('change', function () {
          try { localStorage.setItem('nova_igv3_smswait', this.value); } catch (e) {}
        });
      }
    }
    if ($('igv3-vpncountry')) {
      try { var vc = localStorage.getItem('nova_igv3_vpncountry'); if (vc) $('igv3-vpncountry').value = vc; } catch (e) {}
      $('igv3-vpncountry').addEventListener('change', function () {
        try { localStorage.setItem('nova_igv3_vpncountry', this.value); } catch (e) {}
      });
    }
    // Delegated OTP buttons (queue + appeals rows re-render).
    document.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('[data-otp]') : null;
      if (!b || !root.contains(b)) return;
      var res = b.parentElement ? b.parentElement.querySelector('[data-otpres]') : null;
      otpFor(b.getAttribute('data-otp'), res, b.getAttribute('data-prov') || '');
    });
    document.addEventListener('click', function (e) {
      var del = e.target && e.target.closest ? e.target.closest('[data-del]') : null;
      if (!del || !root.contains(del)) return;
      var id = del.getAttribute('data-del');
      if (!id || !window.confirm('Delete this v3 account? (record + pin + saved session)')) return;
      fetch('/api/igv3/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: id }) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          toast(j.status === 'SUCCESS' ? 'Deleted' : (j.error || 'failed'), j.status === 'SUCCESS' ? 'success' : 'error', 6000);
          refresh();
        })
        .catch(function (er) { toast('Delete failed: ' + er, 'error', 6000); });
    });
    document.addEventListener('click', function (e) {
      var cp = e.target && e.target.closest ? e.target.closest('[data-copy]') : null;
      if (!cp || !root.contains(cp)) return;
      var v = cp.getAttribute('data-copy');
      if (!v) return;
      try { navigator.clipboard.writeText(v); toast('Copied', 'success', 1500); } catch (er) {}
    });
    document.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('[data-sess]') : null;
      if (!b || !root.contains(b)) return;
      openSession(b.getAttribute('data-sess'), b);
    });
    document.addEventListener('click', function (e) {
      if (!e.target || !e.target.closest) return;
      var t = e.target.closest('[data-tab]');
      if (t && root.contains(t)) {
        done.tab = t.getAttribute('data-tab'); done.page = 1;
        root.querySelectorAll('#igv3-tabs .insta-tab').forEach(function (b) { b.classList.toggle('active', b === t); });
        drawDone(); return;
      }
      var g = e.target.closest('[data-pg]');
      if (g && root.contains(g)) { done.page += g.getAttribute('data-pg') === 'next' ? 1 : -1; drawDone(); }
    });
    if ($('igv3-filter')) $('igv3-filter').addEventListener('input', function () { done.page = 1; drawDone(); });
    if ($('igv3-pp')) $('igv3-pp').addEventListener('change', function () { done.page = 1; drawDone(); });
    if ($('igv3-clear')) $('igv3-clear').addEventListener('click', function () {
      buf.clear(); var el = $('igv3-log'); if (el) el.textContent = '';
    });
    if ($('igv3-copy')) $('igv3-copy').addEventListener('click', function () {
      try { navigator.clipboard.writeText(buf.text()); toast('Log copied', 'success'); } catch (e) {}
    });
    try { localStorage.removeItem('nova_igv3_serials'); } catch (e) {}
    fetch('/api/emu/instances', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : []; })
      .then(function (list) {
        var all = (list || []).filter(function (i) { return i.serial && !i.miner && !/^cm-/.test(i.name || ''); });
        var running = all.filter(function (i) { return i.running && i.serial && !i.miner && !/^cm-/.test(i.name || ''); }).map(function (i) { return i.serial; });
        var stopped = all.filter(function (i) { return !(i.running && i.serial); }).map(function (i) { return i.serial; });
        var el = $('igv3-serials');
        if (!el) return;
        var c = $('igv3-conc'); var conc = c ? (parseInt(c.value || 1, 10) || 1) : 1;
        el.value = running.concat(stopped).slice(0, conc).join(',');
      }).catch(function () {});
  }

  function boot() {
    root = $('igv3-root');
    if (!root) return;
    shell();
    if (window.NovaDiag) { NovaDiag.refreshReasons(); NovaDiag.refreshLogs(); }
    refresh();
    syncSerials();
    if (timer) clearInterval(timer);
    timer = setInterval(function () { refresh(); syncSerials(); }, 4000);
    if (tick) clearInterval(tick);
    tick = setInterval(tickTimer, 1000);
    NovaPoolPanel.subscribe(handleEvent, 'igv3');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
