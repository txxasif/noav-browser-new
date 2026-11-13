/* nova-proxy.js — "Proxy" panel (sidebar → TOOLS).
 *
 * Pool used by the emulator creators (best → idlest → not rate-limited first).
 * API: GET /api/igv2/proxies · POST /api/igv2/proxies {text} · POST /api/igv2/proxies/probe {id|all}
 *      POST /api/igv2/proxies/remove {id}
 *
 * UI rules: status + data used are the story; no attempt counters, no per-status noise.
 */
(function () {
  'use strict';

  var root = null, esc = NovaPoolPanel.esc, toast = NovaPoolPanel.toast;
  var S = { proxies: [], summary: {}, f: 'all', q: '', busy: {}, addOpen: false };

  var STATUS = {
    ok:      { label: 'Ready',    color: '#4ade80' },
    unknown: { label: 'Unknown',  color: '#94a3b8' },
    balance: { label: 'No quota', color: '#f87171' },
    auth:    { label: 'Auth fail', color: '#f87171' },
    down:    { label: 'Down',     color: '#f87171' }
  };

  function $(id) { return document.getElementById(id); }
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
  function geoOf(p) {
    var m = String(p.user || '').match(/-(?:country|region)-([A-Za-z]{2})/);
    return m ? m[1].toUpperCase() : '';
  }
  function hostOf(p) {
    // keep the gateway distinguishable: h143.xyz vs rotgb.trustsource.live
    return String(p.host || '').replace(/^proxy\./, '');
  }
  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json(); });
  }

  /* ---------------------------------------------------------------- shell */
  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;">' +
        '<div>' +
          '<h1 style="display:flex;align-items:center;gap:10px;margin:0;">' +
            '<i class="fa-solid fa-network-wired" style="color:#60a5fa;"></i> Proxy' +
            '<span class="nav-pill nav-pill--tool" style="background:rgba(96,165,250,.18);color:#93c5fd;">POOL</span></h1>' +
          '<p class="muted" style="margin:6px 0 0;font-size:.82rem;">Exit pool for the creators — the engine takes the best, least-used, not-rate-limited proxy first.</p>' +
        '</div>' +
        '<div style="display:flex;gap:8px;">' +
          '<button class="btn btn-secondary btn-sm" id="px-toggle-add"><i class="fa-solid fa-plus"></i> Add</button>' +
          '<button class="btn btn-primary btn-sm" id="px-probe"><i class="fa-solid fa-rotate"></i> Test all</button>' +
        '</div>' +
      '</div>' +

      '<div id="px-kpis" class="px-kpis"></div>' +

      '<div id="px-add-wrap" class="card-panel" style="display:none;margin:14px 0;">' +
        '<h3 class="panel-header" style="margin:0 0 10px;"><i class="fa-solid fa-plus" style="color:#4ade80;"></i> Add proxies</h3>' +
        '<textarea id="px-text" class="form-control" rows="3" spellcheck="false" ' +
          'placeholder="one per line — host:port:user:pass"' +
          ' style="font-family:var(--font-mono);font-size:.78rem;"></textarea>' +
        '<div style="display:flex;gap:10px;align-items:center;margin-top:10px;">' +
          '<button id="px-add" type="button" class="btn btn-primary btn-sm"><i class="fa-solid fa-check"></i> Add &amp; test</button>' +
          '<span class="muted" id="px-msg" style="font-size:.78rem;"></span>' +
        '</div>' +
      '</div>' +

      '<div class="px-toolbar">' +
        '<div class="px-search"><i class="fa-solid fa-magnifying-glass"></i>' +
          '<input id="px-q" placeholder="Search host or user"></div>' +
        '<div class="px-seg" id="px-f">' +
          '<button data-f="all" class="on">All</button>' +
          '<button data-f="usable">Ready</button>' +
          '<button data-f="cooling">Cooling</button>' +
          '<button data-f="bad">Failed</button>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel px-table-wrap"><div id="px-list"><span class="muted">Loading…</span></div></div>';
  }

  /* ---------------------------------------------------------------- kpis */
  function kpis() {
    var t = S.summary || {}, list = S.proxies || [];
    var used = t.bytes || list.reduce(function (a, p) { return a + ((p.stats || {}).bytes || 0); }, 0);
    var maxP = list.reduce(function (a, p) { return Math.max(a, (p.stats || {}).bytes || 0); }, 0);
    var top = list.slice().sort(function (a, b) { return ((b.stats || {}).bytes || 0) - ((a.stats || {}).bytes || 0); })[0];
    var card = function (label, val, sub, color) {
      return '<div class="px-kpi" style="--c:' + color + '">' +
        '<span class="px-kpi__label">' + label + '</span>' +
        '<span class="px-kpi__val">' + val + '</span>' +
        '<span class="px-kpi__sub">' + sub + '</span></div>';
    };
    $('px-kpis').innerHTML =
      card('IN POOL', t.proxies || list.length, 'credentials', '#60a5fa') +
      card('READY', t.usable || 0, 'passing right now', '#4ade80') +
      card('COOLING', t.cooling || 0, 'rate-limited', '#fbbf24') +
      card('DATA USED', fmtBytes(used), list.length + ' proxies in total', '#f472b6') +
      card('HEAVIEST', top && maxP ? fmtBytes(maxP) : '—', top && maxP ? hostOf(top) : 'nothing used yet', '#a78bfa');
  }

  /* ---------------------------------------------------------------- table */
  function shown() {
    var q = S.q.toLowerCase().trim();
    return S.proxies.filter(function (p) {
      if (S.f === 'usable' && !(p.status === 'ok' && !p.cooldown_left)) return false;
      if (S.f === 'cooling' && !p.cooldown_left) return false;
      if (S.f === 'bad' && ['balance', 'auth', 'down'].indexOf(p.status) < 0) return false;
      return !q || (String(p.host) + ' ' + String(p.user)).toLowerCase().indexOf(q) >= 0;
    });
  }

  function render() {
    var box = $('px-list');
    if (!S.proxies.length) {
      box.innerHTML = '<div class="px-empty"><i class="fa-solid fa-plug-circle-xmark"></i>' +
        '<div>No proxies yet. Without one the creators run direct.</div></div>';
      return;
    }
    var rows = shown();
    if (!rows.length) { box.innerHTML = '<div class="px-empty"><div>Nothing matches this filter.</div></div>'; return; }

    var total = S.proxies.reduce(function (a, p) { return a + ((p.stats || {}).bytes || 0); }, 0) || 1;

    box.innerHTML =
      '<table class="px-table"><thead><tr>' +
        '<th>Status</th><th>Proxy</th><th class="ta-r">Data used</th>' +
        '<th>Checked</th><th>Last used</th><th style="width:84px;"></th>' +
      '</tr></thead><tbody>' + rows.map(function (p) {
        var st = p.stats || {}, bytes = st.bytes || 0;
        var share = Math.round(1000 * bytes / total) / 10;
        var s = STATUS[p.status] || STATUS.unknown;
        var busy = S.busy[p.id];
        var cool = p.cooldown_left ? '<span class="px-chip px-chip--warn">cooling ' + Math.ceil(p.cooldown_left / 60) + 'm</span>' : '';
        return '<tr>' +
          '<td><span class="px-state"><i style="background:' + s.color + '"></i>' + s.label + '</span>' + cool + '</td>' +
          '<td><div class="px-host"><span class="mono">' + esc(hostOf(p)) + ':' + esc(p.port) + '</span></div>' +
              '<div class="px-user mono">' + esc(p.user) + '</div></td>' +
          '<td class="ta-r"><div class="px-data">' + fmtBytes(bytes) + '</div>' +
              '<div class="px-share">' + share + '% of pool</div></td>' +
          '<td class="muted">' + (busy ? '<span class="px-checking"><i class="fa-solid fa-circle-notch fa-spin"></i> checking</span>' : fmtAgo(p.checked_at)) + '</td>' +
          '<td class="muted">' + fmtAgo(p.last_used) + '</td>' +
          '<td class="ta-r"><div class="px-actions">' +
            '<button class="px-icon" data-pxtest="' + esc(p.id) + '" title="Test now"' + (busy ? ' disabled' : '') + '><i class="fa-solid fa-rotate"></i></button>' +
            '<button class="px-icon px-icon--danger" data-pxdel="' + esc(p.id) + '" title="Remove"><i class="fa-solid fa-trash"></i></button>' +
          '</div></td></tr>';
      }).join('') + '</tbody></table>';
  }

  /* ---------------------------------------------------------------- data */
  function load() {
    return fetch('/api/igv2/proxies', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && d.proxies) { S.proxies = d.proxies; S.summary = d.summary || {}; kpis(); render(); }
      })
      .catch(function () {});
  }
  function msg(t) { var m = $('px-msg'); if (m) m.textContent = t || ''; }

  function probe(id) {
    S.busy[id === 'all' ? 'all' : id] = true;
    if (id !== 'all') S.proxies.forEach(function (p) { if (p.id === id) S.busy[id] = true; });
    render();
    return post('/api/igv2/proxies/probe', { id: id })
      .then(function () { delete S.busy[id]; delete S.busy.all; return load(); })
      .catch(function () { delete S.busy[id]; delete S.busy.all; render(); });
  }

  /* ---------------------------------------------------------------- wire */
  function wire() {
    root.addEventListener('click', function (ev) {
      var seg = ev.target.closest && ev.target.closest('#px-f button');
      if (seg) {
        S.f = seg.dataset.f;
        Array.prototype.forEach.call(root.querySelectorAll('#px-f button'), function (b) { b.classList.toggle('on', b === seg); });
        render();
        return;
      }
      var b = ev.target.closest && ev.target.closest('button');
      if (!b) return;
      if (b.id === 'px-toggle-add') {
        S.addOpen = !S.addOpen;
        $('px-add-wrap').style.display = S.addOpen ? '' : 'none';
      } else if (b.id === 'px-add') {
        var ta = $('px-text'), text = ta.value.trim();
        if (!text) { toast('Paste at least one proxy line', 'warning'); return; }
        msg('adding + testing…');
        post('/api/igv2/proxies', { text: text }).then(function (j) {
          msg('added ' + (j.added || 0) + ' · duplicates ' + (j.duplicate || 0) + ' · invalid ' + (j.invalid || 0));
          if (j.added) ta.value = '';
          load();
        }).catch(function (e) { msg('failed: ' + e); });
      } else if (b.id === 'px-probe') {
        msg('testing the whole pool…');
        probe('all').then(function () { msg('pool tested'); });
      } else if (b.dataset.pxdel) {
        if (confirm('Remove this proxy from the pool?')) {
          post('/api/igv2/proxies/remove', { id: b.dataset.pxdel }).then(function () { load(); });
        }
      } else if (b.dataset.pxtest) {
        probe(b.dataset.pxtest);
      }
    });
    root.addEventListener('input', function (ev) { if (ev.target.id === 'px-q') { S.q = ev.target.value; render(); } });
  }

  function boot() {
    root = $('proxy-root');
    if (!root) return;
    shell(); wire(); kpis(); load();
    setInterval(function () { if (root.offsetParent) load(); }, 6000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
