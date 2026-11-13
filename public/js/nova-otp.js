/* nova-otp.js — "OTP Lab" panel (sidebar → TOOLS).
 *
 * Takes accounts from the Meta list (read only), logs into Account Center, adds a Zenex number for
 * SMS two-factor and watches for the code. Ranges are chosen once and stay visible on every tab.
 * API: /api/otp/*  (status, ranges, accounts, results, start, stop)  · key saved via /api/otp/key
 * SSE tag: route/engine "otp".
 */
(function () {
  'use strict';

  var root = null, poll = null;
  var VPN_OFF = { nord: false, proton: false };   // build_mode.json: both rotate switches are dev-tree only
  var esc = NovaPoolPanel.esc, toast = NovaPoolPanel.toast, buf = NovaPoolPanel.logBuffer(600);
  var S = {
    tab: 'run', running: false, ranges: [], rangeRows: [], accounts: [], results: { accounts: {}, ranges: {} },
    sel: {}, picked: {}, svc: 'ALL', q: '', otps: [], status: {},
    af: 'all', jobs: {}, jobOrder: [], mode: 'manual', traf: 'All', ctry: 'All', cc: '', custom: []
  };

  function $(id) { return document.getElementById(id); }
  function load(k, d) { try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } }
  function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function api(url, body) {
    var opt = body === undefined ? { cache: 'no-store' } :
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    return fetch(url, opt).then(function (r) { return r.json(); });
  }
  // ---- range model (ported from the OTP Ultra X Ranges tab) -------------------------------
  var PREFIX = { '880': 'BD', '44': 'GB', '62': 'ID', '63': 'PH', '84': 'VN', '91': 'IN', '92': 'PK', '1': 'US', '60': 'MY',
    '65': 'SG', '66': 'TH', '7': 'RU', '95': 'MM', '977': 'NP', '94': 'LK', '224': 'GN',
    '223': 'ML', '228': 'TG', '229': 'BJ', '236': 'CF', '237': 'CM', '255': 'TZ', '261': 'MG', '374': 'AM', '32': 'BE', '47': 'NO', '49': 'DE' };
  var PREFIXES = Object.keys(PREFIX).sort(function (a, b) { return b.length - a.length; });
  var CC_LIST = ['', '224', '880', '44', '62', '63', '84', '91', '92', '1', '60', '65', '66', '7', '95', '977', '94',
    '223', '228', '229', '236', '237', '255', '261', '374', '32', '47', '49'];
  var TRAFFIC = ['All', 'Low', 'Medium', 'High'];
  function countryOf(r) {
    for (var i = 0; i < PREFIXES.length; i++) if (String(r).indexOf(PREFIXES[i]) === 0) return PREFIX[PREFIXES[i]];
    return '??';
  }
  // --- VPN rotate (NordVPN / ProtonVPN, exactly one) --------------------------
  var vpnSel = function () {
    var n = $('otp-nord'), p = $('otp-proton');
    return p && p.checked ? 'proton' : (n && n.checked ? 'nord' : '');
  };
  var vpnSet = function (prov) {
    var n = $('otp-nord'), p = $('otp-proton');
    if (n) n.checked = prov === 'nord';
    if (p) p.checked = prov === 'proton';
  };
  // The selected ranges decide the exit country (228979XXX -> TG), so a Togo number is
  // bought from a Togolese IP and the swap never leaves that country.
  var rangeCountries = function () {
    var out = [];
    (S.ranges || []).forEach(function (r) {
      var c = countryOf(r);
      if (c && c !== '??' && out.indexOf(c) < 0) out.push(c);
    });
    return out;
  };
  var vpnPools = { nord: null, proton: null };   // provider -> {ISO: server count}, from /api/vpn/countries
  function vpnLoadPools() {
    ['nord', 'proton'].forEach(function (p) {
      if (VPN_OFF[p]) return;
      api('/api/vpn/countries?provider=' + p).then(function (j) {
        if (j && j.countries) { vpnPools[p] = j.countries; vpnNote(); }
      }).catch(function () {});
    });
  }
  function vpnNote() {
    var el = $('otp-vpn-note');
    if (!el) return;
    var cs = rangeCountries();
    var supports = function (p) { return !cs.length || !vpnPools[p] || cs.every(function (c) { return vpnPools[p][c]; }); };
    ['nord', 'proton'].forEach(function (p) { var b = $('otp-' + p); if (b) b.disabled = !supports(p); });
    var prov = vpnSel();
    if (prov && !supports(prov)) {                       // e.g. NordVPN picked but the ranges are Togo
      var other = prov === 'nord' ? 'proton' : 'nord';
      vpnSet(cs.length && $('otp-' + other) && supports(other) ? other : '');
      save('otp_nord', !!($('otp-nord') && $('otp-nord').checked));
      save('otp_proton', !!($('otp-proton') && $('otp-proton').checked));
      prov = vpnSel();
    }
    if (!prov) { el.style.display = 'none'; return; }
    el.style.display = '';
    el.innerHTML = 'Rotating <b>' + (prov === 'proton' ? 'ProtonVPN' : 'NordVPN') + '</b>' +
      (cs.length ? ' in <b>' + cs.join(', ') + '</b> — exit IP fixed by the selected ranges.'
                 : ' over its own pool — select Togo ranges to pin it to <b>TG</b>.') +
      ' Meta login blocks queue a server swap instead of stopping the run.';
  }
  function flag(c) {
    if (!/^[A-Z]{2}$/.test(c)) return '\uD83C\uDF10';
    return String.fromCodePoint(0x1F1E6 + c.charCodeAt(0) - 65, 0x1F1E6 + c.charCodeAt(1) - 65);
  }
  function trafficOf(h) { return h >= 10 ? 'High' : h >= 3 ? 'Medium' : 'Low'; }
  function scoreOf(h) { return h <= 0 ? 5 : Math.min(100, Math.floor(20 + Math.sqrt(h) * 4)); }
  function scoreCol(sc) { return sc >= 70 ? '#4ade80' : sc >= 40 ? '#fbbf24' : '#f87171'; }
  var TRAF_COL = { High: '#4ade80', Medium: '#fbbf24', Low: '#94a3b8' };
  function enrich(r) {
    r.country = countryOf(r.range); r.traffic = trafficOf(r.hits || 0); r.score = scoreOf(r.hits || 0);
    return r;
  }
  var BUILTIN = [{ range: '228979XXX', service: 'General', tag: 'Togo', hits: 0, tries: 0, otps: 0, avg_secs: 0, custom: true }];
  function allRanges() {
    var seen = {}, out = [];
    S.rangeRows.concat(S.custom, BUILTIN).forEach(function (r) {
      if (!seen[r.range] || (r.hits || 0) > (seen[r.range].hits || 0)) seen[r.range] = r;
    });
    Object.keys(seen).forEach(function (k) { out.push(enrich(seen[k])); });
    return out.sort(function (a, b) { return (b.hits || 0) - (a.hits || 0); });
  }
  function infoOf(range) {
    var f = allRanges().filter(function (r) { return r.range === range; })[0];
    return f || enrich({ range: range, service: 'unlisted', hits: 0, custom: false });
  }

  function fail(what) {
    return function (e) { toast(what + ' failed \u2014 is the dashboard server running? (' + (e && e.message || e) + ')', 'error', 9000); buf.push('! ' + what + ': ' + (e && e.message || e)); renderLog(); };
  }

  function ago(ts) {
    if (!ts) return '—';
    var d = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    return d < 90 ? d + 's ago' : d < 5400 ? Math.round(d / 60) + 'm ago' : Math.round(d / 3600) + 'h ago';
  }

  var CSS =
    '.otp-wrap{display:grid;grid-template-columns:190px minmax(0,1fr);gap:16px;margin-top:14px}' +
    '@media(max-width:900px){.otp-wrap{grid-template-columns:minmax(0,1fr)}}' +
    '#otp-main,.otp-card{min-width:0}.otp-fld{min-width:0}.otp-fld .form-control{width:100%;min-width:0;box-sizing:border-box}' +
    '.otp-side{display:flex;flex-direction:column;gap:6px;align-self:start;position:sticky;top:8px}' +
    '.otp-tab{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;border:1px solid transparent;' +
      'background:transparent;color:var(--text-muted);font-weight:600;font-size:.86rem;cursor:pointer;text-align:left}' +
    '.otp-tab:hover{background:var(--bg-card);color:var(--text-main)}' +
    '.otp-tab.on{background:linear-gradient(135deg,rgba(99,102,241,.22),rgba(56,189,248,.12));border-color:rgba(129,140,248,.45);color:var(--text-main)}' +
    '.otp-tab .n{margin-left:auto;font-size:.68rem;padding:1px 8px;border-radius:999px;background:rgba(148,163,184,.18)}' +
    '.otp-card{background:var(--bg-card);border:1px solid var(--border-color);border-radius:14px;padding:16px}' +
    '.otp-h{margin:0 0 10px;font-size:.78rem;letter-spacing:.08em;font-weight:800;color:var(--text-muted);text-transform:uppercase}' +
    '.otp-kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:14px}' +
    '@media(max-width:700px){.otp-kpis{grid-template-columns:repeat(2,1fr)}}' +
    '.otp-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;padding:10px 14px;border-radius:12px;' +
      'background:linear-gradient(90deg,rgba(99,102,241,.12),rgba(56,189,248,.06));border:1px solid rgba(129,140,248,.3)}' +
    '.otp-chip{display:inline-flex;align-items:center;gap:6px;padding:3px 6px 3px 10px;border-radius:999px;background:rgba(99,102,241,.2);' +
      'font-size:.76rem;font-weight:700;color:var(--text-main)}' +
    '.otp-chip button{border:0;background:rgba(0,0,0,.25);color:inherit;width:18px;height:18px;border-radius:50%;cursor:pointer;line-height:1}' +
    '.otp-row{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));align-items:start}' +
    '.otp-fld{display:flex;flex-direction:column;gap:5px;font-size:.74rem;font-weight:700;color:var(--text-muted)}' +
    '.otp-tbl{width:100%;border-collapse:collapse;font-size:.82rem}' +
    '.otp-tbl th{text-align:left;font-size:.68rem;letter-spacing:.07em;color:var(--text-muted);padding:8px 10px;position:sticky;top:0;background:var(--bg-card)}' +
    '.otp-tbl td{padding:8px 10px;border-top:1px solid var(--border-color)}' +
    '.otp-tbl tr:hover td{background:rgba(148,163,184,.06)}' +
    '.otp-scroll{max-height:520px;overflow:auto;border-radius:10px}' +
    '.otp-mono{font-family:ui-monospace,Consolas,monospace}' +
    '.otp-hit{height:6px;border-radius:99px;background:rgba(148,163,184,.18);overflow:hidden;min-width:70px}' +
    '.otp-hit i{display:block;height:100%;background:linear-gradient(90deg,#6366f1,#38bdf8)}' +
    '.otp-st{padding:2px 9px;border-radius:999px;font-size:.7rem;font-weight:800}' +
    '.otp-log{background:#0b0f1a;color:#cbd5e1;border-radius:12px;padding:12px;height:260px;overflow:auto;font:12px/1.55 ui-monospace,Consolas,monospace;white-space:pre-wrap}' +
    '.otp-code{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}' +
    '.otp-ticket{border-radius:14px;padding:14px;background:linear-gradient(135deg,rgba(74,222,128,.14),rgba(56,189,248,.08));border:1px solid rgba(74,222,128,.35)}' +
    '.otp-ticket b{display:block;font:800 1.7rem/1.1 ui-monospace,Consolas,monospace;letter-spacing:.14em;color:#4ade80}' +
    '.otp-ticket span{display:block;font-size:.72rem;color:var(--text-muted);margin-top:4px;word-break:break-all}' +
    '.otp-pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:.68rem;font-weight:800;background:rgba(148,163,184,.16)}' +
    '.otp-sel{display:flex;align-items:center;gap:10px;padding:8px 12px;border-radius:10px;background:rgba(148,163,184,.08);margin-top:6px;font-size:.82rem}' +
    '.otp-sel .x{margin-left:auto;border:0;background:rgba(248,113,113,.18);color:#f87171;border-radius:8px;width:24px;height:24px;cursor:pointer}' +
    '.otp-modal{position:fixed;inset:0;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;z-index:9999}' +
    '.otp-modal>div{background:var(--bg-card);border:1px solid var(--border-color);border-radius:16px;padding:20px;width:min(380px,92vw);display:flex;flex-direction:column;gap:12px}' +
    '.otp-btn{display:inline-flex;align-items:center;gap:6px;padding:8px 14px;border-radius:10px;border:1px solid var(--border-color);background:rgba(148,163,184,.08);color:var(--text-main);font-weight:700;font-size:.8rem;cursor:pointer;transition:.15s}' +
    '.otp-btn:hover{background:rgba(148,163,184,.18);border-color:rgba(129,140,248,.5)}' +
    '.otp-btn.pri{background:linear-gradient(135deg,#6366f1,#38bdf8);border-color:transparent;color:#fff}' +
    '.otp-btn.pri:hover{filter:brightness(1.12)}' +
    '.otp-btn.dan{background:rgba(248,113,113,.16);border-color:rgba(248,113,113,.45);color:#fca5a5}' +
    '.otp-btn[disabled]{opacity:.42;cursor:not-allowed;filter:none}' +
    '.otp-ready{display:flex;gap:10px;flex-wrap:wrap}' +
    '.otp-rd{flex:1;min-width:190px;display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:12px;border:1px solid var(--border-color);background:var(--bg-card);cursor:pointer;text-align:left;color:var(--text-main);font-size:.8rem}' +
    '.otp-rd i.d{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-size:.7rem;background:rgba(248,113,113,.18);color:#f87171;flex:none}' +
    '.otp-rd.ok i.d{background:rgba(74,222,128,.18);color:#4ade80}.otp-rd small{display:block;color:var(--text-muted);font-size:.7rem}' +
    '.otp-board{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}' +
    '.otp-board .otp-empty{grid-column:1/-1}' +
    '.otp-job{border-radius:14px;padding:12px 14px;background:var(--bg-card);border:1px solid var(--border-color)}' +
    '.otp-job.done{border-color:rgba(74,222,128,.45)}.otp-job.bad{border-color:rgba(248,113,113,.4)}' +
    '.otp-steps{display:flex;gap:4px;margin:10px 0 6px}' +
    '.otp-steps i{flex:1;height:5px;border-radius:99px;background:rgba(148,163,184,.2)}' +
    '.otp-steps i.on{background:#6366f1}.otp-steps i.cur{background:linear-gradient(90deg,#6366f1,#38bdf8);animation:otpp 1.2s infinite}' +
    '@keyframes otpp{50%{opacity:.35}}' +
    '.otp-ticket{cursor:pointer;transition:.15s}.otp-ticket:hover{transform:translateY(-2px);border-color:#4ade80}' +
    '.otp-empty{padding:28px;text-align:center;color:var(--text-muted);font-size:.85rem}';

  var ST = {
    otp: ['OTP ✓', '#4ade80', 'rgba(74,222,128,.15)'], connected: ['\uD83D\uDCF1 connected', '#22d3ee', 'rgba(34,211,238,.16)'], has_number: ['has a number', '#22d3ee', 'rgba(34,211,238,.16)'], no_otp: ['no OTP', '#fbbf24', 'rgba(251,191,36,.15)'],
    login_failed: ['login failed', '#f87171', 'rgba(248,113,113,.15)'], phone_failed: ['phone step', '#f87171', 'rgba(248,113,113,.15)'],
    error: ['error', '#f87171', 'rgba(248,113,113,.15)'], dry_ok: ['dry ✓', '#38bdf8', 'rgba(56,189,248,.15)']
  };
  function chip(st) {
    var c = ST[st];
    return c ? '<span class="otp-st" style="color:' + c[1] + ';background:' + c[2] + '">' + c[0] + '</span>'
             : '<span class="otp-st" style="color:var(--text-muted);background:rgba(148,163,184,.14)">pending</span>';
  }

  function shell() {
    if (!$('otp-css')) { var st = document.createElement('style'); st.id = 'otp-css'; st.textContent = CSS; document.head.appendChild(st); }
    root.innerHTML =
      '<div class="page-title-box"><div style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;flex-wrap:wrap">' +
        '<div><h2 style="margin:0;display:flex;align-items:center;gap:.5rem"><i class="fa-solid fa-key" style="color:#818cf8"></i> OTP Lab' +
          '<span class="nav-pill nav-pill--tool" style="background:rgba(129,140,248,.18);color:#a5b4fc">TOOLS</span></h2>' +
          '<p style="margin:.35rem 0 0">Meta list &rarr; Account Center login &rarr; <strong>Zenex number</strong> &rarr; SMS code. ' +
          'Accounts are only read, never claimed.</p></div>' +
        '<div style="display:flex;gap:.5rem;align-items:center">' +
          '<button id="otp-dry" class="otp-btn" type="button" title="Log in and reach the phone screen without requesting a number"><i class="fa-solid fa-vial"></i> Dry run</button>' +
          '<button id="otp-start" class="otp-btn pri" type="button"><i class="fa-solid fa-play"></i> Start</button>' +
          '<button id="otp-stop" class="otp-btn dan" type="button" style="display:none"><i class="fa-solid fa-stop"></i> Stop</button>' +
        '</div></div></div>' +
      '<div class="otp-kpis">' +
        NovaPoolPanel.statCard('META LIST', 'otp-k-list', 'MetaCreated accounts', '#a5b4fc') +
        NovaPoolPanel.statCard('TESTED', 'otp-k-tested', 'accounts already tried', '#fbbf24') +
        NovaPoolPanel.statCard('OTPS RECEIVED', 'otp-k-otps', 'codes that arrived', '#4ade80') +
        NovaPoolPanel.statCard('ENGINE', 'otp-k-eng', 'idle', '#38bdf8') + '</div>' +
      '<div class="otp-bar" id="otp-bar"></div>' +
      '<div class="otp-wrap"><div class="otp-side" id="otp-side"></div><div id="otp-main"></div></div>';
  }

  function sideTabs() {
    var tabs = [['run', 'fa-gauge-high', 'Run', ''], ['ranges', 'fa-tower-cell', 'Ranges', S.ranges.length || ''],
      ['accounts', 'fa-users', 'Accounts', S.accounts.length || ''], ['live', 'fa-message', 'Live OTPs', S.otps.length || '']];
    $('otp-side').innerHTML = tabs.map(function (t) {
      return '<button type="button" class="otp-tab' + (S.tab === t[0] ? ' on' : '') + '" data-tab="' + t[0] + '">' +
        '<i class="fa-solid ' + t[1] + '"></i>' + t[2] + (t[3] !== '' ? '<span class="n">' + t[3] + '</span>' : '') + '</button>';
    }).join('');
  }

  function selChip(r) {
    var i = infoOf(r);
    return '<span class="otp-chip" title="' + esc(i.service) + ' · ' + i.traffic + ' · ' + (i.hits || 0) + ' hits">' + flag(i.country) + ' ' + esc(r) +
      ' <span style="color:' + scoreCol(i.score) + '">' + i.score + '%</span><button type="button" data-rm="' + esc(r) + '" title="remove">&times;</button></span>';
  }

  function bar() {
    var h = '<i class="fa-solid fa-tower-cell" style="color:#818cf8"></i><strong style="font-size:.8rem">Ranges</strong>' +
      '<span class="otp-pill">' + (S.mode === 'auto' ? '⚡ Auto-Best' : '✋ Manual') + '</span>';
    h += S.ranges.length ? S.ranges.slice(0, 12).map(selChip).join('') + (S.ranges.length > 12 ? '<span class="otp-pill">+' + (S.ranges.length - 12) + '</span>' : '')
      : '<span style="color:var(--text-muted);font-size:.8rem">none selected</span>';
    h += '<span style="margin-left:auto;display:flex;gap:8px;align-items:center"><span style="font-size:.72rem;color:var(--text-muted)">' + S.ranges.length + ' selected · strip +</span>' +
      '<select id="otp-cc" class="form-control" style="width:auto" title="Country code stripped from the number before it is typed (empty = keep the full +number)">' +
      CC_LIST.map(function (c) { return '<option value="' + c + '"' + (S.cc === c ? ' selected' : '') + '>' + (c || 'none') + '</option>'; }).join('') + '</select>' +
      '<button type="button" class="otp-btn" id="otp-pick">Choose ranges</button></span>';
    $('otp-bar').innerHTML = h;
  }

  function kpis() {
    var s = S.status;
    $('otp-k-list').textContent = s.meta_list == null ? '0' : s.meta_list;
    $('otp-k-tested').textContent = s.tested || 0;
    $('otp-k-otps').textContent = s.otps || 0;
    $('otp-k-eng').textContent = S.running ? 'running' : 'idle';
    var ks = $('otp-key-st');
    if (ks) { ks.textContent = S.status.key ? '· saved' : '· not set'; ks.style.color = S.status.key ? '#4ade80' : '#f87171'; }
    var pe = $('otp-pend');
    if (pe) {
      var pending = S.accounts.filter(function (a) { return !a.connected && !(a.result && ((a.result.status === 'otp' || a.result.status === 'no_otp' || a.result.status === 'connected'))); }).length;
      var n = Object.keys(S.sel).length;
      pe.textContent = pending + ' account(s) not tested yet. ' + (n ? n + ' selected on the Accounts tab will be used.' :
        'Pick specific ones on the Accounts tab, or leave it to take the oldest pending.');
    }
    var pend = S.accounts.filter(function (a) { return !a.connected && !(a.result && ((a.result.status === 'otp' || a.result.status === 'no_otp' || a.result.status === 'connected'))); }).length;
    var why = !S.status.key ? 'Save your Zenex key first' : !S.ranges.length ? 'Pick at least one range' : (!pend && !Object.keys(S.sel).length) ? 'No untested accounts (tick "Include tested")' : '';
    $('otp-start').disabled = !!why && !(S.status.key && S.ranges.length);   // follow is always on: it can start with an empty list and wait for new accounts
    $('otp-start').title = $('otp-start').disabled ? why : 'Start the run';
    ready(pend);
    $('otp-start').style.display = S.running ? 'none' : '';
    $('otp-dry').style.display = S.running ? 'none' : '';
    $('otp-stop').style.display = S.running ? '' : 'none';
  }

  // ---- tabs --------------------------------------------------------------------------------
  function ready(pend) {
    var el = $('otp-ready');
    if (!el) return;
    var items = [
      [!!S.status.key, 'Zenex key', S.status.key ? 'saved' : 'paste it below', 'key'],
      [S.ranges.length > 0, 'Ranges', S.ranges.length ? S.ranges.length + ' selected' : 'choose on the Ranges tab', 'ranges'],
      [pend > 0 || Object.keys(S.sel).length > 0, 'Accounts', Object.keys(S.sel).length ? Object.keys(S.sel).length + ' picked' : pend + ' untested in the Meta list', 'accounts']];
    el.innerHTML = items.map(function (i) {
      return '<button type="button" class="otp-rd' + (i[0] ? ' ok' : '') + '" data-go="' + i[3] + '"><i class="d fa-solid ' + (i[0] ? 'fa-check' : 'fa-xmark') + '"></i><span><b>' + i[1] + '</b><small>' + esc(i[2]) + '</small></span></button>';
    }).join('');
  }

  function board() {
    var el = $('otp-board');
    if (!el) return;
    var names = ['login', 'center', 'number', 'code'], labels = { login: 'Logging in', center: 'Account Center', number: 'Getting number', code: 'Waiting for SMS' };
    if (!S.jobOrder.length) { el.innerHTML = '<div class="otp-empty">Nothing running. Press <b>Start</b> (or <b>Dry run</b> to test the login for free) \u2014 each account shows up here with its live step.</div>'; return; }
    el.innerHTML = S.jobOrder.slice(-12).reverse().map(function (k) {
      var j = S.jobs[k], idx = names.indexOf(j.step), fin = j.status != null;
      var cls = fin ? (j.status === 'otp' || j.status === 'connected' || j.status === 'dry_ok' ? ' done' : ' bad') : '';
      return '<div class="otp-job' + cls + '"><div style="display:flex;justify-content:space-between;gap:8px"><b class="otp-mono" style="font-size:.78rem;word-break:break-all">' + esc(j.email) + '</b>' +
        (fin ? chip(j.status) : '<span class="otp-pill">#' + j.slot + '</span>') + '</div>' +
        '<div class="otp-steps">' + names.map(function (n, i) { return '<i class="' + (fin ? (j.status === 'otp' || j.status === 'connected' || j.status === 'dry_ok' || i <= idx ? 'on' : '') : (i < idx ? 'on' : i === idx ? 'cur' : '')) + '"></i>'; }).join('') + '</div>' +
        '<div style="font-size:.74rem;color:var(--text-muted)">' + (fin ? (j.code ? '<b style="color:#4ade80;font-size:1rem" class="otp-mono">' + esc(j.code) + '</b> \u00B7 ' : '') + esc(j.number || '') : labels[j.step] || 'Starting') +
        (j.range ? ' \u00B7 ' + esc(j.range) : '') + (j.resends ? ' \u00B7 ' + j.resends + ' resend(s)' : '') + ' \u00B7 <span class="otp-t" data-t="' + (fin ? '' : j.since) + '">' + (fin && j.secs != null ? j.secs + 's' : '') + '</span></div></div>';
    }).join('');
  }

  function tabRun() {
    var c = load('otp_c', 1);
    $('otp-main').innerHTML =
      '<div id="otp-ready" class="otp-ready"></div>' +
      '<div class="otp-card" style="margin-top:12px"><h3 class="otp-h">Active run</h3><div id="otp-board" class="otp-board"></div></div>' +
      '<div class="otp-card" style="margin-top:12px"><h3 class="otp-h">Run settings</h3><div class="otp-row">' +
        '<label class="otp-fld">Workers<input id="otp-w" class="form-control" type="number" min="1" max="10" value="' + load('otp_w', 1) + '"></label>' +
        '<label class="otp-fld">How many accounts<input id="otp-c" class="form-control" type="number" min="0" value="' + c + '">' +
          '<span style="display:flex;gap:6px;margin-top:2px">' + [1, 5, 10, 0].map(function (n) { return '<button type="button" class="otp-btn" data-cnt="' + n + '" style="padding:2px 9px">' + (n || 'All') + '</button>'; }).join('') + '</span></label>' +
        '<label class="otp-fld">Browser<select id="otp-br" class="form-control"><option value="solver">Chromium (default)</option><option value="edge">Real Edge</option></select></label>' +
        '<label class="otp-fld">Resend speed<select id="otp-rs" class="form-control"><option value="fast">Fast (every 2.5 s)</option><option value="normal">Normal (every 20 s)</option></select></label>' +
        '<label class="otp-fld">Max resends<input id="otp-r" class="form-control" type="number" min="0" max="60" value="' + load('otp_r', 20) + '"></label>' +
        '<label class="otp-fld">Wait per account (s)<input id="otp-t" class="form-control" type="number" min="30" max="900" value="' + load('otp_t', 240) + '"></label>' +
        '<div class="creator-field creator-field--switch"><label>Headless</label><label class="switch" title=""><input id="otp-hl" type="checkbox"' + (load('otp_hl', false) ? ' checked' : '') + '><span class="slider"></span></label></div>' +
        (VPN_OFF.nord ? '' : '<div class="creator-field creator-field--switch"><label>NordVPN rotate</label><label class="switch" title="Swap to another NordVPN server when Meta blocks the login (Access Denied / Temporarily Blocked). One provider at a time — turning this on turns ProtonVPN off."><input id="otp-nord" type="checkbox"' + (load('otp_nord', false) ? ' checked' : '') + '><span class="slider"></span></label></div>') +
        (VPN_OFF.proton ? '' : '<div class="creator-field creator-field--switch"><label>ProtonVPN rotate</label><label class="switch" title="Swap to another ProtonVPN server when Meta blocks the login (Access Denied / Temporarily Blocked, saved session dead too). Each swap changes the exit IP. One provider at a time — turning this on turns NordVPN off."><input id="otp-proton" type="checkbox"' + (load('otp_proton', false) ? ' checked' : '') + '><span class="slider"></span></label></div>') +
        '<div id="otp-vpn-note" style="flex:1 1 100%;display:none;font-size:.72rem;line-height:1.4;color:var(--text-muted);padding:.35rem .6rem;border:1px solid var(--border,#2a3140);border-radius:9px;background:rgba(99,102,241,.07)"></div>' +
      '</div><p id="otp-pend" style="margin:.8rem 0 0;font-size:.78rem;color:var(--text-muted)"></p></div>' +
      '<div class="otp-card" style="margin-top:12px"><h3 class="otp-h">Selected ranges <span style="color:var(--text-muted)">\u00B7 ' + S.ranges.length + ' selected</span></h3><div id="otp-sellist"></div></div>' +
      '<div class="otp-card" style="margin-top:12px"><h3 class="otp-h">Zenex key <span id="otp-key-st"></span></h3>' +
        '<div style="display:flex;gap:8px"><input id="otp-key" class="form-control" type="password" placeholder="ZNX_… (stored on this machine only)" style="flex:1">' +
        '<button id="otp-key-save" class="otp-btn" type="button">Save key</button></div></div>' +
      '<div class="otp-card" style="margin-top:12px"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><h3 class="otp-h" style="margin:0">Live log</h3>' +
        '<span style="display:flex;gap:6px"><button id="otp-logcopy" class="otp-btn" type="button">Copy</button><button id="otp-clear" class="otp-btn" type="button">Clear</button></span></div><div id="otp-log" class="otp-log"></div></div>';
    board();
    ['w', 'c', 'r', 't'].forEach(function (k) { $('otp-' + k).addEventListener('change', function () { save('otp_' + k, parseInt(this.value, 10) || 0); }); });
    $('otp-c').addEventListener('input', function () { save('otp_c', parseInt(this.value, 10) || 0); });
    $('otp-logcopy').addEventListener('click', function () { copyText(buf.text(), 'Log copied'); });
    $('otp-br').value = load('otp_br', 'solver') === 'edge' ? 'edge' : 'solver';
    $('otp-br').addEventListener('change', function () { save('otp_br', this.value); });
    $('otp-rs').value = load('otp_rs', 'fast') === 'normal' ? 'normal' : 'fast';
    $('otp-rs').addEventListener('change', function () { save('otp_rs', this.value); });
    $('otp-hl').addEventListener('change', function () { save('otp_hl', this.checked); });
    ['otp-nord', 'otp-proton'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener('change', function () {
        if (el.checked) vpnSet(id === 'otp-nord' ? 'nord' : 'proton');
        save('otp_nord', !!($('otp-nord') && $('otp-nord').checked));
        save('otp_proton', !!($('otp-proton') && $('otp-proton').checked));
        vpnNote();
      });
    });
    vpnNote();
    $('otp-key-save').addEventListener('click', function () {
      var v = ($('otp-key').value || '').trim();
      if (!v) { toast('Paste your Zenex key first', 'error'); return; }
      api('/api/otp/key', { key: v }).then(function (j) {
        if (j.error) { toast(j.error, 'error'); return; }
        toast(j.set ? 'Zenex key saved (' + j.hint + ')' : 'Zenex key cleared', 'success');
        $('otp-key').value = ''; refresh(); loadRanges();
      }).catch(fail('Saving the key'));
    });
    $('otp-clear').addEventListener('click', function () { buf.clear(); renderLog(); });
    selList();
    renderLog();
  }

  function selList() {
    var el = $('otp-sellist');
    if (!el) return;
    el.innerHTML = S.ranges.length ? S.ranges.map(function (r) {
      var i = infoOf(r);
      return '<div class="otp-sel"><span>' + (i.custom ? '\uD83E\uDDE9' : '\uD83C\uDF10') + '</span><b class="otp-mono">' + esc(r) + '</b><span>' + flag(i.country) + ' ' + esc(i.country) + '</span>' +
        '<span style="color:var(--text-muted)">' + esc(i.service) + ' \u00B7 ' + i.traffic + '</span><b style="color:' + scoreCol(i.score) + '">' + i.score + '%</b>' +
        '<span style="color:var(--text-muted)">' + (i.hits || 0).toLocaleString() + ' hits</span><button type="button" class="x" data-rm="' + esc(r) + '">\u2715</button></div>';
    }).join('') : '<div class="otp-empty" style="padding:14px">No ranges selected yet. Open the Ranges tab.</div>';
  }

  function logHtml() {
    return buf.text().split('\n').map(function (l) {
      var c = /OTP \d|✓|success/i.test(l) ? '#4ade80' : /error|failed|rejected|\bno OTP\b|^\[[^\]]*\] !/i.test(l) ? '#f87171' : /resend|stderr|warn/i.test(l) ? '#fbbf24' : /^\[[^\]]*\] >/.test(l) ? '#64748b' : '';
      return c ? '<span style="color:' + c + '">' + esc(l) + '</span>' : esc(l);
    }).join('\n');
  }
  function renderLog() { var el = $('otp-log'); if (el) { el.innerHTML = logHtml(); el.scrollTop = el.scrollHeight; } }
  function copyText(t, msg) {
    var done = function () { toast(msg || 'Copied', 'info', 2500); };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, function () { fallbackCopy(t); done(); });
    else { fallbackCopy(t); done(); }
  }
  function fallbackCopy(t) { var a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select(); try { document.execCommand('copy'); } catch (e) {} document.body.removeChild(a); }

  function filtered() {
    return allRanges().filter(function (r) {
      return (S.svc === 'ALL' || r.service.toUpperCase() === S.svc) && (S.traf === 'All' || r.traffic === S.traf) &&
        (S.ctry === 'All' || r.country === S.ctry) &&
        (!S.q || (r.range + ' ' + (r.tag || '') + ' ' + r.service + ' ' + r.country).toLowerCase().indexOf(S.q.toLowerCase()) >= 0);
    });
  }

  function applyMode() {
    if (S.mode === 'auto') S.ranges = filtered().map(function (r) { return r.range; });
    setRanges();
  }

  function tabRanges() {
    var all = allRanges(), svcs = {}, ctrs = {};
    all.forEach(function (r) { svcs[r.service.toUpperCase()] = (svcs[r.service.toUpperCase()] || 0) + 1; ctrs[r.country] = 1; });
    var rows = filtered();
    var max = rows.reduce(function (m, r) { return Math.max(m, r.hits || 0); }, 1);
    function opts(list, cur, lab) { return list.map(function (n) { return '<option value="' + esc(n) + '"' + (cur === n ? ' selected' : '') + '>' + esc(lab ? lab(n) : n) + '</option>'; }).join(''); }
    $('otp-main').innerHTML =
      '<div class="otp-card"><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px">' +
        '<label class="otp-pill" style="cursor:pointer;padding:6px 12px"><input type="radio" name="otp-mode" value="auto"' + (S.mode === 'auto' ? ' checked' : '') + '> ⚡ Auto-Best</label>' +
        '<label class="otp-pill" style="cursor:pointer;padding:6px 12px"><input type="radio" name="otp-mode" value="manual"' + (S.mode === 'manual' ? ' checked' : '') + '> ✋ Manual</label>' +
        '<select id="otp-traf" class="form-control" style="width:auto" title="Traffic">' + opts(TRAFFIC, S.traf, function (n) { return n === 'All' ? 'Traffic: All' : n; }) + '</select>' +
        '<select id="otp-ctry" class="form-control" style="width:auto" title="Country"><option value="All">Country: All</option>' + opts(Object.keys(ctrs).sort(), S.ctry, function (n) { return flag(n) + ' ' + n; }) + '</select>' +
        '<select id="otp-svc" class="form-control" style="width:auto"><option value="ALL">All services</option>' + opts(Object.keys(svcs).sort(), S.svc, function (n) { return n + ' (' + svcs[n] + ')'; }) + '</select>' +
        '<input id="otp-q" class="form-control" placeholder="search range / tag" value="' + esc(S.q) + '" style="flex:1;min-width:140px">' +
        '<button id="otp-reload" class="otp-btn" type="button" title="Reload from Zenex">⟳</button>' +
        '<button id="otp-custom" class="otp-btn" type="button">+ Custom</button>' +
        '<button id="otp-top3" class="otp-btn" type="button">Top 3</button><button id="otp-clr" class="otp-btn" type="button">Clear</button></div>' +
        (S.rangesErr && !rows.length ? '<div class="otp-empty">' + esc(S.rangesErr) + '</div>' :
        '<div class="otp-scroll"><table class="otp-tbl"><thead><tr><th></th><th>RANGE</th><th>COUNTRY</th><th>SERVICE</th><th>TRAFFIC</th><th>SCORE</th><th>HITS</th><th>TRIES</th><th>OTPS</th><th>AVG</th></tr></thead><tbody>' +
        rows.map(function (r) {
          var on = S.ranges.indexOf(r.range) >= 0;
          return '<tr><td><input type="checkbox" data-r="' + esc(r.range) + '"' + (on ? ' checked' : '') + '></td>' +
            '<td class="otp-mono"><strong>' + (r.custom ? '🧩 ' : '') + esc(r.range) + '</strong><div style="font-size:.68rem;color:var(--text-muted)">' + esc(r.tag || '') + '</div></td>' +
            '<td>' + flag(r.country) + ' ' + esc(r.country) + '</td><td>' + esc(r.service) + '</td>' +
            '<td><span class="otp-pill" style="color:' + TRAF_COL[r.traffic] + '">' + r.traffic + '</span></td>' +
            '<td style="min-width:90px"><b style="color:' + scoreCol(r.score) + '">' + r.score + '%</b><div class="otp-hit"><i style="width:' + r.score + '%;background:' + scoreCol(r.score) + '"></i></div></td>' +
            '<td style="min-width:90px">' + (r.hits || 0).toLocaleString() + '<div class="otp-hit"><i style="width:' + Math.max(3, Math.round((r.hits || 0) / max * 100)) + '%"></i></div></td>' +
            '<td>' + (r.tries || 0) + '</td><td>' + (r.otps || 0) + '</td><td>' + (r.avg_secs ? r.avg_secs + 's' : '—') + '</td></tr>';
        }).join('') + '</tbody></table>' + (rows.length ? '' : '<div class="otp-empty">no ranges match</div>') + '</div>') + '</div>';
    document.querySelectorAll('input[name=otp-mode]').forEach(function (el) {
      el.addEventListener('change', function () { S.mode = this.value; save('otp_mode', S.mode); if (S.mode === 'auto') applyMode(); else { S.ranges = []; setRanges(); } tabRanges(); });
    });
    [['otp-traf', 'traf'], ['otp-ctry', 'ctry'], ['otp-svc', 'svc']].forEach(function (x) {
      $(x[0]).addEventListener('change', function () { S[x[1]] = this.value; save('otp_f_' + x[1], this.value); if (S.mode === 'auto') applyMode(); tabRanges(); });
    });
    $('otp-q').addEventListener('input', function () { S.q = this.value; var p = this.selectionStart; if (S.mode === 'auto') applyMode(); tabRanges(); var q = $('otp-q'); q.focus(); q.setSelectionRange(p, p); });
    $('otp-reload').addEventListener('click', loadRanges);
    $('otp-custom').addEventListener('click', customDialog);
    $('otp-top3').addEventListener('click', function () { S.mode = 'manual'; save('otp_mode', 'manual'); S.ranges = rows.slice(0, 3).map(function (r) { return r.range; }); setRanges(); tabRanges(); });
    $('otp-clr').addEventListener('click', function () { S.mode = 'manual'; save('otp_mode', 'manual'); S.ranges = []; setRanges(); tabRanges(); });
  }

  function customDialog() {
    var m = document.createElement('div');
    m.className = 'otp-modal';
    m.innerHTML = '<div><h3 class="otp-h" style="margin:0">🧩 Custom range</h3>' +
      '<label class="otp-fld">Range <span style="font-weight:500">format 4473845XXX</span><input id="otp-cr" class="form-control" placeholder="4473845XXX"></label>' +
      '<label class="otp-fld">Service<input id="otp-cs" class="form-control" value="General"></label>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end"><button class="otp-btn" id="otp-cx" type="button">Cancel</button><button class="otp-btn pri" id="otp-ca" type="button">Add</button></div></div>';
    document.body.appendChild(m);
    $('otp-cr').focus();
    var close = function () { try { document.body.removeChild(m); } catch (e) {} };
    $('otp-cx').onclick = close;
    m.addEventListener('click', function (e) { if (e.target === m) close(); });
    $('otp-ca').onclick = function () {
      var r = ($('otp-cr').value || '').trim().toUpperCase();
      if (!/^\d{4,}X*$/.test(r)) { toast('Range looks like 4473845XXX', 'error'); return; }
      if (!S.custom.some(function (x) { return x.range === r; })) S.custom.push({ range: r, service: ($('otp-cs').value || 'General').trim() || 'General', tag: 'custom', hits: 0, tries: 0, otps: 0, avg_secs: 0, custom: true });
      save('otp_custom', S.custom);
      if (S.ranges.indexOf(r) < 0) S.ranges.push(r);
      setRanges(); close(); tabRanges();
      toast('Added custom range ' + r + ' (' + countryOf(r) + ')', 'info');
    };
  }

  function setRanges() { save('otp_ranges', S.ranges); bar(); sideTabs(); selList(); vpnNote(); }

  var AF = [['all', 'All'], ['nonumber', 'No number yet'], ['hasnumber', 'Has a number'], ['pending', 'Untested'], ['connected', 'Number connected'], ['otp', 'Got OTP'], ['no_otp', 'No OTP'], ['bad', 'Failed']];
  function accFiltered() {
    return S.accounts.filter(function (a) {
      var st = a.result && a.result.status;
      if (S.af === 'nonumber') return !a.connected;
      if (S.af === 'hasnumber') return !!a.connected;
      if (S.af === 'pending') return !a.connected && !(st === 'otp' || st === 'no_otp' || st === 'connected');
      if (S.af === 'otp' || S.af === 'no_otp' || S.af === 'connected') return st === S.af;
      if (S.af === 'bad') return st === 'login_failed' || st === 'phone_failed' || st === 'error';
      return true;
    });
  }
  function tabAccounts() {
    var rows = accFiltered();
    $('otp-main').innerHTML =
      '<div class="otp-card"><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px"><h3 class="otp-h" style="margin:0;margin-right:auto">Meta list \u00B7 ' + rows.length + ' of ' + S.accounts.length + '</h3>' +
        '<select id="otp-af" class="form-control" style="width:auto">' + AF.map(function (f) { return '<option value="' + f[0] + '"' + (S.af === f[0] ? ' selected' : '') + '>' + f[1] + '</option>'; }).join('') + '</select>' +
        '<button id="otp-selall" class="otp-btn" type="button">Select shown</button><button id="otp-selnone" class="otp-btn" type="button">Clear</button>' +
        '<span style="font-size:.76rem;color:var(--text-muted)">' + Object.keys(S.sel).length + ' selected</span></div>' +
        (rows.length ? '<div class="otp-scroll"><table class="otp-tbl"><thead><tr><th></th><th>EMAIL</th><th>NUMBER</th><th>CREATED</th><th>RESULT</th><th>RANGE</th><th>OTP</th><th>WHEN</th></tr></thead><tbody>' +
        rows.map(function (a) {
          var r = a.result || {};
          return '<tr' + (a.connected ? ' style="opacity:.72"' : '') + '><td><input type="checkbox" data-a="' + esc(a.id) + '"' + (S.sel[a.id] ? ' checked' : '') + (a.connected ? ' disabled title="already has a number"' : '') + '></td>' +
            '<td class="otp-mono">' + esc(a.email) + '</td>' +
            '<td>' + (a.connected ? '<span class="otp-st" style="color:#22d3ee;background:rgba(34,211,238,.16)" title="' + esc(a.number || '') + '">\uD83D\uDCF1 ' + esc(a.number || 'connected') + '</span>' : '<span class="otp-st" style="color:var(--text-muted);background:rgba(148,163,184,.14)">no number</span>') + '</td>' +
            '<td style="color:var(--text-muted)">' + esc(String(a.created_at).slice(0, 10)) + '</td>' +
            '<td>' + chip(r.status) + '</td><td class="otp-mono">' + esc(r.range || '\u2014') + '</td><td class="otp-mono">' + esc(r.otp || '\u2014') + '</td><td style="color:var(--text-muted)">' + ago(r.at) + '</td></tr>';
        }).join('') + '</tbody></table></div>' : '<div class="otp-empty">' + (S.accounts.length ? 'No accounts match this filter.' : 'The Meta list is empty \u2014 create accounts on the Meta Creator page first.') + '</div>') + '</div>';
    $('otp-af').addEventListener('change', function () { S.af = this.value; tabAccounts(); });
    $('otp-selall').addEventListener('click', function () { rows.forEach(function (a) { if (!a.connected) S.sel[a.id] = 1; }); tabAccounts(); kpis(); });
    $('otp-selnone').addEventListener('click', function () { S.sel = {}; tabAccounts(); kpis(); });
  }

  function tabLive() {
    $('otp-main').innerHTML = '<div class="otp-card"><h3 class="otp-h">Codes received</h3>' + (S.otps.length ?
      '<div class="otp-code">' + S.otps.map(function (o) {
        return '<div class="otp-ticket" data-copy="' + esc(o.code) + '" title="Click to copy"><b>' + esc(o.code) + '</b><span>' + esc(o.number) + ' · ' + esc(o.range) + '</span>' +
          '<span>' + esc(o.email) + '</span><span>' + (o.secs != null ? o.secs + 's · ' : '') + (o.resends || 0) + ' resend(s) · ' + esc(o.when || '') + '</span></div>';
      }).join('') + '</div>' : '<div class="otp-empty">No code yet. Start a run \u2014 codes show up here the moment they land, click one to copy it.</div>') + '</div>';
  }

  function render() {
    sideTabs();
    bar();
    ({ run: tabRun, ranges: tabRanges, accounts: tabAccounts, live: tabLive })[S.tab]();
    kpis();
  }

  // ---- data --------------------------------------------------------------------------------
  function loadRanges() {
    api('/api/otp/ranges').then(function (j) {
      S.rangesErr = j.error ? (j.error === 'no key' ? 'Save your Zenex key on the Run tab to load ranges.' : 'Could not load ranges: ' + j.error) : '';
      S.rangeRows = j.rows || [];
      if (S.mode === 'auto') applyMode();
      bar(); selList();
      if (S.tab === 'ranges') tabRanges();
      sideTabs();
    }).catch(function () {});
  }

  function otpsFromResults() {
    var arr = [];
    var a = S.results.accounts || {};
    Object.keys(a).forEach(function (k) {
      if (a[k].status === 'otp' || a[k].status === 'connected') arr.push({ code: a[k].otp, number: a[k].number, range: a[k].range, email: a[k].email, secs: a[k].secs, resends: a[k].resends, at: a[k].at, when: ago(a[k].at) });
    });
    arr.sort(function (x, y) { return (y.at || 0) - (x.at || 0); });
    S.otps = arr;
  }

  function refresh() {
    Promise.all([api('/api/otp/status'), api('/api/otp/accounts'), api('/api/otp/results')]).then(function (r) {
      S.status = r[0]; S.running = !!r[0].running;
      var brSel = $('otp-br');
      if (brSel && brSel.options[1]) {                    // Real Edge is only selectable when Edge is installed
        var edgeOk = r[0].edge !== false;
        brSel.options[1].disabled = !edgeOk;
        brSel.options[1].textContent = edgeOk ? 'Real Edge' : 'Real Edge (not installed)';
        if (!edgeOk && brSel.value === 'edge') { brSel.value = 'solver'; save('otp_br', 'solver'); }
      } S.accounts = r[1].accounts || []; S.results = r[2];
      otpsFromResults();
      kpis(); sideTabs();
      if (S.tab === 'accounts' || S.tab === 'live') render();
    }).catch(function () {});
  }

  function start(dry) {
    if (!dry && !S.ranges.length) { toast('Pick at least one range first', 'error'); S.tab = 'ranges'; render(); return; }
    var ids = Object.keys(S.sel);
    var body = {
      ranges: S.ranges, dry: !!dry, ids: ids, count: ids.length ? 0 : (load('otp_c', 1) || 0),
      ccStrip: S.cc, workers: load('otp_w', 1), maxResend: load('otp_r', 20), timeout: load('otp_t', 240),
      headless: load('otp_hl', false), browser: load('otp_br', 'solver') === 'edge' ? 'edge' : 'solver', resendFast: load('otp_rs', 'fast') !== 'normal', retry: false, follow: !dry,   // follow always on: new accounts are taken as saved, failed ones retried when idle
     
      nord_rotate: vpnSel() === 'nord', proton_rotate: vpnSel() === 'proton',
      vpn_country: vpnSel() ? rangeCountries().join(',') : ''
    };
    if (!ids.length && !body.count) body.count = 500;
    var n = ids.length || body.count || S.accounts.length;
    var go = function () { send(body, ids); };
    if (!dry) { confirmDialog('This run will request up to <b>' + Math.min(n, S.accounts.length || n) + '</b> Zenex number(s) from <b>' + S.ranges.length + '</b> range(s). Numbers are billed by Zenex.', go); return; }
    go();
  }

  function confirmDialog(html, ok) {
    var m = document.createElement('div');
    m.className = 'otp-modal';
    m.innerHTML = '<div><h3 class="otp-h" style="margin:0">Start run?</h3><div style="font-size:.86rem;line-height:1.5">' + html + '</div>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end"><button class="otp-btn" id="otp-cn" type="button">Cancel</button><button class="otp-btn pri" id="otp-ok" type="button">Start</button></div></div>';
    document.body.appendChild(m);
    var close = function () { try { document.body.removeChild(m); } catch (e) {} };
    m.addEventListener('click', function (e) { if (e.target === m) close(); });
    $('otp-cn').onclick = close;
    $('otp-ok').onclick = function () { close(); ok(); };
    $('otp-ok').focus();
  }

  function send(body, ids) {
    buf.push('> start ' + JSON.stringify({ ranges: body.ranges, dry: body.dry, accounts: ids.length || body.count, workers: body.workers }));
    api('/api/otp/start', body).catch(fail('Start')).then(function (j) {
      if (!j) return;
      if (j.error) { toast(j.error, 'error', 10000); buf.push('! ' + j.error); renderLog(); return; }
      S.tab = 'run'; S.running = true; render(); refresh();
    });
  }

  function trackJob(d) {
    if (d.kind === 'run') { S.jobs = {}; S.jobOrder = []; board(); return; }
    if (!d.email || d.slot == null) return;
    var k = d.slot + ':' + d.email;
    var j = S.jobs[k];
    if (!j || (d.kind === 'start' && j.status != null)) { j = S.jobs[k] = { slot: d.slot, email: d.email, step: 'login', since: Date.now() }; S.jobOrder.push(k); }
    if (d.kind === 'step') { j.step = d.step; if (d.number) j.number = d.number; if (d.range) j.range = d.range; if (d.resends) j.resends = d.resends; }
    if (d.kind === 'start' && d.range) j.range = d.range;
    if (d.kind === 'number') { j.number = d.number; j.range = d.range; }
    if (d.kind === 'otp') { j.status = 'otp'; j.code = d.code; j.secs = d.secs; j.resends = d.resends; j.number = d.number; }
    if (d.kind === 'result') { j.status = d.status; if (d.secs != null) j.secs = d.secs; }
    board();
  }

  function onEvent(d) {
    if (!d || (d.route !== 'otp' && d.engine !== 'otp')) return;
    if (d.type === 'log' && d.message) { buf.push(d.message); renderLog(); }
    if (d.type === 'status') { S.running = !!d.running; kpis(); }
    if (d.type === 'otp_event') {
      trackJob(d);
      if (d.kind === 'otp') { buf.push('OTP ' + d.code + '  ' + d.number + '  (' + d.range + ', ' + d.secs + 's)'); toast('OTP ' + d.code + ' · ' + d.number, 'success', 8000); refresh(); }
      else if (d.kind === 'result') { buf.push('[' + d.email + '] ' + d.status + (d.note ? ' — ' + d.note : '')); refresh(); }
      else if (d.kind === 'number') buf.push('[' + d.email + '] number ' + d.number + ' (' + d.range + ')');
      else if (d.kind === 'finished') { buf.push('— run finished —'); refresh(); }
      renderLog();
    }
    if (d.type === 'loop_stopped') { buf.push('[engine] stopped (code ' + d.exit_code + ')'); S.running = false; kpis(); renderLog(); refresh(); }
  }

  function wire() {
    root.addEventListener('click', function (ev) {
      var t = ev.target.closest('[data-tab]');
      if (t) { S.tab = t.getAttribute('data-tab'); save('otp_tab', S.tab); render(); if (S.tab === 'ranges' && !S.rangeRows.length) loadRanges(); return; }
      var go = ev.target.closest('[data-go]');
      if (go) {
        var g = go.getAttribute('data-go');
        if (g === 'key') { S.tab = 'run'; render(); var k = $('otp-key'); if (k) { k.scrollIntoView({ block: 'center' }); k.focus(); } }
        else { S.tab = g; render(); if (g === 'ranges' && !S.rangeRows.length) loadRanges(); }
        return;
      }
      var cn = ev.target.closest('[data-cnt]');
      if (cn) { var v = parseInt(cn.getAttribute('data-cnt'), 10); $('otp-c').value = v; save('otp_c', v); return; }
      var cp = ev.target.closest('[data-copy]');
      if (cp) { copyText(cp.getAttribute('data-copy'), 'Code copied'); return; }
      var rm = ev.target.closest('[data-rm]');
      if (rm) { S.ranges = S.ranges.filter(function (x) { return x !== rm.getAttribute('data-rm'); }); setRanges(); if (S.tab === 'ranges') tabRanges(); return; }
      if (ev.target.closest('#otp-pick')) { S.tab = 'ranges'; render(); if (!S.rangeRows.length) loadRanges(); return; }
      if (ev.target.closest('#otp-start')) start(false);
      if (ev.target.closest('#otp-dry')) start(true);
      if (ev.target.closest('#otp-stop')) api('/api/otp/stop', {}).then(function () { toast('Stopping…', 'info'); }).catch(fail('Stop'));
    });
    root.addEventListener('change', function (ev) {
      if (ev.target.id === 'otp-cc') { S.cc = ev.target.value; save('otp_cc', S.cc); return; }
      var r = ev.target.getAttribute && ev.target.getAttribute('data-r');
      if (r) { if (S.mode === 'auto') { S.mode = 'manual'; save('otp_mode', 'manual'); }
        S.ranges = ev.target.checked ? S.ranges.concat([r]).filter(function (x, i, a) { return a.indexOf(x) === i; }) : S.ranges.filter(function (x) { return x !== r; }); setRanges(); return; }
      var a = ev.target.getAttribute && ev.target.getAttribute('data-a');
      if (a) { if (ev.target.checked) S.sel[a] = 1; else delete S.sel[a]; tabAccounts(); }
    });
  }

  function boot() {
    root = $('otp-root');
    if (!root) return;
    S.tab = load('otp_tab', 'run');
    S.ranges = load('otp_ranges', []);
    S.mode = load('otp_mode', 'manual'); S.traf = load('otp_f_traf', 'All'); S.ctry = load('otp_f_ctry', 'All');
    S.svc = load('otp_f_svc', 'ALL'); S.cc = load('otp_cc', ''); S.custom = load('otp_custom', []);
    var go = function () { shell(); wire(); render(); refresh(); loadRanges(); vpnLoadPools(); };
    fetch('/api/build-mode').then(function (r) { return r.json(); }).then(function (m) {
      if (m) { VPN_OFF.nord = m.nord_rotate === false; VPN_OFF.proton = m.proton_rotate === false; }
    }).catch(function () {}).then(go);
    NovaPoolPanel.subscribe(onEvent, 'otp');
    setInterval(function () {
      var nodes = document.querySelectorAll('.otp-t[data-t]');
      for (var i = 0; i < nodes.length; i++) { var t = parseInt(nodes[i].getAttribute('data-t'), 10); if (t) nodes[i].textContent = Math.round((Date.now() - t) / 1000) + 's'; }
    }, 1000);
    poll = setInterval(function () { if (root.offsetParent) refresh(); }, 6000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
