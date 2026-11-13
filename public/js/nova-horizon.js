/* nova-horizon.js — "Horizon" panel (sidebar → TOOLS).
 *
 * Turns EXISTING Meta-list accounts into Meta Horizon profiles (profile, Private, starter avatar) from their
 * saved session — no password typed. Runs horizon_lab.py as its own process.
 * API: /api/horizon/*  (status, accounts, start, stop)  · SSE tag: route/engine "horizon".
 */
(function () {
  'use strict';

  var root = null;
  var esc = NovaPoolPanel.esc, toast = NovaPoolPanel.toast, buf = NovaPoolPanel.logBuffer(600);
  var S = { running: false, accounts: [], sel: {}, q: '', f: 'todo', headless: true, count: 5, workers: 5, cur: '' };

  function $(id) { return document.getElementById(id); }
  function load(k, d) { try { var v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } }
  function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function api(url, body) {
    var opt = body === undefined ? { cache: 'no-store' } :
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    return fetch(url, opt).then(function (r) { return r.json(); });
  }

  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">' +
        '<div><h1 style="display:flex;align-items:center;gap:10px;"><i class="fa-solid fa-vr-cardboard" style="color:#a78bfa;"></i> Horizon ' +
        '<span class="nav-pill nav-pill--tool" style="background:rgba(167,139,250,.18);color:#c4b5fd;">TOOLS</span></h1>' +
        '<p>Existing Meta-list accounts → Meta Horizon profile (Private, starter avatar). Logs in from the saved session — no password typed.</p></div>' +
        '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">' +
          '<label style="display:flex;align-items:center;gap:6px;" title="Run the browser without a window"><span class="muted">Headless</span>' +
            '<label class="switch"><input type="checkbox" id="hz-headless"><span class="slider"></span></label></label>' +
          '<label style="display:flex;align-items:center;gap:6px;" title="Accounts running at the same time. With nothing ticked it keeps going through the whole list (newest first) until you press Stop; ticked rows run once and stop."><span class="muted">Accounts</span>' +
            '<input type="number" id="hz-count" min="1" max="500" style="width:62px;padding:4px 6px;border-radius:6px;border:1px solid var(--border,#333);background:transparent;color:inherit;"></label>' +
          '<button class="btn btn-primary" id="hz-start"><i class="fa-solid fa-play"></i> Start</button>' +
        '</div></div>' +
      '<div id="hz-kpis" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:14px 0;"></div>' +
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px;">' +
        '<input id="hz-q" placeholder="search name / email" style="flex:1;min-width:180px;padding:6px 10px;border-radius:8px;border:1px solid var(--border,#333);background:transparent;color:inherit;">' +
        '<select id="hz-f" style="padding:6px 8px;border-radius:8px;border:1px solid var(--border,#333);background:transparent;color:inherit;">' +
          '<option value="todo">Without Horizon</option><option value="done">With Horizon</option><option value="all">All</option></select>' +
        '<button class="btn btn-secondary btn-sm" id="hz-all">Tick shown</button>' +
        '<button class="btn btn-secondary btn-sm" id="hz-none">Clear ticks</button>' +
      '</div>' +
      '<div style="max-height:360px;overflow:auto;border:1px solid var(--border,#333);border-radius:10px;"><table class="insta-table" style="width:100%;">' +
        '<thead><tr><th style="width:34px;"></th><th>Name</th><th>Email</th><th>Horizon</th></tr></thead><tbody id="hz-rows"></tbody></table></div>' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin:14px 0 6px;"><strong>Log</strong>' +
        '<button class="btn btn-secondary btn-sm" id="hz-clearlog">Clear</button></div>' +
      '<pre id="hz-log" style="max-height:260px;overflow:auto;padding:10px;border-radius:10px;background:rgba(0,0,0,.25);font-size:.78rem;white-space:pre-wrap;"></pre>';
    $('hz-headless').checked = S.headless;
    $('hz-count').value = S.count;
    $('hz-f').value = S.f;
  }

  function kpis() {
    var done = S.accounts.filter(function (a) { return a.horizon_connected; }).length;
    var todo = S.accounts.filter(function (a) { return !a.horizon_connected && a.has_session; }).length;
    var card = function (label, val, sub, color) {
      return '<div class="insta-stat-card" style="border-left:3px solid ' + color + ';padding:10px 14px;border-radius:10px;background:rgba(255,255,255,.03);">' +
        '<div class="muted" style="font-size:.72rem;letter-spacing:.06em;">' + label + '</div>' +
        '<div style="font-size:1.8rem;font-weight:700;font-family:monospace;">' + val + '</div>' +
        '<div class="muted" style="font-size:.72rem;">' + sub + '</div></div>';
    };
    $('hz-kpis').innerHTML =
      card('META LIST', S.accounts.length, 'MetaCreated accounts', '#818cf8') +
      card('WITH HORIZON', done, 'profile connected', '#a78bfa') +
      card('READY', todo, 'saved session, no Horizon yet', '#4ade80') +
      card('ENGINE', S.running ? 'running' : 'idle', S.running && S.cur ? esc(S.cur) : 'idle', S.running ? '#fbbf24' : '#64748b');
    var b = $('hz-start');
    b.innerHTML = S.running ? '<i class="fa-solid fa-stop"></i> Stop' : '<i class="fa-solid fa-play"></i> Start';
  }

  function shown() {
    var q = S.q.toLowerCase().trim();
    return S.accounts.filter(function (a) {
      if (S.f === 'todo' && a.horizon_connected) return false;
      if (S.f === 'done' && !a.horizon_connected) return false;
      return !q || (String(a.name || '') + ' ' + String(a.email || '')).toLowerCase().indexOf(q) >= 0;
    });
  }

  function rows() {
    var list = shown();
    $('hz-rows').innerHTML = list.length ? list.map(function (a) {
      var h = a.horizon_connected
        ? '<span style="color:#a78bfa;"><i class="fa-solid fa-vr-cardboard"></i> ' + (a.horizon_username ? '@' + esc(a.horizon_username) : 'connected') + '</span>'
        : (a.horizon_status ? '<span style="color:#f87171;" title="' + esc(a.horizon_status) + '">failed</span>'
          : (a.has_session ? '<span class="muted">—</span>' : '<span class="muted" title="no saved session file">no session</span>'));
      return '<tr><td><input type="checkbox" data-a="' + esc(a.id) + '"' + (S.sel[a.id] ? ' checked' : '') +
        (a.horizon_connected || !a.has_session ? ' disabled' : '') + '></td><td>' + esc(a.name || '—') + '</td><td class="mono">' +
        esc(a.email || '') + '</td><td>' + h + '</td></tr>';
    }).join('') : '<tr><td colspan="4" class="muted" style="padding:14px;">nothing here</td></tr>';
  }

  function renderLog() { var el = $('hz-log'); if (el) { el.textContent = buf.text(); el.scrollTop = el.scrollHeight; } }

  function refresh() {
    return Promise.all([api('/api/horizon/status'), api('/api/horizon/accounts')]).then(function (r) {
      S.running = !!(r[0] && r[0].running);
      S.accounts = (r[1] && r[1].accounts) || [];
      kpis(); rows();
    }).catch(function () {});
  }

  function start() {
    var ids = Object.keys(S.sel);
    api('/api/horizon/start', { ids: ids, workers: Math.min(10, ids.length || S.count), headless: S.headless }).then(function (r) {
      if (r && r.status === 'SUCCESS') { S.running = true; buf.push('— started (' + (ids.length ? ids.length + ' ticked' : S.count + ' at a time, until stopped') + '' + (S.headless ? ', headless' : ', headed') + ') —'); S.sel = {}; kpis(); renderLog(); }
      else toast((r && r.error) || 'Could not start.', 'error', 8000);
    });
  }
  function stop() { api('/api/horizon/stop', {}).then(function () { toast('Stopping…', 'info'); }); }

  function wire() {
    root.addEventListener('click', function (ev) {
      var t = ev.target.closest && ev.target.closest('button');
      if (!t) return;
      if (t.id === 'hz-start') { S.running ? stop() : start(); }
      else if (t.id === 'hz-all') { shown().forEach(function (a) { if (!a.horizon_connected && a.has_session) S.sel[a.id] = 1; }); rows(); }
      else if (t.id === 'hz-none') { S.sel = {}; rows(); }
      else if (t.id === 'hz-clearlog') { buf.clear(); renderLog(); }
    });
    root.addEventListener('change', function (ev) {
      var el = ev.target;
      if (el.id === 'hz-headless') { S.headless = el.checked; save('hz_headless', S.headless); }
      else if (el.id === 'hz-count') { S.count = Math.max(1, Math.min(500, parseInt(el.value, 10) || 5)); save('hz_count', S.count); }
      else if (el.id === 'hz-f') { S.f = el.value; save('hz_f', S.f); rows(); }
      else if (el.getAttribute && el.getAttribute('data-a')) { if (el.checked) S.sel[el.getAttribute('data-a')] = 1; else delete S.sel[el.getAttribute('data-a')]; }
    });
    root.addEventListener('input', function (ev) { if (ev.target.id === 'hz-q') { S.q = ev.target.value; rows(); } });
  }

  function onEvent(d) {
    if (!d || (d.route !== 'horizon' && d.engine !== 'horizon')) return;
    if (d.type === 'log' && d.message) { buf.push(d.message); renderLog(); }
    if (d.type === 'status') { S.running = !!d.running; if (!d.running) { S.cur = ''; buf.push('— run ended —'); renderLog(); refresh(); } kpis(); }
    if (d.type === 'horizon_event') {
      if (d.kind === 'account') { S.cur = 'account #' + (d.n || '?') + ' started'; kpis(); }
      else if (d.kind === 'result') { toast(d.ok ? 'Horizon connected' + (d.username ? ' @' + d.username : '') : 'Horizon failed' + (d.note ? ': ' + d.note : ''), d.ok ? 'success' : 'error', 5000); refresh(); }
    }
  }

  function boot() {
    root = $('horizon-root');
    if (!root) return;
    S.headless = load('hz_headless', true);
    S.count = load('hz_count', 5);
    S.f = load('hz_f', 'todo');
    shell(); wire(); kpis(); refresh();
    NovaPoolPanel.subscribe(onEvent, 'horizon');
    setInterval(function () { if (root.offsetParent) refresh(); }, 8000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
