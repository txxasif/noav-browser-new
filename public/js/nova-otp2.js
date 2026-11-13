/* nova-otp2.js — "OTP Lab v2" panel (sidebar → TOOLS).
 *
 * Logical order: SOURCE → PRESSURE → STOP → EGRESS → OUTPUT.
 * TG bot numbers only (no Zenex). Layout follows the IG Creator v2 design language.
 * API: /api/otp2/*  (status, accounts, start, stop, results, csv)
 */
(function () {
  'use strict';

  var root = null, timer = null;
  var NP = window.NovaPoolPanel || {};
  var esc = NP.esc || function (s) { return String(s == null ? '' : s); };
  var toast = NP.toast || function (m) { console.log(m); };
  var statCard = NP.statCard || function (l, id, sub) {
    return '<div class="card-panel" style="padding:12px"><div style="font-size:.72rem;opacity:.7">' + l +
      '</div><div id="' + id + '" style="font-size:1.4rem;font-weight:700">—</div>' +
      '<div style="font-size:.72rem;opacity:.6">' + sub + '</div></div>';
  };

  // Two number sources. Both are the same Telegram flow (Get Number -> Service -> Country panel);
  // the labels differ, so the catalogue is per bot and swapped when the select changes.
  var BOTS = {
    az: {
      label: 'AzNumberBot — aznumber87_bot', menu: 'Get Number',
      services: ['FB NEW CREATE', 'FACEBOOK', 'INSTAGRAM', 'TIKTOK'],
      creators: {
        'FB NEW CREATE': ['Italy New Create', 'Italy New D', 'Italy New FB S2', 'Italy New FB S3', 'Ethiopia New Create', 'Germany FB New Create', 'Cambodia New FB'],
        'FACEBOOK': ['Italy Top', 'Italy S1', 'Italy FB', 'Italy HE', 'Ethiopia FB', 'Cambodia FB'],
        'INSTAGRAM': ['Italy IG'],
        'TIKTOK': ['Italy Tiktok']
      },
      note: 'OTP group -1003867639551 — masked 393XXX<last4> codes are matched by last 4 digits.'
    },
    otpreciver: {
      label: 'OTP Reciver — Otpreciversbot', menu: 'GET NUMBER',
      services: ['Instagram', 'Fb Forget', 'New Create', 'Whatsapp'],
      creators: { 'Instagram': ['Italy V1', 'Italy V2'], 'Fb Forget': ['Italy V1', 'Italy V2'], 'New Create': ['Italy V1', 'Italy V2'], 'Whatsapp': ['Italy V1', 'Italy V2'] },
      note: 'Gate: join Main Channel + Method Channel + Otp Group, then Verify (python scratch/otp_gate.py does all 6 accounts).'
    }
  };
  var SERVICES = BOTS.az.services;
  var CREATORS = BOTS.az.creators;
  try {
    var _b = localStorage.getItem('otp2.bot');
    if (_b && BOTS[_b]) { SERVICES = BOTS[_b].services; CREATORS = BOTS[_b].creators; }
  } catch (e) {}
  var PRESETS = {
    fast:     { workers: 6, firstWait: 5, resendEvery: 4, maxWait: 60, maxResends: 3, human: 'quit',  pacing: 3,  headless: true },
    balanced: { workers: 4, firstWait: 5, resendEvery: 4, maxWait: 75, maxResends: 3, human: 'solve', pacing: 3,  headless: false },
    safe:     { workers: 2, firstWait: 8, resendEvery: 5, maxWait: 90, maxResends: 4, human: 'solve', pacing: 8, headless: false },
  };

  var S = {
    accounts: [], picked: {}, running: false, rows: [], log: [], status: 'idle',
    bot: (function(){ try { return localStorage.getItem('otp2.bot') || 'az'; } catch(e){ return 'az'; } })(),
    service: 'FB NEW CREATE', creator: 'Italy New Create', src: 'bot', mode: 'get',
    service: 'FACEBOOK', creator: 'Italy Top', mode: 'get', count: 5, total: 0, src: 'bot', numbers: '', consume: false, preset: 'balanced', advanced: false,
    profileClass: 'mobile', device: '',
    workers: 4, firstWait: 5, resendEvery: 4, maxWait: 75, maxResends: 3,
    human: 'solve', pacing: 8, headless: false,
    maxOtp: 0, maxFails: 0, record: 'all',
    vpnProvider: 'off', vpn: 'IT',
  };

  function $(id) { return document.getElementById(id); }
  function api(path, opts) {
    return fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts || {}))
      .then(function (r) { return r.json().catch(function () { return {}; }); });
  }
  function opt(list, cur) {
    return (list || []).map(function (v) {
      return '<option value="' + esc(v) + '"' + (v === cur ? ' selected' : '') + '>' + esc(v) + '</option>';
    }).join('');
  }
  var TOUCHED = {};                      // keys the operator changed by hand
  function persist() {
    try {
      var keep = {};
      ['workers','headless','human','pacing','maxResends','firstWait','resendEvery','maxWait',
       'maxOtp','maxFails','record','vpnProvider','vpn','profileClass','device','preset'].forEach(function (k) {
        if (k in S) keep[k] = S[k];
      });
      keep.touched = TOUCHED;
      localStorage.setItem('otp2.state', JSON.stringify(keep));
    } catch (e) {}
  }
  function restore() {
    try {
      var raw = localStorage.getItem('otp2.state');
      if (!raw) return false;
      var d = JSON.parse(raw);
      Object.keys(d).forEach(function (k) {
        if (k === 'touched') { TOUCHED = d.touched || {}; return; }
        S[k] = d[k];
      });
      return true;
    } catch (e) { return false; }
  }
  function applyPreset(name, force) {
    var p = PRESETS[name];
    if (!p) return;
    S.preset = name;
    Object.keys(p).forEach(function (k) {
      if (!force && TOUCHED[k]) return;   // an explicit toggle (e.g. Headless off) must survive
      S[k] = p[k];
    });
    persist();
  }
  function selectedAccounts() {
    return Object.keys(S.picked).filter(function (k) { return S.picked[k] !== false; });
  }
  function impact() {
    var accs = Math.max(1, selectedAccounts().length);
    var pasted = (S.numbers || '').split(/[\s,]+/).filter(Boolean).length;
    var queued = (S.src === 'paste' && pasted) ? pasted : (S.total || S.workers * 3);
    var per = Math.ceil(queued / Math.max(1, S.workers));
    var avg = (S.maxWait * 0.7) + 12;               // miss-ish blend + nav overhead
    var mins = Math.round((per * avg) / 60 * 10) / 10;
    var otpLo = Math.round(queued * 0.30), otpHi = Math.round(queued * 0.60);
    var cost = (otpLo * 0.001).toFixed(3) + '–' + (otpHi * 0.001).toFixed(3);
    return { queued: queued, mins: mins, otpLo: otpLo, otpHi: otpHi, cost: cost };
  }

  function shell() {
    var imp = impact();
    var accs = S.accounts.map(function (a) {
      var on = S.picked[a.id] !== false;
      return '<label class="checkbox-item" style="display:flex;align-items:center;gap:.5rem;padding:.35rem .5rem;border:1px solid var(--border-color);border-radius:8px;background:var(--bg-card);">' +
        '<input type="checkbox" data-acc="' + esc(a.id) + '"' + (on ? ' checked' : '') + '>' +
        '<span style="font-weight:600">' + esc(a.id) + '</span>' +
        '<span style="opacity:.6;font-size:.75rem">' + esc(a.name) + ' · ' + esc(a.phone) + '</span></label>';
    }).join('') || '<div class="creator-option-hint">no tg_*.session found</div>';

    var tab = function (k, label, hint) {
      return '<button type="button" class="btn ' + (S.preset === k ? 'btn-primary' : 'btn-secondary') + ' btn-sm" data-preset="' + k + '" title="' + esc(hint) + '">' + label + '</button>';
    };

    return '' +
    '<div class="page-title-box" style="margin-bottom:1rem;">' +
      '<div class="page-title-row" style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;flex-wrap:wrap;">' +
        '<div>' +
          '<h2 style="margin:0;display:flex;align-items:center;gap:.5rem;">' +
            '<i class="fa-solid fa-key" style="color:#22d3ee;"></i> OTP Lab v2' +
            '<span class="nav-pill nav-pill--tool" style="background:rgba(34,211,238,.15);color:#67e8f9;">TG NUMBERS</span>' +
          '</h2>' +
          '<p style="margin:.35rem 0 0;">TG bot &rarr; number &rarr; Facebook recovery &rarr; <strong>OTP</strong>. ' +
            '<span style="opacity:.7">source → pressure → stop → egress → output</span></p>' +
        '</div>' +
        '<div class="creator-actions" style="display:flex;gap:.5rem;align-items:center;">' +
          '<span id="otp2-state" class="badge badge-pill ' + (S.running ? 'badge-active' : 'badge-inactive') + '">' + (S.running ? 'RUNNING' : 'IDLE') + '</span>' +
          '<button id="otp2-start" type="button" class="btn btn-primary" style="' + (S.running ? 'display:none;' : '') + '"><i class="fa-solid fa-play"></i> Start</button>' +
          '<button id="otp2-stop" type="button" class="btn btn-danger" style="' + (S.running ? '' : 'display:none;') + '"><i class="fa-solid fa-stop"></i> Stop</button>' +
        '</div>' +
      '</div>' +
    '</div>' +

    '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;">' +
      statCard('QUEUED', 'otp2-kpi-queued', 'numbers this run', '#22d3ee') +
      statCard('TRIED', 'otp2-kpi-tried', 'submitted so far', '#a5b4fc') +
      statCard('OTP GOT', 'otp2-kpi-ok', 'codes captured', '#4ade80') +
      statCard('ENGINE', 'otp2-kpi-status', 'idle', '#f59e0b') +
    '</div>' +

    /* ---------------- 1 · SOURCE ---------------- */
    '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
      '<div style="font-weight:700;margin-bottom:.6rem;"><span style="color:#22d3ee">1</span> · Where the numbers come from</div>' +
      '<div class="creator-grid">' +
        '<div class="creator-field creator-field--wide"><label>TG accounts <span class="creator-option-hint">all sessions share one panel each — gate cleared automatically</span></label>' +
          '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.4rem;">' + accs + '</div></div>' +
        '<div class="creator-field"><label>Number bot <span class="creator-option-hint">both bots supported</span></label>' +
          '<select id="otp2-bot" class="form-control">' +
            Object.keys(BOTS).map(function (k) {
              return '<option value="' + k + '"' + (S.bot === k ? ' selected' : '') + '>' + BOTS[k].label + '</option>';
            }).join('') +
          '</select></div>' +
        '<div class="creator-field creator-field--wide"><span class="creator-option-hint" id="otp2-bot-note">' +
          ((BOTS[S.bot] || BOTS.az).note) + '</span>' +
          '<div class="creator-option-hint" id="otp2-capacity" style="margin-top:.25rem;">' +
          'capacity: — sessions × — panel = — numbers (a panel is never rotated while a number is waiting for its OTP)</div></div>' +
        '<div class="creator-field"><label>Service</label>' +
          '<select id="otp2-service" class="form-control">' + opt(SERVICES, S.service) + '</select></div>' +
        '<div class="creator-field" id="otp2-totalbox"><label>Total numbers <span class="creator-option-hint">stop after N · 0 = keep running until stopped</span></label>' +
          '<input id="otp2-total" class="form-control" type="number" min="0" max="2000" value="' + S.total + '"></div>' +
      '</div>' +
      '<div class="creator-service-note" style="margin-top:.6rem;">' +
        '<i class="fa-solid fa-cube" style="color:#22d3ee;"></i> ' +
        'queued <strong>' + imp.queued + '</strong> numbers · est <strong>' + imp.mins + ' min</strong> · ' +
        'est OTP <strong>' + imp.otpLo + '–' + imp.otpHi + '</strong> (30–60%) · cost <strong>$' + imp.cost + '</strong>' +
      '</div>' +
    '</div>' +

    /* ---------------- 2 · RUN (essentials only) ---------------- */
    '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;gap:.5rem;">' +
        '<div style="font-weight:700;"><span style="color:#a5b4fc">2</span> · How to run</div>' +
        '<div style="display:flex;gap:.4rem;align-items:center;">' +
          '<span style="font-size:.72rem;color:var(--text-dim)">preset</span>' +
          tab('fast', 'Fast', 'more browsers, quit on human check') +
          tab('balanced', 'Balanced', 'default') + tab('safe', 'Safe', 'slower, keeps every number') +
        '</div>' +
      '</div>' +
      '<div class="creator-grid">' +
        '<div class="creator-field"><label>Creators <span class="creator-option-hint">parallel browsers · can be more than TG accounts</span></label>' +
          '<input id="otp2-workers" class="form-control" type="number" min="1" max="60" value="' + S.workers + '"></div>' +
        '<div class="creator-field"><label>On human check</label>' +
          '<select id="otp2-human" class="form-control">' +
            '<option value="solve"' + (S.human === 'solve' ? ' selected' : '') + '>Solve it (keep the number)</option>' +
            '<option value="quit"' + (S.human === 'quit' ? ' selected' : '') + '>Quit &amp; switch to the next number</option>' +
          '</select></div>' +
        '<div class="creator-field creator-field--switch"><label>Headless</label>' +
          '<label class="switch"><input type="checkbox" id="otp2-headless"' + (S.headless ? ' checked' : '') + '><span class="slider"></span></label></div>' +
        '<div class="creator-field"><label>VPN rotate <span class="creator-option-hint">on block · Italy</span></label>' +
          '<select id="otp2-vpn" class="form-control">' +
            '<option value="off"' + (S.vpnProvider === 'off' ? ' selected' : '') + '>Off</option>' +
            '<option value="nord"' + (S.vpnProvider === 'nord' ? ' selected' : '') + '>NordVPN — Italy (Milan/Palermo/Rome)</option>' +
            '<option value="proton"' + (S.vpnProvider === 'proton' ? ' selected' : '') + '>ProtonVPN — Italy (93 servers)</option>' +
          '</select></div>' +
      '</div>' +
    '</div>' +

    /* ---------------- ADVANCED (collapsed) ---------------- */
    '<details class="card-panel creator-panel" style="margin-top:1rem;padding:14px 16px;">' +
      '<summary style="cursor:pointer;font-weight:700;">Advanced <span style="font-weight:400;font-size:.75rem;color:var(--text-dim)">' +
        'timing · resends · stop rules · output</span></summary>' +
      '<div class="creator-grid" style="margin-top:.8rem;">' +
        '<div class="creator-field"><label>Pacing <span class="creator-option-hint">s between starts, per account</span></label>' +
          '<input id="otp2-pacing" class="form-control" type="number" min="0" max="60" value="' + S.pacing + '"></div>' +
        '<div class="creator-field"><label>Resends before quitting</label>' +
          '<select id="otp2-maxres" class="form-control">' +
            [0, 1, 2, 3, 4, 5].map(function (n) {
              return '<option value="' + n + '"' + (S.maxResends === n ? ' selected' : '') + '>' +
                (n === 0 ? 'no resend — first wait only' : n + '× then quit') + '</option>';
            }).join('') + '</select></div>' +
        '<div class="creator-field"><label>First wait (s)</label>' +
          '<input id="otp2-firstwait" class="form-control" type="number" min="1" max="30" value="' + S.firstWait + '"></div>' +
        '<div class="creator-field"><label>Between resends (s)</label>' +
          '<input id="otp2-every" class="form-control" type="number" step="0.5" min="0.5" max="10" value="' + S.resendEvery + '"></div>' +
        '<div class="creator-field"><label>Hard cap per number (s)</label>' +
          '<input id="otp2-maxwait" class="form-control" type="number" min="10" max="180" value="' + S.maxWait + '"></div>' +
        '<div class="creator-field"><label>Stop after N OTPs <span class="creator-option-hint">0 = no limit</span></label>' +
          '<input id="otp2-maxotp" class="form-control" type="number" min="0" max="500" value="' + S.maxOtp + '"></div>' +
        '<div class="creator-field"><label>Stop after N failures in a row</label>' +
          '<input id="otp2-maxfails" class="form-control" type="number" min="0" max="500" value="' + S.maxFails + '"></div>' +
        '<div class="creator-field"><label>Keep in results</label>' +
          '<select id="otp2-record" class="form-control">' +
            '<option value="all"' + (S.record === 'all' ? ' selected' : '') + '>Every attempt (audit)</option>' +
            '<option value="ok"' + (S.record === 'ok' ? ' selected' : '') + '>Only captured OTPs</option>' +
          '</select></div>' +
      '</div>' +
    '</details>' +

    /* ---------------- results + log ---------------- */
    '<div class="card-panel" style="margin-top:1rem;padding:14px 16px;">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
        '<div style="font-weight:700;">Results</div>' +
        '<div style="display:flex;gap:.4rem;">' +
          '<button class="btn btn-secondary btn-sm" id="otp2-copyres" type="button"><i class="fa-solid fa-copy"></i> Copy</button>' +
          '<button class="btn btn-secondary btn-sm" id="otp2-clearres" type="button"><i class="fa-solid fa-eraser"></i> Clear</button>' +
          '<a class="btn btn-secondary btn-sm" href="/api/otp2/csv" target="_blank"><i class="fa-solid fa-download"></i> CSV</a>' +
        '</div>' +
      '</div>' +
      '<div class="table-wrap"><table class="metainsta-table">' +
        '<thead><tr><th>number</th><th>otp</th><th>account</th><th>creator</th><th>status</th></tr></thead>' +
        '<tbody id="otp2-rows">' + rowsHtml() + '</tbody></table></div>' +
    '</div>' +

    '<div class="card-panel" style="margin-top:1rem;padding:14px 16px;">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
        '<div style="font-weight:700;">Log</div>' +
        '<div style="display:flex;gap:.4rem;">' +
          '<button class="btn btn-secondary btn-sm" id="otp2-copylog" type="button"><i class="fa-solid fa-copy"></i> Copy</button>' +
          '<button class="btn btn-secondary btn-sm" id="otp2-clearlog" type="button"><i class="fa-solid fa-eraser"></i> Clear</button>' +
        '</div>' +
      '</div>' +
      '<div class="log-container" id="otp2-log" style="height:260px;overflow:auto;font-family:ui-monospace,monospace;font-size:.78rem;">' +
        S.log.map(function (l) { return '<div>' + esc(l.t || '') + ' ' + esc(l.msg || l) + '</div>'; }).join('') +
      '</div>' +
    '</div>';
  }

  function rowsHtml() {
    if (!S.rows.length) {
      return '<tr><td colspan="5"><div class="insta-empty-state">' +
        '<i class="fa-solid fa-inbox" style="font-size:1.3rem;opacity:.5"></i>' +
        '<div>no runs yet — press Start</div></div></td></tr>';
    }
    return S.rows.slice(-120).reverse().map(function (r) {
      var ok = r.status === 'ok';
      var tone = ok ? 'bg-emerald' : (/timeout|fail|error/i.test(r.status) ? 'bg-rose' : 'bg-muted');
      return '<tr>' +
        '<td class="mono">' + esc(r.phone) + '</td>' +
        '<td class="mono" style="font-weight:700;color:' + (ok ? 'var(--accent-green)' : 'var(--text-dim)') + '">' +
          esc(r.otp || '—') + '</td>' +
        '<td>' + esc(r.account) + '</td>' +
        '<td style="opacity:.7">' + esc(r.creator || '') + '</td>' +
        '<td><span class="badge-pill ' + tone + '">' + esc(r.status) + '</span></td></tr>';
    }).join('');
  }

  function syncDeps() {
    // numbers always come from the selected bot ("get" mode) — nothing to gate any more
    var tb = $('otp2-totalbox');
    if (tb) tb.style.display = '';
  }

  function readForm() {
    var g = function (id) { var e = $(id); return e ? e.value : ''; };
    var c = function (id) { var e = $(id); return !!(e && e.checked); };
    if ($('otp2-bot')) S.bot = g('otp2-bot');
    if ($('otp2-service')) S.service = g('otp2-service');
    S.mode = 'get';
    S.count = 3;                                  // the bot hands its whole panel per click
    S.total = Math.max(0, parseInt(g('otp2-total'), 10) || 0);
    S.workers = parseInt(g('otp2-workers'), 10) || S.workers;
    S.pacing = parseFloat(g('otp2-pacing'));
    if (isNaN(S.pacing)) S.pacing = 8;
    S.maxResends = parseInt(g('otp2-maxres'), 10);
    if (isNaN(S.maxResends)) S.maxResends = 3;
    S.firstWait = parseFloat(g('otp2-firstwait')) || 5;
    S.resendEvery = parseFloat(g('otp2-every')) || 2;
    S.maxWait = parseFloat(g('otp2-maxwait')) || 25;
    S.human = g('otp2-human') || 'solve';
    S.headless = c('otp2-headless');
    if ($('otp2-headless')) TOUCHED.headless = true;
    S.src = 'bot';
    S.numbers = '';
    S.maxOtp = parseInt(g('otp2-maxotp'), 10) || 0;
    S.maxFails = parseInt(g('otp2-maxfails'), 10) || 0;
    S.record = g('otp2-record') || 'all';
    S.vpnProvider = g('otp2-vpn') || 'off';
  }

  function applyStats(d) {
    var sel = selectedAccounts().length;
    var set = function (id, v) { var e = $(id); if (e) e.textContent = v; };
    var imp = impact();
    set('otp2-kpi-queued', String(imp.queued));
    set('otp2-kpi-tried', String(d && d.tried != null ? d.tried : S.rows.length));
    set('otp2-kpi-ok', String(d && d.ok != null ? d.ok : S.rows.filter(function (r) { return r.status === 'ok'; }).length));
    set('otp2-kpi-status', S.running ? 'running' : ((d && d.status) || 'idle'));
    var st = $('otp2-state');
    if (st) {
      st.textContent = S.running ? 'RUNNING' : ((d && d.status === 'done') ? 'DONE' : 'IDLE');
      st.className = 'badge badge-pill ' + (S.running ? 'badge-active' : 'badge-inactive');
    }
    var b = $('otp2-start'), c = $('otp2-stop');
    if (b) { b.style.display = S.running ? 'none' : ''; b.disabled = S.running; }
    if (c) { c.style.display = S.running ? '' : 'none'; c.disabled = !S.running; }
    if (sel && $('otp2-kpi-queued')) $('otp2-kpi-queued').title = sel + ' accounts selected';
  }

  function render() {
    if (!root) return;
    root.innerHTML = shell();
    applyStats(null);
    syncDeps();

    var start = $('otp2-start');
    if (start) start.onclick = function () {
      readForm();
      api('/api/otp2/start', {
        method: 'POST',
        body: JSON.stringify({
          accounts: selectedAccounts(), bot: S.bot, service: S.service, country: S.creator, mode: S.mode,
          count: S.mode === 'bulk' ? S.count : 3, total: S.total, workers: S.workers, human: S.human, headless: S.headless,
          vpn: S.vpnProvider, vpnCountry: S.vpn,
          firstWait: S.firstWait, resendEvery: S.resendEvery, maxWait: S.maxWait,
          maxResends: S.maxResends, pacing: S.pacing, maxOtp: S.maxOtp, maxFails: S.maxFails,
          record: S.record, numbers: S.src === 'paste' ? S.numbers : '',
          profileClass: S.profileClass || 'mobile', device: S.device || '',
        }),
      }).then(function (r) {
        if (r && r.error) return toast(r.error);
        S.running = true; S.bootedAt = Date.now(); applyStats(null); render();
        // poll fast for the first 20 s: the panel used to look dead until the 2.5 s tick
        var fast = setInterval(function () {
          pollOnce();
          if (Date.now() - S.bootedAt > 20000) clearInterval(fast);
        }, 700);
        pollOnce();
      });
    };
    var stop = $('otp2-stop');
    if (stop) stop.onclick = function () {
      api('/api/otp2/stop', { method: 'POST', body: '{}' }).then(function () {
        S.running = false; applyStats(null);
      });
    };
    var copy = function (text) {
      try { navigator.clipboard.writeText(text); toast('copied'); } catch (e) { toast('copy failed'); }
    };
    var cl = $('otp2-copylog');
    if (cl) cl.onclick = function () { copy(S.log.map(function (l) { return (l.t || '') + ' ' + (l.msg || l); }).join('\n')); };
    var cr = $('otp2-clearres');
    if (cr) cr.onclick = function () {
      if (!confirm('Clear results?')) return;
      api('/api/otp2/clear', { method: 'POST', body: JSON.stringify({ what: 'rows' }) }).then(function () { pollOnce(); });
    };
    var cp = $('otp2-copyres');
    if (cp) cp.onclick = function () {
      copy(S.rows.map(function (r) { return [r.phone || '', r.otp || '', r.account || '', r.status || ''].join(','); }).join('\n'));
    };
    var clg = $('otp2-clearlog');
    if (clg) clg.onclick = function () {
      api('/api/otp2/clear', { method: 'POST', body: JSON.stringify({ what: 'log' }) }).then(function () {
        S.log = []; var l = $('otp2-log'); if (l) l.innerHTML = '';
      });
    };

    root.querySelectorAll('input[data-acc]').forEach(function (cb) {
      cb.onchange = function () { S.picked[cb.getAttribute('data-acc')] = cb.checked; applyStats(null); syncDeps(); };
    });
    root.querySelectorAll('[data-preset]').forEach(function (b) {
      b.onclick = function () {
        readForm();               // keep what the user typed first
        applyPreset(b.getAttribute('data-preset'), true);
        render();
      };
    });
    var botsel = $('otp2-bot');
    if (botsel) botsel.onchange = function () {
      readForm();
      S.bot = botsel.value;
      SERVICES = BOTS[S.bot].services;
      CREATORS = BOTS[S.bot].creators;
      if (SERVICES.indexOf(S.service) === -1) S.service = SERVICES[0];
      var list = CREATORS[S.service] || [];
      if (list.length) S.creator = list[0];      // country is derived from the service
      try { localStorage.setItem('otp2.bot', S.bot); } catch (e) {}
      loadCapacity();
      render();
    };
    var svc = $('otp2-service');
    if (svc) svc.onchange = function () {
      readForm();
      S.service = svc.value;
      var list = CREATORS[S.service] || [];
      if (list.length) S.creator = list[0];      // country is derived from the service
      loadCapacity();
      render();
    };
    // src/mode are fixed now (bot + get): no controls to bind
    ['otp2-workers'].forEach(function (id) {
      var e = $(id);
      if (e) e.onchange = function () { readForm(); applyStats(null); render(); };
    });
  }

  function loadCapacity() {
    api('/api/otp2/capacity').then(function (c) {
      var el = $('otp2-capacity');
      if (!el || !c || !c.bots) return;
      var b = c.bots.filter(function (x) { return x.id === S.bot; })[0] || c.bots[0];
      S.capacity = b;
      el.textContent = 'capacity: ' + b.sessions + ' sessions × ' + b.panel + ' per panel = ' +
        b.capacity + ' numbers per full round (' + S.bot + ')';
    });
  }

  function pollOnce() {
    api('/api/otp2/status').then(function (d) {
      if (!d) return;
      var was = S.running;
      S.running = !!d.running;
      S.rows = d.rows || [];
      S.log = d.log || [];
      applyStats(d);
      var log = $('otp2-log');
      if (log) {
        log.innerHTML = S.log.map(function (l) { return '<div>' + esc(l.t || '') + ' ' + esc(l.msg || l) + '</div>'; }).join('');
        log.scrollTop = log.scrollHeight;
      }
      var tbody = root && root.querySelector('#otp2-rows');
      if (tbody) tbody.innerHTML = rowsHtml();
      if (was !== S.running) render();
    });
  }

  function init() {
    root = $('otp2-root');
    if (!root) return;
    if (!restore()) applyPreset(S.preset);     // was: applyPreset on every view change -> headless flipped back
    api('/api/otp2/accounts').then(function (d) {
      S.accounts = (d && d.accounts) || [];
      S.accounts.forEach(function (a) { if (S.picked[a.id] === undefined) S.picked[a.id] = true; });
      render();
      loadCapacity();
      pollOnce();
      if (timer) clearInterval(timer);
      timer = setInterval(pollOnce, 2500);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  window.addEventListener('nova:view-changed', function (e) {
    if (e && e.detail && e.detail.viewId === 'view-otp2') init();
  });
})();
