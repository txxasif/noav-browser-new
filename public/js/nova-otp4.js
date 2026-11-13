/* nova-otp4.js — "OTP Lab v4" panel (sidebar → TOOLS) — emulator channel.
 *
 * Visual language = Meta/Instagram list panels: page-title-row, metainsta-table, mono cells,
 * badge-pill states, metainsta-actions buttons, creator-panel/creator-field settings.
 *
 * Flow per number: TG bot number → FB Lite on the device → Forgot password → SMS → OTP →
 * (Recover) code + password → land in the app → export uid/token/cookies. No standalone
 * recovery run; a number that cannot reach a code screen is recorded and skipped.
 *
 * API: /api/otp4/*  status · devices · accounts(TG) · start · stop · saved · saved/csv · open · csv
 */
(function () {
  'use strict';

  var root = null, timer = null, sort = { key: 'created', dir: -1 }, page = 1, perPage = 25;
  var NP = window.NovaPoolPanel || {};
  var esc = NP.esc || function (s) { return String(s == null ? '' : s); };
  var toast = NP.toast || function (m) { console.log(m); };
  var statCard = NP.statCard || function (l, id, sub, c) {
    return '<div class="card-panel" style="padding:12px"><div style="font-size:.72rem;opacity:.7">' + l +
      '</div><div id="' + id + '" style="font-size:1.4rem;font-weight:700;color:' + (c || '#e2e8f0') + '">—</div>' +
      '<div style="font-size:.72rem;opacity:.6">' + sub + '</div></div>';
  };

  var SERVICES = ['FB NEW CREATE', 'FACEBOOK'];
  var CREATORS = {
    'FB NEW CREATE': ['Italy New Create', 'Italy New D', 'Italy New FB S2', 'Italy New FB S3',
      'Ethiopia New Create', 'Germany FB New Create', 'Cambodia New FB'],
    'FACEBOOK': ['Italy Top', 'Italy S1', 'Italy FB', 'Italy HE', 'Ethiopia FB', 'Cambodia FB'],
  };

  var S = {
    devices: [], sessions: [], saved: [],
    pickedDev: {}, pickedAcc: {},
    running: false, status: 'idle', rows: [], log: [],
    service: 'FB NEW CREATE', country: 'Italy New Create',
    firstWait: 35, resendEvery: 40, maxWait: 150, maxResends: 3, maxOtp: 0, pacing: 4,
    reset: 'app', recover: true, fallback: true, creators: 1, leases: {}, codes: [],
    otpOnly: false, burst: 2, burstGap: 2, tailWait: 8, rotateEvery: 0,
  };

  function $(id) { return document.getElementById(id); }
  function api(url, opts) {
    return fetch(url, opts).then(function (r) { return r.json().catch(function () { return {}; }); });
  }
  function opt(list, sel) {
    return (list || []).map(function (v) {
      return '<option value="' + esc(v) + '"' + (v === sel ? ' selected' : '') + '>' + esc(v) + '</option>';
    }).join('');
  }
  function num(id, v, lo, hi) {
    var el = $(id), n = el ? parseInt(el.value, 10) : v;
    if (isNaN(n)) n = v;
    return Math.max(lo, Math.min(hi, n));
  }
  function picked(map) { return Object.keys(map).filter(function (k) { return map[k]; }); }
  function capHint() {
    return '≤ <b id="otp4-devcount">' + capNow() + '</b> slots — ' +
      picked(S.pickedDev).length + ' emulator(s) × ' + picked(S.pickedAcc).length + ' session(s)';
  }

  // refresh the cap + hint in place (a full re-render would drop focus and detach checkboxes)
  function refreshCap() {
    var cap = capNow();
    var el = $('otp4-creators');
    if (el) {
      el.max = cap;
      if ((parseInt(el.value, 10) || 1) > cap) { el.value = cap; S.creators = cap; }
    }
    var dc = $('otp4-devcount'); if (dc) dc.textContent = String(cap);
    var hint = $('otp4-caphint');
    if (hint) hint.innerHTML = '≤ <b id="otp4-devcount">' + cap + '</b> slots — ' +
      picked(S.pickedDev).length + ' emulator(s) × ' + picked(S.pickedAcc).length + ' session(s)';
  }

  // a creator needs one emulator AND one TG session: the cap is the smaller of the two
  function capNow() {
    var d = picked(S.pickedDev).length || 0;
    var a = picked(S.pickedAcc).length || 0;
    return Math.max(1, Math.min(d || S.devices.length, a || S.sessions.length));
  }
  function when(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  function copy(text, label) {
    if (!text) return;
    if (navigator.clipboard) navigator.clipboard.writeText(text);
    toast(label || 'copied');
  }

  // label on one line, explanation on the next — the inline hints were unreadable
  function field(label, hint, inner) {
    return '<div class="creator-field"><label>' + esc(label) + '</label>' + inner +
      (hint ? '<div style="font-size:.7rem;color:var(--text-dim);margin-top:2px;">' + hint + '</div>' : '') +
      '</div>';
  }

  function statePill(state) {
    if (state === 'verified') return '<span class="badge-pill bg-emerald" title="graph + web both answer 200">Verified</span>';
    if (state === 'checkpoint') return '<span class="badge-pill" style="background:rgba(245,158,11,.15);color:#fbbf24;" title="Selfie checkpoint — not clearable">Checkpoint</span>';
    if (state === 'confirm') return '<span class="badge-pill" style="background:rgba(56,189,248,.15);color:#38bdf8;" title="Needs the SMS confirmation code">Confirm</span>';
    return '<span class="badge-pill bg-muted" title="Session captured, not verified yet">Unverified</span>';
  }

  // ---------------------------------------------------------------- tables
  function sortedAccounts() {
    var rows = (S.saved || []).slice();
    var k = sort.key;
    rows.sort(function (a, b) {
      var av = k === 'created' ? (a.created_at || 0) : String(a[k] || '').toLowerCase();
      var bv = k === 'created' ? (b.created_at || 0) : String(b[k] || '').toLowerCase();
      if (av < bv) return sort.dir;
      if (av > bv) return -sort.dir;
      return 0;
    });
    return rows;
  }

  function accountsHtml() {
    var all = sortedAccounts();
    if (!all.length) {
      return '<tr><td colspan="9"><div class="insta-empty-state">' +
        '<i class="fa-solid fa-user-shield" style="font-size:1.6rem;opacity:.5;"></i>' +
        '<div>No accounts yet — a row lands here the moment a number reaches the code screen ' +
        'and the app session is exported.</div></div></td></tr>';
    }
    var start = (page - 1) * perPage;
    var slice = all.slice(start, start + perPage);
    return slice.map(function (a, i) {
      var ckHtml = (a.cookies || []).length
        ? a.cookies.map(function (c) {
            return '<span class="badge-pill bg-muted" style="font-size:.64rem;padding:1px 6px;margin-right:3px;">' + esc(c) + '</span>';
          }).join('')
        : '<span style="color:var(--text-muted)">—</span>';
      var pw = a.password || '';
      var line = [a.uid, a.phone, pw, a.cookie_header].filter(Boolean).join('|');
      return '<tr>' +
        '<td style="color:var(--text-muted);font-variant-numeric:tabular-nums;">' + (start + i + 1) + '</td>' +
        '<td class="mono"><span>' + esc(a.uid) + '</span>' +
          '<button type="button" class="btn btn-secondary btn-sm" data-copy="' + esc(a.uid) + '" title="Copy uid" style="padding:.15rem .45rem;"><i class="fa-solid fa-copy"></i></button></td>' +
        '<td>' + esc(a.name || '—') + '</td>' +
        '<td class="mono"><span>' + esc(a.phone) + '</span>' +
          '<button type="button" class="btn btn-secondary btn-sm" data-copynum="' + esc(a.uid) + '" title="Copy number" style="padding:.15rem .45rem;"><i class="fa-solid fa-copy"></i></button></td>' +
        '<td class="mono"><span>' + esc(pw || '—') + '</span>' +
          (pw ? '<button type="button" class="btn btn-secondary btn-sm" data-copypw="' + esc(a.uid) + '" title="Copy password" style="padding:.15rem .45rem;"><i class="fa-solid fa-copy"></i></button>' : '') + '</td>' +
        '<td title="' + esc(a.cookie_header) + '">' + ckHtml +
          (a.cookie_header ? '<button type="button" class="btn btn-secondary btn-sm" data-copyck="' + esc(a.uid) + '" title="Copy cookie header" style="padding:.15rem .45rem;"><i class="fa-solid fa-cookie"></i></button>' : '') +
          '<button type="button" class="btn btn-secondary btn-sm" data-copyline="' + esc(a.uid) + '" title="Copy one line: uid|number|password|cookies" style="padding:.15rem .45rem;"><i class="fa-solid fa-list"></i></button></td>' +
        '<td>' + statePill(a.state) + '</td>' +
        '<td style="color:var(--text-muted);font-size:.78rem;white-space:nowrap;">' + when(a.created_at) + '</td>' +
        '<td><div class="metainsta-actions">' +
          '<button type="button" class="btn btn-secondary btn-sm" data-open="' + esc(a.uid) + '" title="Open this session in a browser"><i class="fa-solid fa-up-right-from-square"></i></button>' +
        '</div></td>' +
      '</tr>';
    }).join('');
  }

  function leasesHtml() {
    var rows = Object.keys(S.leases || {}).map(function (k) { return S.leases[k]; });
    if (!rows.length) {
      return '<tr><td colspan="5"><div class="insta-empty-state">' +
        '<i class="fa-solid fa-lock-open" style="font-size:1.4rem;opacity:.5;"></i>' +
        '<div>No number is locked right now.</div></div></td></tr>';
    }
    var now = Date.now() / 1000;
    return rows.map(function (l) {
      var age = Math.max(0, now - (l.since || now));
      var st = l.state === 'working' ? 'working' : (l.state || 'assigned');
      var pill = st === 'working'
        ? '<span class="badge-pill" style="background:rgba(56,189,248,.15);color:#38bdf8;">working</span>'
        : '<span class="badge-pill bg-muted">' + esc(st) + '</span>';
      return '<tr>' +
        '<td class="mono">' + esc(l.device || '') + '</td>' +
        '<td class="mono">' + esc(l.number || '') + '</td>' +
        '<td>' + esc(l.session || '') + '</td>' +
        '<td>' + pill + '</td>' +
        '<td style="color:var(--text-muted);">' + (age > 90 ? Math.round(age / 60) + ' min' : Math.round(age) + ' s') + '</td>' +
      '</tr>';
    }).join('');
  }

  function codesHtml() {
    var rows = (S.codes || []).slice().reverse();
    if (!rows.length) {
      return '<tr><td colspan="5"><div class="insta-empty-state">' +
        '<i class="fa-solid fa-key" style="font-size:1.5rem;opacity:.5;"></i>' +
        '<div>No codes yet — OTP-only mode stores number + code here the moment the bot delivers it.</div>' +
        '</div></td></tr>';
    }
    return rows.map(function (c) {
      return '<tr>' +
        '<td class="mono"><span>' + esc(c.number) + '</span>' +
          '<button type="button" class="btn btn-secondary btn-sm" data-copynum2="' + esc(c.number) + '" style="padding:.15rem .45rem;" title="Copy number"><i class="fa-solid fa-copy"></i></button></td>' +
        '<td class="mono"><span style="color:#4ade80;font-weight:600;">' + esc(c.otp) + '</span>' +
          '<button type="button" class="btn btn-secondary btn-sm" data-copyotp="' + esc(c.otp) + '" style="padding:.15rem .45rem;" title="Copy code"><i class="fa-solid fa-copy"></i></button></td>' +
        '<td>' + esc(c.session || '') + '</td>' +
        '<td class="mono">' + esc(c.device || '') + '</td>' +
        '<td style="color:var(--text-muted);font-size:.78rem;white-space:nowrap;">' + when(c.ts) + '</td>' +
      '</tr>';
    }).join('');
  }

  function numbersHtml() {
    if (!S.rows.length) {
      return '<tr><td colspan="7"><div class="insta-empty-state">' +
        '<i class="fa-solid fa-list-ol" style="font-size:1.6rem;opacity:.5;"></i>' +
        '<div>Nothing tried yet in this run.</div></div></td></tr>';
    }
    return S.rows.slice().reverse().map(function (r, i) {
      var pill = r.status === 'account'
        ? '<span class="badge-pill bg-emerald">account</span>'
        : (r.status === 'ok'
          ? '<span class="badge-pill" style="background:rgba(56,189,248,.15);color:#38bdf8;">otp</span>'
          : (r.status === 'otp-timeout'
            ? '<span class="badge-pill" style="background:rgba(245,158,11,.15);color:#fbbf24;">timeout</span>'
            : '<span class="badge-pill bg-muted">' + esc(r.status || '—') + '</span>'));
      return '<tr>' +
        '<td style="color:var(--text-muted);font-variant-numeric:tabular-nums;">' + (S.rows.length - i) + '</td>' +
        '<td class="mono">' + esc(r.phone || '') + '</td>' +
        '<td class="mono">' + (r.otp ? '<span style="color:#4ade80;">' + esc(r.otp) + '</span>' : '—') + '</td>' +
        '<td class="mono">' + esc(r.uid || '—') + '</td>' +
        '<td>' + esc(r.state || '—') + '</td>' +
        '<td>' + pill + '</td>' +
        '<td style="color:var(--text-muted);font-size:.78rem;white-space:nowrap;">' + when(r.ts) + '</td>' +
      '</tr>';
    }).join('');
  }

  function paginationHtml() {
    var total = (S.saved || []).length;
    var pages = Math.max(1, Math.ceil(total / perPage));
    if (page > pages) page = pages;
    var from = total ? (page - 1) * perPage + 1 : 0;
    var to = Math.min(total, page * perPage);
    var btns = '';
    for (var p = 1; p <= pages; p++) {
      if (pages > 9 && p > 3 && p < pages - 2 && Math.abs(p - page) > 1) { if (p === 4) btns += '<span style="opacity:.5;">…</span>'; continue; }
      btns += '<button type="button" class="btn btn-secondary btn-sm" data-page="' + p + '"' +
        (p === page ? ' style="border-color:var(--accent-green);color:#4ade80;"' : '') + '>' + p + '</button>';
    }
    return '<div class="metainsta-pagination">' +
      '<span>Showing ' + from + '–' + to + ' of ' + total + '</span>' +
      '<div class="metainsta-page-btns">' + btns + '</div></div>';
  }

  function render() {
    if (!root) return;
    var devBoxes = S.devices.map(function (d) {
      var id = 'otp4-dev-' + d.serial.replace(/[^\w]/g, '_');
      return '<label class="creator-check" style="display:flex;gap:8px;align-items:center;margin:3px 0">' +
        '<input type="checkbox" id="' + id + '" data-serial="' + esc(d.serial) + '"' +
        (S.pickedDev[d.serial] ? ' checked' : '') + '><span class="mono">' + esc(d.serial) + '</span>' +
        '<span style="color:var(--text-dim);font-size:.78rem;">' + esc(d.model) + '</span></label>';
    }).join('') || '<div style="color:var(--text-dim)">no adb devices</div>';

    var sesBoxes = S.sessions.map(function (a) {
      var id = 'otp4-acc-' + a.id.replace(/[^\w]/g, '_');
      return '<label class="creator-check" style="display:flex;gap:8px;align-items:center;margin:3px 0">' +
        '<input type="checkbox" id="' + id + '" data-acc="' + esc(a.id) + '"' +
        (S.pickedAcc[a.id] !== false ? ' checked' : '') + '><span>' + esc(a.name || a.id) + '</span></label>';
    }).join('') || '<div style="color:var(--text-dim)">no tg sessions</div>';

    root.innerHTML =
      '<div class="page-title-row">' +
        '<div><h2 class="page-title" style="margin:0;display:flex;align-items:center;gap:.5rem;">' +
          '<i class="fa-solid fa-mobile-screen-button" style="color:#4ade80;"></i> OTP Lab v4</h2>' +
          '<div style="color:var(--text-dim);font-size:.82rem;margin-top:.2rem;">' +
          'TG bot number → Facebook Lite on the emulator → Forgot password → SMS → OTP → cookies. ' +
          '<b>Start clears the previous run.</b></div></div>' +
        '<div class="page-title-actions">' +
          '<span class="badge-pill ' + (S.running ? 'bg-emerald' : 'bg-muted') + '">' + (S.running ? 'RUNNING' : 'IDLE') + '</span>' +
          '<button id="otp4-saved-csv" class="btn btn-secondary" type="button"><i class="fa-solid fa-download"></i> CSV</button>' +
          '<button id="otp4-start" class="btn btn-primary" type="button" style="' + (S.running ? 'display:none' : '') + '"><i class="fa-solid fa-play"></i> Start</button>' +
          '<button id="otp4-stop" class="btn btn-danger" type="button" style="' + (S.running ? '' : 'display:none') + '"><i class="fa-solid fa-stop"></i> Stop</button>' +
        '</div>' +
      '</div>' +

      '<div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:1rem">' +
        statCard('NUMBERS', 'otp4-kpi-tried', 'tried this run', '#a5b4fc') +
        statCard('SMS CODES', 'otp4-kpi-ok', 'OTP captured', '#38bdf8') +
        statCard('ACCOUNTS', 'otp4-kpi-acct', 'with cookies', '#4ade80') +
        statCard('ENGINE', 'otp4-kpi-status', 'idle', '#f59e0b') +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .6rem;"><i class="fa-solid fa-diagram-project" style="color:#4ade80;"></i> Pipeline</h3>' +
        '<div style="color:var(--text-dim);font-size:.82rem;line-height:1.75;">' +
          'pm clear → <b>Forgot password?</b> → number → Continue → <b>confirmable / send-code</b> → SMS radio → ' +
          'code screen → resend every N s → OTP from the bot → <b>Recover</b> (code → password → land in app) → ' +
          'export <code class="mono">uid · access_token · c_user/xs/datr · uuid</code>. ' +
          'no-account → signup fallback; sms-spent / captcha / checkpoint are recorded and skipped.' +
        '</div></div>' +

      '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .8rem;"><i class="fa-solid fa-sliders" style="color:#4ade80;"></i> Settings</h3>' +
        '<div style="display:flex;gap:1.2rem;flex-wrap:wrap;align-items:flex-end;margin-bottom:1rem;' +
          'padding-bottom:.9rem;border-bottom:1px solid var(--border-color);">' +
          field('Mode',
            'OTP only: forgot → number → code screen → 4 resend taps → store number+OTP. No signup, no recovery.',
            '<select id="otp4-mode" class="form-control">' +
              '<option value="otp"' + (S.otpOnly ? ' selected' : '') + '>OTP only — numbers + codes</option>' +
              '<option value="full"' + (!S.otpOnly ? ' selected' : '') + '>Full — recover accounts (cookies)</option>' +
            '</select>') +
          field('Burst taps', 'FB blocks SMS after ~2 taps — keep it low',
            '<input id="otp4-burst" class="form-control" type="number" min="0" max="8" value="' + S.burst + '">') +
          field('Burst gap (s)', 'between taps',
            '<input id="otp4-burstgap" class="form-control" type="number" min="1" max="60" value="' + S.burstGap + '">') +
          field('Rotate identity', '0 = never · new ANDROID_ID + fresh app/GAID every N numbers',
            '<input id="otp4-rotate" class="form-control" type="number" min="0" max="200" value="' + S.rotateEvery + '">') +
          field('Tail wait (s)', 'silent wait after the burst',
            '<input id="otp4-tail" class="form-control" type="number" min="5" max="300" value="' + S.tailWait + '">') +
        '</div>' +
        '<div class="creator-grid" style="align-items:flex-start;">' +
          '<div style="flex:1;min-width:240px;"><div class="creator-field"><label>Emulators</label>' +
            '<div style="font-size:.7rem;color:var(--text-dim);margin-bottom:4px;">one worker per device — never two on one slot</div></div>' +
            devBoxes + '</div>' +
          '<div style="flex:1;min-width:240px;"><div class="creator-field"><label>TG sessions</label>' +
            '<div style="font-size:.7rem;color:var(--text-dim);margin-bottom:4px;">one session per worker (SQLite lock)</div></div>' +
            sesBoxes + '</div>' +
        '</div>' +
        '<div style="display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;margin-top:14px">' +
          field('Creators', '<span id="otp4-caphint">' + capHint() + '</span>',
            '<input id="otp4-creators" class="form-control" type="number" min="1" max="' + capNow() +
              '" value="' + Math.min(S.creators, capNow()) + '">') +
          field('Service', '', '<select id="otp4-service" class="form-control">' + opt(SERVICES, S.service) + '</select>') +
          field('Country', '', '<select id="otp4-creator" class="form-control">' + opt(CREATORS[S.service] || [], S.country) + '</select>') +
          field('Max OTP', '0 = until stopped',
            '<input id="otp4-maxotp" class="form-control" type="number" min="0" max="500" value="' + S.maxOtp + '">') +
          field('Reset between numbers', 'a logged-in app has no Forgot-password entry',
            '<select id="otp4-reset" class="form-control">' +
              '<option value="app"' + (S.reset === 'app' ? ' selected' : '') + '>app data (pm clear)</option>' +
              '<option value="device"' + (S.reset === 'device' ? ' selected' : '') + '>app + Via</option>' +
              '<option value="none"' + (S.reset === 'none' ? ' selected' : '') + '>none</option></select>') +
          field('Pacing (s)', 'gap before the next number',
            '<input id="otp4-pacing" class="form-control" type="number" min="0" max="60" value="' + S.pacing + '">') +
        '</div>' +
        '<div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:12px">' +
          field('First wait (s)', 'how long before the first resend',
            '<input id="otp4-first" class="form-control" type="number" min="5" max="120" value="' + S.firstWait + '">') +
          field('Resend every (s)', '“Didn\u2019t get a code?” cadence',
            '<input id="otp4-resend" class="form-control" type="number" min="5" max="180" value="' + S.resendEvery + '">') +
          field('Max wait (s)', 'hard cap per number',
            '<input id="otp4-maxwait" class="form-control" type="number" min="20" max="600" value="' + S.maxWait + '">') +
          field('Max resends', '', '<input id="otp4-maxres" class="form-control" type="number" min="0" max="8" value="' + S.maxResends + '">') +
        '</div>' +
        '<div style="display:flex;gap:1.4rem;flex-wrap:wrap;margin-top:12px;">' +
          '<label class="creator-check" style="display:flex;gap:8px;align-items:center">' +
            '<input type="checkbox" id="otp4-recover"' + (S.recover ? ' checked' : '') + '>' +
            '<span>Recover after OTP <span style="color:var(--text-dim)">— enter the code, set a password, export the cookies</span></span></label>' +
          '<label class="creator-check" style="display:flex;gap:8px;align-items:center">' +
            '<input type="checkbox" id="otp4-fallback"' + (S.fallback ? ' checked' : '') + '>' +
            '<span>Signup fallback <span style="color:var(--text-dim)">— unknown number → CREATE NEW ACCOUNT</span></span></label>' +
        '</div>' +
      '</div>' +

      // ---- OTP-only store
      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;align-items:center;gap:.6rem;margin-bottom:.7rem;flex-wrap:wrap;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-key" style="color:#a5b4fc;"></i> Captured OTPs</h3>' +
          '<span class="badge-pill bg-muted" id="otp4-code-count">0</span>' +
          '<span style="color:var(--text-dim);font-size:.76rem;">OTP-only mode: number + code, nothing else is attempted</span>' +
          '<button id="otp4-codes-csv" class="btn btn-secondary btn-sm" type="button" style="margin-left:auto;"><i class="fa-solid fa-download"></i> CSV</button>' +
        '</div>' +
        '<div class="table-wrap" style="max-height:320px;">' +
          '<table class="metainsta-table"><thead><tr>' +
            '<th>Number</th><th>OTP</th><th>Session</th><th>Device</th><th>Time</th>' +
          '</tr></thead><tbody id="otp4-codes">' + codesHtml() + '</tbody></table>' +
        '</div>' +
      '</div>' +

      // ---- number leases: what is in flight right now
      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;align-items:center;gap:.6rem;margin-bottom:.7rem;flex-wrap:wrap;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-lock" style="color:#fbbf24;"></i> Locked numbers</h3>' +
          '<span class="badge-pill bg-muted" id="otp4-lease-count">0</span>' +
          '<span style="color:var(--text-dim);font-size:.76rem;">a number stays locked until its OTP is resolved — ' +
          'swapping it early means the code arrives at the bot for a number nobody is watching</span>' +
        '</div>' +
        '<div class="table-wrap" style="max-height:220px;">' +
          '<table class="metainsta-table"><thead><tr>' +
            '<th>Device</th><th>Number</th><th>Session</th><th>State</th><th>Age</th>' +
          '</tr></thead><tbody id="otp4-leases">' + leasesHtml() + '</tbody></table>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;align-items:center;gap:.6rem;margin-bottom:.7rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-user-shield" style="color:#4ade80;"></i> Accounts with cookies</h3>' +
          '<span class="badge-pill bg-muted">' + S.saved.length + '</span>' +
          '<span class="badge-pill bg-emerald">' + S.saved.filter(function (a) { return a.state === 'verified'; }).length + ' verified</span>' +
          '<button id="otp4-refresh" class="btn btn-secondary btn-sm" type="button" style="margin-left:auto;"><i class="fa-solid fa-rotate"></i> Refresh</button>' +
        '</div>' +
        '<div class="table-wrap">' +
          '<table class="metainsta-table">' +
            '<thead><tr>' +
              '<th data-sort="created" style="cursor:pointer;user-select:none;">#</th>' +
              '<th data-sort="uid" style="cursor:pointer;user-select:none;">UID</th>' +
              '<th data-sort="name" style="cursor:pointer;user-select:none;">Name</th>' +
              '<th data-sort="phone" style="cursor:pointer;user-select:none;">Number</th>' +
              '<th>Password</th>' +
              '<th>Cookies</th>' +
              '<th>Health</th>' +
              '<th data-sort="created" style="cursor:pointer;user-select:none;">Created</th>' +
              '<th style="text-align:right;">Actions</th>' +
            '</tr></thead>' +
            '<tbody id="otp4-accounts">' + accountsHtml() + '</tbody>' +
          '</table>' +
        '</div>' + paginationHtml() +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div style="display:flex;align-items:center;gap:.6rem;margin-bottom:.7rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-list-ol"></i> Numbers</h3>' +
          '<span class="badge-pill bg-muted">' + S.rows.length + '</span>' +
          '<div style="margin-left:auto;display:flex;gap:.4rem;">' +
            '<button id="otp4-csv" class="btn btn-secondary btn-sm" type="button"><i class="fa-solid fa-download"></i> CSV</button>' +
            '<button id="otp4-clear" class="btn btn-secondary btn-sm" type="button"><i class="fa-solid fa-broom"></i> Clear</button>' +
          '</div>' +
        '</div>' +
        '<div class="table-wrap">' +
          '<table class="metainsta-table">' +
            '<thead><tr><th>#</th><th>Number</th><th>OTP</th><th>UID</th><th>State</th><th>Status</th><th>Time</th></tr></thead>' +
            '<tbody id="otp4-rows">' + numbersHtml() + '</tbody>' +
          '</table></div>' +
        '<div style="color:var(--text-dim);font-size:.76rem;margin-top:.5rem;">Start also clears the previous run.</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .6rem;"><i class="fa-solid fa-terminal"></i> Live log</h3>' +
        '<div class="log-container" id="otp4-log" style="max-height:240px;overflow:auto;font-family:var(--font-mono);font-size:.76rem;"></div>' +
      '</div>';

    wire();
    paint();
  }

  function paint() {
    var t = $('otp4-kpi-tried'); if (t) t.textContent = String(S.rows.length);
    var o = $('otp4-kpi-ok'); if (o) o.textContent = String(S.rows.filter(function (r) { return r.status === 'ok' || r.status === 'account'; }).length);
    var a = $('otp4-kpi-acct'); if (a) a.textContent = String(S.saved.length);
    var e = $('otp4-kpi-status'); if (e) e.textContent = S.running ? 'running' : (S.status || 'idle');
    var log = $('otp4-log');
    if (log) {
      log.innerHTML = (S.log || []).slice(-150).map(function (l) { return '<div>' + esc(l) + '</div>'; }).join('');
      log.scrollTop = log.scrollHeight;
    }
    var tb = $('otp4-rows'); if (tb) tb.innerHTML = numbersHtml();
    var lb = $('otp4-leases'); if (lb) lb.innerHTML = leasesHtml();
    var cb = $('otp4-codes'); if (cb) cb.innerHTML = codesHtml();
    var cc = $('otp4-code-count'); if (cc) cc.textContent = String((S.codes || []).length);
    var lc = $('otp4-lease-count'); if (lc) lc.textContent = String(Object.keys(S.leases || {}).length);
    var acc = $('otp4-accounts'); if (acc) acc.innerHTML = accountsHtml();
    var pag = root && root.querySelector('.metainsta-pagination');
    if (pag) pag.outerHTML = paginationHtml();
    wireRowButtons();
  }

  function wireRowButtons() {
    if (!root) return;
    var find = function (uid) { return (S.saved || []).filter(function (x) { return x.uid === uid; })[0] || {}; };
    root.querySelectorAll('[data-copy]').forEach(function (b) {
      b.onclick = function () { copy(b.getAttribute('data-copy'), 'uid copied'); };
    });
    root.querySelectorAll('[data-copynum]').forEach(function (b) {
      b.onclick = function () { copy(find(b.getAttribute('data-copynum')).phone, 'number copied'); };
    });
    root.querySelectorAll('[data-copypw]').forEach(function (b) {
      b.onclick = function () { copy(find(b.getAttribute('data-copypw')).password, 'password copied'); };
    });
    root.querySelectorAll('[data-copyck]').forEach(function (b) {
      b.onclick = function () { copy(find(b.getAttribute('data-copyck')).cookie_header, 'cookie header copied'); };
    });
    root.querySelectorAll('[data-copyline]').forEach(function (b) {
      b.onclick = function () {
        var a = find(b.getAttribute('data-copyline'));
        copy([a.uid, a.phone, a.password, a.cookie_header].filter(Boolean).join('|'), 'line copied');
      };
    });
    root.querySelectorAll('[data-copyotp]').forEach(function (b) {
      b.onclick = function () { copy(b.getAttribute('data-copyotp'), 'OTP copied'); };
    });
    root.querySelectorAll('[data-copynum2]').forEach(function (b) {
      b.onclick = function () { copy(b.getAttribute('data-copynum2'), 'number copied'); };
    });
    root.querySelectorAll('[data-open]').forEach(function (b) {
      b.onclick = function () {
        var uid = b.getAttribute('data-open');
        api('/api/otp4/open', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ uid: uid }) }).then(function (d) {
          toast(d && d.launched ? 'opening ' + uid + ' in a browser' : ('open failed: ' + (d && d.error)));
        });
      };
    });
    root.querySelectorAll('[data-page]').forEach(function (b) {
      b.onclick = function () { page = parseInt(b.getAttribute('data-page'), 10) || 1; paint(); };
    });
    root.querySelectorAll('th[data-sort]').forEach(function (th) {
      th.onclick = function () {
        var k = th.getAttribute('data-sort');
        if (sort.key === k) sort.dir = -sort.dir; else { sort.key = k; sort.dir = k === 'created' ? -1 : 1; }
        paint();
      };
    });
  }

  function wire() {
    var start = $('otp4-start');
    if (start) start.onclick = function () {
      var devices = picked(S.pickedDev), accounts = picked(S.pickedAcc);
      if (!devices.length) { toast('Pick at least one emulator'); return; }
      start.disabled = true;
      api('/api/otp4/start', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          devices: devices, accounts: accounts,
          service: ($('otp4-service') || {}).value || S.service,
          country: ($('otp4-creator') || {}).value || S.country,
          firstWait: num('otp4-first', S.firstWait, 5, 120),
          resendEvery: num('otp4-resend', S.resendEvery, 5, 180),
          maxWait: num('otp4-maxwait', S.maxWait, 20, 600),
          maxResends: num('otp4-maxres', S.maxResends, 0, 8),
          maxOtp: num('otp4-maxotp', S.maxOtp, 0, 500),
          pacing: num('otp4-pacing', S.pacing, 0, 60),
          reset: ($('otp4-reset') || {}).value || S.reset,
          creators: num('otp4-creators', S.creators, 1, capNow()),
          otpOnly: S.otpOnly,
          burst: num('otp4-burst', S.burst, 0, 8),
          burstGap: num('otp4-burstgap', S.burstGap, 1, 60),
          tailWait: num('otp4-tail', S.tailWait, 5, 300),
          rotateEvery: num('otp4-rotate', S.rotateEvery, 0, 200),
          recover: $('otp4-recover') ? $('otp4-recover').checked : true,
          fallback: ($('otp4-fallback') && $('otp4-fallback').checked) ? 'signup' : 'none',
        }),
      }).then(function (d) {
        start.disabled = false;
        if (d && d.error) toast(d.error);
        else { S.rows = []; S.log = []; pollOnce(); }
      });
    };

    var stop = $('otp4-stop');
    if (stop) stop.onclick = function () {
      stop.disabled = true;
      api('/api/otp4/stop', { method: 'POST' }).then(function () { stop.disabled = false; pollOnce(); });
    };

    var csv = $('otp4-csv'); if (csv) csv.onclick = function () { window.location.href = '/api/otp4/csv'; };
    var scsv = $('otp4-saved-csv'); if (scsv) scsv.onclick = function () { window.location.href = '/api/otp4/saved/csv'; };
    var ccsv = $('otp4-codes-csv'); if (ccsv) ccsv.onclick = function () { window.location.href = '/api/otp4/codes/csv'; };
    var refresh = $('otp4-refresh'); if (refresh) refresh.onclick = function () { pollOnce(); toast('refreshed'); };
    var clr = $('otp4-clear'); if (clr) clr.onclick = function () {
      api('/api/otp4/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ what: 'both' }) }).then(function () { S.rows = []; paint(); pollOnce(); });
    };

    var mode = $('otp4-mode');
    if (mode) mode.onchange = function () {
      S.otpOnly = mode.value === 'otp';
      var rec = $('otp4-recover'), fb = $('otp4-fallback');
      if (rec) { rec.checked = S.otpOnly ? false : rec.checked; rec.disabled = S.otpOnly; }
      if (fb) { fb.checked = S.otpOnly ? false : fb.checked; fb.disabled = S.otpOnly; }
      var b = $('otp4-burst'), bg = $('otp4-burstgap'), tw = $('otp4-tail');
      [b, bg, tw].forEach(function (el) { if (el) el.disabled = !S.otpOnly; });
    };

    var cr = $('otp4-creators');
    if (cr) cr.onchange = function () {
      var cap = capNow();
      S.creators = Math.max(1, Math.min(parseInt(cr.value, 10) || 1, cap));
      cr.value = S.creators;
      // creators drive the selection: first N emulators and first N sessions
      var devs = S.devices.map(function (d) { return d.serial; });
      var sess = S.sessions.map(function (a) { return a.id; });
      Object.keys(S.pickedDev).forEach(function (k) { S.pickedDev[k] = false; });
      Object.keys(S.pickedAcc).forEach(function (k) { S.pickedAcc[k] = false; });
      devs.slice(0, S.creators).forEach(function (k) { S.pickedDev[k] = true; });
      sess.slice(0, S.creators).forEach(function (k) { S.pickedAcc[k] = true; });
      root.querySelectorAll('[data-serial]').forEach(function (el2) {
        el2.checked = !!S.pickedDev[el2.getAttribute('data-serial')];
      });
      root.querySelectorAll('[data-acc]').forEach(function (el2) {
        el2.checked = S.pickedAcc[el2.getAttribute('data-acc')] !== false;
      });
      refreshCap();
    };

    var svc = $('otp4-service');
    if (svc) svc.onchange = function () { S.service = svc.value; S.country = (CREATORS[S.service] || [])[0] || ''; render(); };

    root.querySelectorAll('[data-serial]').forEach(function (el) {
      el.onchange = function () {
        S.pickedDev[el.getAttribute('data-serial')] = el.checked;
        S.creators = Math.min(S.creators, capNow());
        refreshCap();
      };
    });
    root.querySelectorAll('[data-acc]').forEach(function (el) {
      el.onchange = function () {
        S.pickedAcc[el.getAttribute('data-acc')] = el.checked;
        S.creators = Math.min(S.creators, capNow());
        refreshCap();
      };
    });
    wireRowButtons();
  }

  function pollOnce() {
    api('/api/otp4/status').then(function (d) {
      if (!d) return;
      var was = S.running;
      S.running = !!d.running;
      S.status = d.status || 'idle';
      S.rows = d.rows || [];
      paint();
      if (was !== S.running) render();
    });
    api('/api/otp4/saved').then(function (d) {
      if (d && Array.isArray(d.accounts)) { S.saved = d.accounts; paint(); }
    });
    api('/api/otp4/leases').then(function (d) {
      if (d && d.leases) { S.leases = d.leases; paint(); }
    });
    api('/api/otp4/codes').then(function (d) {
      if (d && Array.isArray(d.codes)) { S.codes = d.codes; paint(); }
    });
  }

  function init() {
    root = $('otp4-root');
    if (!root) return;
    Promise.all([api('/api/otp4/devices'), api('/api/otp4/accounts'), api('/api/otp4/status'),
                 api('/api/otp4/saved'), api('/api/otp4/leases'), api('/api/otp4/codes')])
      .then(function (r) {
        S.devices = (r[0] && r[0].devices) || [];
        S.sessions = (r[1] && r[1].accounts) || [];
        S.devices.forEach(function (d, i) { if (S.pickedDev[d.serial] === undefined) S.pickedDev[d.serial] = i === 0; });
        S.sessions.forEach(function (a) { if (S.pickedAcc[a.id] === undefined) S.pickedAcc[a.id] = true; });
        if (r[2]) { S.running = !!r[2].running; S.status = r[2].status || 'idle'; S.rows = r[2].rows || []; }
        if (r[5] && Array.isArray(r[5].codes)) S.codes = r[5].codes;
        if (r[3] && Array.isArray(r[3].accounts)) S.saved = r[3].accounts;
        if (r[4] && r[4].leases) S.leases = r[4].leases;
        if (r[2] && r[2].otpOnly !== undefined) S.otpOnly = !!r[2].otpOnly;
        S.creators = Math.max(1, Math.min(S.creators || (r[2] && r[2].creators) || 1, capNow()));
        render();
        if (timer) clearInterval(timer);
        timer = setInterval(pollOnce, 2500);
      });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  window.addEventListener('nova:view-changed', function (e) {
    if (e && e.detail && e.detail.viewId === 'view-otp4') init();
  });
})();
