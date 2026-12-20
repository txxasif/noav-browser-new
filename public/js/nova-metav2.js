/* nova-metav2.js — "Meta Creator - v2" panel (Meta AI login: phone + password + 2FA TOTP).
 *
 * Engine call: POST /api/metav2/start { phone, password, totp, headless, holdSeconds }
 * SSE route tag: metav2
 */
(function () {
  'use strict';

  var root = null, timer = null;
  var state = { running: false, startedAt: 0 };
  var MAX_LOG = 500;
  var ROUTE = 'metav2';

  function $(id) { return document.getElementById(id); }
  var toast = NovaPoolPanel.toast;
  var statCard = NovaPoolPanel.statCard;
  var buf = NovaPoolPanel.logBuffer(MAX_LOG);
  var esc = NovaPoolPanel.esc;

  function parseQuickLine(raw) {
    var s = String(raw || '').trim();
    if (!s) return null;
    var parts = s.split(/[\t|,:]+/).map(function (p) { return p.trim(); }).filter(Boolean);
    if (!parts.length) return null;
    return {
      phone: parts[0] || '',
      password: parts[1] || '',
      totp: parts[2] || '',
    };
  }

  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="margin-bottom:1rem;">' +
        '<div class="page-title-row" style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;flex-wrap:wrap;">' +
          '<div><h2 style="margin:0;display:flex;align-items:center;gap:.5rem;">' +
            '<i class="fa-brands fa-meta" style="color:#38bdf8;"></i> Meta Creator - v2' +
            '<span class="nav-pill nav-pill--tool" style="background:rgba(56,189,248,.15);color:#38bdf8;">META AI</span>' +
          '</h2>' +
          '<p style="margin:.4rem 0 0;color:var(--text-dim);font-size:.85rem;">meta.ai → auth.meta.com → phone → Enter password instead → password → 2FA TOTP → session saved.</p></div>' +
          '<div class="creator-actions" style="display:flex;gap:.5rem;align-items:center;">' +
            '<button id="metav2-start" type="button" class="btn btn-primary"><i class="fa-solid fa-play"></i> Start v2</button>' +
            '<button id="metav2-stop" type="button" class="btn btn-danger" style="display:none;"><i class="fa-solid fa-stop"></i> Stop</button>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;">' +
        statCard('LOGGED IN', 'metav2-kpi-ok', '0', '#4ade80') +
        statCard('RUNS', 'metav2-kpi-total', '0', '#a5b4fc') +
        statCard('ENGINE', 'metav2-kpi-status', 'idle', '#f59e0b') +
      '</div>' +

      '<div class="card-panel creator-panel" style="margin-top:1rem;">' +
        '<h3 class="panel-header" style="margin:0 0 .9rem;"><i class="fa-solid fa-sliders" style="color:#38bdf8;"></i> Credentials &amp; Browser</h3>' +
        '<div class="creator-field" style="margin-bottom:.85rem;">' +
          '<label>Quick Paste <span class="creator-option-hint">phone&#92;tpassword&#92;t2fa_key or phone|password|2fa_key</span></label>' +
          '<input id="metav2-quick" class="form-control mono" type="text" placeholder="14158498877&#9;NumberMeta11&#9;X2YLR6IA23HH4Y2E">' +
        '</div>' +
        '<div class="creator-grid">' +
          '<div class="creator-field"><label>Phone</label>' +
            '<input id="metav2-phone" class="form-control mono" type="text" placeholder="14158498877"></div>' +
          '<div class="creator-field"><label>Password</label>' +
            '<input id="metav2-password" class="form-control mono" type="text" placeholder="NumberMeta11"></div>' +
          '<div class="creator-field"><label>2FA TOTP Key</label>' +
            '<input id="metav2-totp" class="form-control mono" type="text" placeholder="X2YLR6IA23HH4Y2E"></div>' +
          '<div class="creator-field"><label>Hold Open (s)</label>' +
            '<input id="metav2-hold" class="form-control" type="number" min="0" max="300" value="30"></div>' +
          '<div class="creator-field creator-field--switch"><label>Headless</label>' +
            '<label class="switch" title="Run browser headless (off = headed Chrome visible)"><input type="checkbox" id="metav2-headless"><span class="slider"></span></label></div>' +
        '</div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1.25rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;gap:.5rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-users" style="color:#38bdf8;"></i> Runs</h3>' +
          '<button id="metav2-clear-runs" type="button" class="btn btn-secondary btn-sm"><i class="fa-solid fa-trash"></i> Clear History</button>' +
        '</div>' +
        '<div class="table-wrap"><table class="metainsta-table"><thead><tr>' +
          '<th>#</th><th>Phone</th><th>2FA Key</th><th>Status</th><th>Evidence</th><th style="text-align:right;">Actions</th>' +
        '</tr></thead><tbody id="metav2-rows"></tbody></table></div>' +
      '</div>' +

      '<div class="card-panel" style="margin-top:1.25rem;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;gap:.5rem;">' +
          '<h3 class="panel-header" style="margin:0;"><i class="fa-solid fa-terminal" style="color:#38bdf8;"></i> Live Log</h3>' +
          '<div style="display:flex;gap:.5rem;align-items:center;">' +
            '<label style="display:flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--text-dim);"><input type="checkbox" id="metav2-autoscroll" checked> Auto-scroll</label>' +
            '<button id="metav2-copy" type="button" class="btn btn-secondary btn-sm">Copy Log</button>' +
            '<button id="metav2-clear" type="button" class="btn btn-secondary btn-sm">Clear Log</button>' +
          '</div>' +
        '</div>' +
        '<div id="metav2-log" class="log-container" style="height:260px;overflow-y:auto;background:#060910;border:1px solid var(--border-color);border-radius:8px;padding:.75rem;font-family:var(--font-mono,monospace);font-size:.78rem;line-height:1.45;white-space:pre-wrap;"></div>' +
      '</div>';
  }

  function renderLog() {
    var el = $('metav2-log');
    if (!el) return;
    el.textContent = buf.text();
    var auto = $('metav2-autoscroll');
    if (!auto || auto.checked) el.scrollTop = el.scrollHeight;
  }

  function renderRuns(runs) {
    var tb = $('metav2-rows');
    if (!tb) return;
    var list = (runs || []).slice().reverse();
    tb.innerHTML = list.map(function (r, idx) {
      var pill = r.ok
        ? '<span style="color:#4ade80;font-weight:700;">LOGGED IN</span>'
        : '<span style="color:#f87171;font-weight:700;">INCOMPLETE</span>';
      var copyBtn = r.has_cookies
        ? '<button class="btn btn-secondary btn-sm" data-copy-cookie="' + esc(r.phone || '') + '" title="Copy cookies/metav2_' + esc(r.phone || '') + '.header"><i class="fa-solid fa-cookie-bite"></i> Cookies</button>'
        : '<span style="color:var(--text-dim);font-size:.75rem;">—</span>';
      return '<tr>' +
        '<td>' + (list.length - idx) + '</td>' +
        '<td class="mono">' + esc(r.phone || '') + '</td>' +
        '<td class="mono">' + esc(r.totp || '') + '</td>' +
        '<td>' + pill + '</td>' +
        '<td class="mono" style="font-size:.75rem;color:var(--text-dim);">' + esc(r.evidence || '') + '</td>' +
        '<td style="text-align:right;">' + copyBtn + '</td>' +
      '</tr>';
    }).join('');
  }

  function syncButtons() {
    var sb = $('metav2-start'), sp = $('metav2-stop');
    if (sb) sb.style.display = state.running ? 'none' : '';
    if (sp) sp.style.display = state.running ? '' : 'none';
    var st = $('metav2-kpi-status');
    if (st) {
      st.textContent = state.running ? 'running' : 'idle';
      st.style.color = state.running ? '#4ade80' : '#f59e0b';
    }
  }

  function refresh() {
    fetch('/api/metav2/status', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (s) {
        state.running = !!s.running;
        state.startedAt = s.started_at || 0;
        syncButtons();
        var okEl = $('metav2-kpi-ok'); if (okEl) okEl.textContent = String(s.ok || 0);
        var totEl = $('metav2-kpi-total'); if (totEl) totEl.textContent = String(s.total || 0);
        var badge = $('metav2-badge'); if (badge) badge.textContent = String(s.ok || 0);
        renderRuns(s.runs || []);
      })
      .catch(function () {});
  }

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    }).then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.error) toast(d.error, 'error');
        refresh();
        return d;
      })
      .catch(function (e) { toast(String(e), 'error'); });
  }

  function handleEvent(ev) {
    if (!ev || ev.route !== ROUTE) return;
    if (ev.type === 'log' && ev.message) {
      buf.push(ev.message);
      renderLog();
    } else if (ev.type === 'status') {
      state.running = !!ev.running;
      syncButtons();
      refresh();
    }
  }

  function wire() {
    if ($('metav2-quick')) {
      $('metav2-quick').addEventListener('input', function () {
        var parsed = parseQuickLine(this.value);
        if (!parsed) return;
        if (parsed.phone && $('metav2-phone')) $('metav2-phone').value = parsed.phone;
        if (parsed.password && $('metav2-password')) $('metav2-password').value = parsed.password;
        if (parsed.totp && $('metav2-totp')) $('metav2-totp').value = parsed.totp;
      });
    }
    if ($('metav2-start')) {
      $('metav2-start').addEventListener('click', function () {
        var phone = ($('metav2-phone') || {}).value || '';
        var password = ($('metav2-password') || {}).value || '';
        var totp = ($('metav2-totp') || {}).value || '';
        if (!phone.trim()) { toast('Enter a phone number first', 'error'); return; }
        post('/api/metav2/start', {
          phone: phone.trim(),
          password: password.trim(),
          totp: totp.trim(),
          holdSeconds: parseInt((($('metav2-hold') || {}).value) || '30', 10) || 30,
          headless: !!($('metav2-headless') || {}).checked,
        });
      });
    }
    if ($('metav2-stop')) $('metav2-stop').addEventListener('click', function () { post('/api/metav2/stop', {}); });
    if ($('metav2-clear-runs')) $('metav2-clear-runs').addEventListener('click', function () { post('/api/metav2/clear', {}); });
    if ($('metav2-clear')) $('metav2-clear').addEventListener('click', function () {
      buf.clear(); var el = $('metav2-log'); if (el) el.textContent = '';
    });
    if ($('metav2-rows')) $('metav2-rows').addEventListener('click', function (ev) {
      var btn = ev.target.closest('button[data-copy-cookie]');
      if (!btn) return;
      var phone = btn.getAttribute('data-copy-cookie');
      fetch('/api/metav2/cookie?phone=' + encodeURIComponent(phone), { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (d && d.header && navigator.clipboard) {
            navigator.clipboard.writeText(d.header).then(function () { toast('Copied cookies for ' + phone, 'ok'); });
          } else {
            toast((d && d.error) || 'No cookies found', 'error');
          }
        })
        .catch(function (e) { toast(String(e), 'error'); });
    });
    if ($('metav2-copy')) $('metav2-copy').addEventListener('click', function () {
      if (navigator.clipboard) navigator.clipboard.writeText(buf.text()).then(function () { toast('Copied log', 'ok'); });
    });
  }

  function init() {
    root = $('metav2-root');
    if (!root) return;
    shell();
    wire();
    refresh();
    timer = setInterval(refresh, 4000);
    NovaPoolPanel.subscribe(handleEvent, ROUTE);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();

