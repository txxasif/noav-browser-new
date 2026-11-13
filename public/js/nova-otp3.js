/* nova-otp3.js — "OTP Lab v3" (Meta-list pipeline + TG-bot numbers).
 *
 * Same visual grammar as the Meta Creator panel: page-title-box → insta-stats-grid →
 * card-panel/creator-panel/creator-grid → log-container.
 * Bulk everywhere: select all accounts, numbers-per-account, TG-account set, get|bulk.
 * API: /api/otp/* with source=tg
 */
(function () {
  'use strict';

  var root = null, timer = null;
  var S = {
    accounts: [], picked: {}, q: '', showNumbered: false,
    running: false, rows: {}, log: [], status: 'idle',
    tg: 'all', mode: 'get', count: 1, perAccount: 1,
    workers: 2, maxResend: 20, timeout: 240, vpn: 'off', headless: false,
  };
  var NP = window.NovaPoolPanel || {};
  var esc = NP.esc || function (s) { return String(s == null ? '' : s); };
  var toast = NP.toast || function (m) { console.log(m); };

  function $(id) { return document.getElementById(id); }
  function api(p, o) {
    return fetch(p, Object.assign({ headers: { 'Content-Type': 'application/json' } }, o || {}))
      .then(function (r) { return r.json().catch(function () { return {}; }); });
  }
  function selIds() { return Object.keys(S.picked).filter(function (k) { return S.picked[k] !== false; }); }

  function statCard(label, role, sub, color) {
    return '<div class="insta-stat-card">' +
      '<span class="insta-stat-label" style="color:' + color + '">' + label + '</span>' +
      '<span class="insta-stat-value" style="color:' + color + '" data-role="' + role + '">0</span>' +
      '<span class="insta-stat-sub" data-role="' + role + '-sub">' + sub + '</span></div>';
  }

  function shell() {
    var ids = selIds();
    var list = S.accounts.filter(function (a) {
      if (!S.showNumbered && a.connected) return false;      // a number is already attached -> not a candidate
      if (!S.q) return true;
      return (a.email || '').toLowerCase().indexOf(S.q.toLowerCase()) >= 0 ||
             (a.id || '').toLowerCase().indexOf(S.q.toLowerCase()) >= 0;
    });
    var rows = list.map(function (a) {
      var on = S.picked[a.id] !== false;
      return '<label class="creator-col-option" style="display:flex;gap:.45rem;align-items:center;padding:.3rem .45rem;border:1px solid var(--border-color);border-radius:8px;background:var(--bg-card);">' +
        '<input type="checkbox" data-acc="' + esc(a.id) + '"' + (on ? ' checked' : '') + '>' +
        '<span style="font-size:.78rem">' + esc(a.email) + '</span>' +
        '<span style="opacity:.55;font-size:.7rem;margin-left:auto">' + esc(a.number || '—') + '</span></label>';
    }).join('') || '<div class="creator-option-hint">no account matches</div>';

    return '' +
    '<div class="page-title-box"><div class="page-title-row">' +
      '<div><h2><i class="fa-solid fa-key-skeleton" style="color:#a78bfa;"></i> OTP Lab v3</h2>' +
      '<p>Meta list &rarr; Account Center &rarr; add mobile number &rarr; number from the <strong>TG bot</strong> &rarr; code from its DM. ' +
      'Verified back against Contact info; the account is then marked as having a number.</p></div>' +
      '<div class="page-title-actions">' +
        '<button type="button" class="btn btn-secondary btn-sm" id="otp3-copylog"><i class="fa-solid fa-copy"></i> Copy log</button>' +
        '<button type="button" class="btn btn-secondary btn-sm" id="otp3-clearlog"><i class="fa-solid fa-eraser"></i> Clear log</button>' +
        '<button type="button" class="btn btn-primary btn-sm" id="otp3-start"' + (S.running ? ' style="display:none"' : '') + '><i class="fa-solid fa-play"></i> Start</button>' +
        '<button type="button" class="btn btn-danger btn-sm" id="otp3-stop"' + (S.running ? '' : ' style="display:none"') + '><i class="fa-solid fa-stop"></i> Stop</button>' +
      '</div>' +
    '</div></div>' +

    '<div class="insta-stats-grid">' +
      statCard('Meta list', 'total', 'accounts available', '#a5b4fc') +
      statCard('Selected', 'sel', 'queued for this run', '#22d3ee') +
      statCard('With number', 'done', 'connected in Account Center', '#4ade80') +
      statCard('Engine', 'state', 'idle', '#f59e0b') +
    '</div>' +

    '<div class="card-panel creator-panel">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:.5rem;margin-bottom:.6rem;flex-wrap:wrap;">' +
        '<div style="font-weight:700;">Accounts <span class="creator-option-hint">' +
          (S.showNumbered ? 'all accounts (numbered ones included)' : 'only accounts WITHOUT a number') + '</span></div>' +
        '<div style="display:flex;gap:.4rem;align-items:center;">' +
          '<input id="otp3-q" class="form-control" style="width:180px;height:30px;font-size:.78rem" placeholder="filter email…" value="' + esc(S.q) + '">' +
          '<button class="btn btn-secondary btn-sm" id="otp3-all">All</button>' +
          '<button class="btn btn-secondary btn-sm" id="otp3-none">None</button>' +
          '<button class="btn btn-secondary btn-sm" id="otp3-toggle" title="Show accounts that already have a number">' +
            (S.showNumbered ? 'Hide numbered' : 'Show numbered') + '</button>' +
        '</div>' +
      '</div>' +
      '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:.4rem;max-height:250px;overflow:auto;">' + rows + '</div>' +
    '</div>' +

    '<div class="card-panel creator-panel">' +
      '<div style="font-weight:700;margin-bottom:.6rem;">Run</div>' +
      '<div class="creator-grid">' +
        '<div class="creator-field"><label>Numbers per account <span class="creator-option-hint">bulk add, 1–5</span></label>' +
          '<input id="otp3-npa" class="form-control" type="number" min="1" max="5" value="' + S.perAccount + '"></div>' +
        '<div class="creator-field"><label>TG accounts</label>' +
          '<select id="otp3-tg" class="form-control">' +
            '<option value="all"' + (S.tg === 'all' ? ' selected' : '') + '>All tg_1…tg_6 (round-robin)</option>' +
            ['tg_1','tg_2','tg_3','tg_4','tg_5','tg_6'].map(function (t) {
              return '<option value="' + t + '"' + (S.tg === t ? ' selected' : '') + '>' + t + ' only</option>';
            }).join('') + '</select></div>' +
        '<div class="creator-field"><label>Number mode</label>' +
          '<select id="otp3-mode" class="form-control">' +
            '<option value="get"' + (S.mode === 'get' ? ' selected' : '') + '>Get — Change Number</option>' +
            '<option value="bulk"' + (S.mode === 'bulk' ? ' selected' : '') + '>Bulk — batch file (5–20)</option>' +
          '</select></div>' +
        '<div class="creator-field"><label>Numbers per request</label>' +
          '<input id="otp3-count" class="form-control" type="number" min="1" max="20" value="' + S.count + '"></div>' +
        '<div class="creator-field"><label>Workers</label>' +
          '<input id="otp3-workers" class="form-control" type="number" min="1" max="6" value="' + S.workers + '"></div>' +
        '<div class="creator-field"><label>Max resend</label>' +
          '<input id="otp3-resend" class="form-control" type="number" min="0" max="60" value="' + S.maxResend + '"></div>' +
        '<div class="creator-field"><label>Timeout (s)</label>' +
          '<input id="otp3-timeout" class="form-control" type="number" min="60" max="900" value="' + S.timeout + '"></div>' +
        '<div class="creator-field"><label>VPN rotate</label>' +
          '<select id="otp3-vpn" class="form-control">' +
            '<option value="off"' + (S.vpn === 'off' ? ' selected' : '') + '>Off</option>' +
            '<option value="nord"' + (S.vpn === 'nord' ? ' selected' : '') + '>NordVPN — Italy</option>' +
            '<option value="proton"' + (S.vpn === 'proton' ? ' selected' : '') + '>ProtonVPN — Italy</option>' +
          '</select></div>' +
        '<div class="creator-field creator-field--switch"><label>Headless</label>' +
          '<label class="switch"><input type="checkbox" id="otp3-headless"' + (S.headless ? ' checked' : '') + '><span class="slider"></span></label></div>' +
      '</div>' +
      '<div class="creator-service-note" style="margin-top:.6rem;">' +
        '<i class="fa-solid fa-circle-info" style="color:#a78bfa;"></i> ' +
        'Meta throttles after a few adds in a row — on “temporary error sending your confirmation text” the account stops and the next one starts.' +
      '</div>' +
    '</div>' +

    '<div class="card-panel creator-panel">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;">' +
        '<div style="font-weight:700;">Results</div>' +
        '<button class="btn btn-secondary btn-sm" id="otp3-copyres"><i class="fa-solid fa-copy"></i> Copy</button>' +
      '</div>' +
      '<div style="max-height:280px;overflow:auto;"><table style="width:100%;font-size:.78rem;border-collapse:collapse;">' +
        '<thead><tr style="text-align:left;color:var(--text-dim)"><th>account</th><th>number</th><th>status</th><th>when</th></tr></thead>' +
        '<tbody id="otp3-tbody">' + rowsHtml() + '</tbody></table></div>' +
    '</div>' +

    '<div class="card-panel creator-panel">' +
      '<div style="font-weight:700;margin-bottom:.6rem;">Log</div>' +
      '<div class="log-container" id="otp3-log" style="height:240px;overflow:auto;font-family:ui-monospace,monospace;font-size:.76rem"></div>' +
    '</div>';
  }

  function rowsHtml() {
    var keys = Object.keys(S.rows || {});
    if (!keys.length) return '<tr><td colspan="4" style="padding:.6rem;opacity:.5">no results yet</td></tr>';
    return keys.reverse().map(function (k) {
      var r = S.rows[k] || {};
      var ok = r.status === 'connected';
      var when = r.at ? new Date(r.at * 1000).toLocaleTimeString() : '';
      return '<tr style="border-top:1px solid var(--border-color)">' +
        '<td style="padding:.35rem .3rem">' + esc(r.email || k) + '</td>' +
        '<td style="padding:.35rem .3rem">' + esc(r.number || '—') + '</td>' +
        '<td style="padding:.35rem .3rem;color:' + (ok ? '#4ade80' : 'var(--text-dim)') + '">' + esc(r.status || '') + '</td>' +
        '<td style="padding:.35rem .3rem;opacity:.6">' + esc(when) + '</td></tr>';
    }).join('');
  }

  function readForm() {
    var g = function (id) { var e = $(id); return e ? e.value : ''; };
    S.perAccount = parseInt(g('otp3-npa'), 10) || 1;
    S.tg = g('otp3-tg') || 'all';
    S.mode = g('otp3-mode') || 'get';
    S.count = parseInt(g('otp3-count'), 10) || 1;
    S.workers = parseInt(g('otp3-workers'), 10) || 2;
    S.maxResend = parseInt(g('otp3-resend'), 10) || 20;
    S.timeout = parseInt(g('otp3-timeout'), 10) || 240;
    S.vpn = g('otp3-vpn') || 'off';
    S.headless = !!($('otp3-headless') && $('otp3-headless').checked);
    S.q = g('otp3-q') || '';
  }

  function stats(d) {
    var q = function (role) { return root && root.querySelector('[data-role="' + role + '"]'); };
    var put = function (role, v, sub) {
      var e = q(role); if (e) e.textContent = v;
      if (sub !== undefined) { var s = q(role + '-sub'); if (s) s.textContent = sub; }
    };
    put('total', S.accounts.length, 'accounts in the Meta list');
    put('sel', selIds().length, 'queued for this run');
    var done = Object.keys(S.rows || {}).filter(function (k) { return (S.rows[k] || {}).status === 'connected'; }).length;
    put('done', done, 'connected in Account Center');
    put('state', S.running ? 'RUNNING' : 'IDLE', S.running ? 'working…' : 'idle');
  }

  function render() {
    if (!root) return;
    root.innerHTML = shell();
    stats(null);

    $('otp3-start').onclick = function () {
      readForm();
      var ids = selIds().filter(function (id) {
        if (S.showNumbered) return true;
        var a = S.accounts.filter(function (x) { return x.id === id; })[0];
        return a && !a.connected;
      });
      if (!ids.length) return toast('no account without a number selected');
      api('/api/otp/start', {
        method: 'POST',
        body: JSON.stringify({
          source: 'tg', desktop: true, tgSession: S.tg, tgMode: S.mode, tgCount: S.count,
          numbersPerAccount: S.perAccount, ids: ids, workers: S.workers,
          maxResend: S.maxResend, timeout: S.timeout, headless: S.headless,
          vpn: S.vpn, vpnCountry: 'IT',
        }),
      }).then(function (r) {
        if (r && r.error) return toast(r.error);
        S.running = true; render(); poll();
      });
    };
    $('otp3-stop').onclick = function () {
      api('/api/otp/stop', { method: 'POST', body: '{}' }).then(function () { S.running = false; render(); });
    };
    var candidates = function () { return S.accounts.filter(function (a) { return S.showNumbered || !a.connected; }); };
    $('otp3-all').onclick = function () { candidates().forEach(function (a) { S.picked[a.id] = true; }); render(); };
    $('otp3-none').onclick = function () { candidates().forEach(function (a) { S.picked[a.id] = false; }); render(); };
    $('otp3-toggle').onclick = function () { S.showNumbered = !S.showNumbered; render(); };
    var q = $('otp3-q');
    if (q) q.oninput = function () { S.q = q.value; render(); q.focus(); };

    root.querySelectorAll('input[data-acc]').forEach(function (cb) {
      cb.onchange = function () { S.picked[cb.getAttribute('data-acc')] = cb.checked; stats(null); };
    });

    var copy = function (t) { try { navigator.clipboard.writeText(t); toast('copied'); } catch (e) { toast('copy failed'); } };
    $('otp3-copylog').onclick = function () { copy((S.log || []).join('\n')); };
    $('otp3-copyres').onclick = function () {
      copy(Object.keys(S.rows || {}).map(function (k) {
        var r = S.rows[k] || {}; return [r.email || k, r.number || '', r.status || ''].join(',');
      }).join('\n'));
    };
    $('otp3-clearlog').onclick = function () { S.log = []; var l = $('otp3-log'); if (l) l.innerHTML = ''; };
  }

  function poll() {
    api('/api/otp/status').then(function (d) {
      if (!d) return;
      var was = S.running;
      S.running = !!d.running;
      S.log = d.log || S.log || [];
      if (d.results && d.results.accounts) S.rows = d.results.accounts;
      var log = $('otp3-log');
      if (log) { log.innerHTML = S.log.map(function (l) { return '<div>' + esc(l) + '</div>'; }).join(''); log.scrollTop = log.scrollHeight; }
      var tb = $('otp3-tbody'); if (tb) tb.innerHTML = rowsHtml();
      stats(d);
      if (was !== S.running) render();
    });
  }

  function init() {
    root = $('otp3-root');
    if (!root) return;
    api('/api/otp/accounts').then(function (d) {
      S.accounts = (d && d.accounts) || [];
      S.accounts.forEach(function (a) { if (S.picked[a.id] === undefined) S.picked[a.id] = !a.connected; });
      render(); poll();
      if (timer) clearInterval(timer);
      timer = setInterval(poll, 2500);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  window.addEventListener('nova:view-changed', function (e) {
    if (e && e.detail && e.detail.viewId === 'view-otp3') init();
  });
})();
