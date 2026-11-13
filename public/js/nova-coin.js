/* nova-coin.js — "Coin Hunter" panel.
 * Feeds Instagram Creator v4 accounts into the Coinsta (SmartMiner) fleet:
 * pick devices (or all), Start, and the worker adds new v4 accounts, restarts Coinsta and
 * starts mining — then keeps watching the v4 pool on an interval.
 */
(function () {
  var API = '/api/coin';
  var st = { devices: [], state: {}, running: false };
  var timer = null;

  function $(id) { return document.getElementById(id); }
  function esc(v) { return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }
  function post(path, body) {
    return fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}) }).then(function (r) { return r.json(); });
  }

  function shell() {
    var host = $('view-coin');
    if (!host || host.dataset.built) return;
    host.dataset.built = '1';
    host.innerHTML =
      '<h2 class="page-title"><i class="fa-solid fa-coins" style="color:#fbbf24;"></i> Coin Hunter</h2>' +
      '<div class="stat-grid" style="margin-bottom:1rem;">' +
        '<div class="stat-card"><div class="stat-label">DEVICES</div><div class="stat-value" id="coin-kpi-dev">0</div><div class="stat-sub">cm-* online</div></div>' +
        '<div class="stat-card"><div class="stat-label">ASSIGNED</div><div class="stat-value" id="coin-kpi-assigned">0</div><div class="stat-sub">v4 accounts in Coinsta</div></div>' +
        '<div class="stat-card"><div class="stat-label">CYCLES</div><div class="stat-value" id="coin-kpi-cycles">0</div><div class="stat-sub">watcher passes</div></div>' +
        '<div class="stat-card"><div class="stat-label">ENGINE</div><div class="stat-value" id="coin-kpi-status">idle</div><div class="stat-sub">worker</div></div>' +
      '</div>' +
      '<div class="card-panel creator-panel">' +
        '<div class="creator-grid">' +
          '<div class="creator-field"><label>Interval (s)</label>' +
            '<input id="coin-interval" class="form-control" type="number" min="15" value="60"></div>' +
          '<div class="creator-field creator-field--switch"><label>Dry run</label>' +
            '<label class="switch" title="Log what would be added without touching the emulators"><input type="checkbox" id="coin-dry"><span class="slider"></span></label></div>' +
          '<div class="creator-field"><label>Watch</label>' +
            '<button class="btn btn-primary" id="coin-start"><i class="fa-solid fa-play"></i> Start</button> ' +
            '<button class="btn btn-danger" id="coin-stop" style="margin-left:.4rem;"><i class="fa-solid fa-stop"></i> Stop</button></div>' +
        '</div>' +
        '<div id="coin-devices" style="margin-top:.9rem;display:flex;gap:.6rem;flex-wrap:wrap;"></div>' +
        '<p class="muted" style="margin:.7rem 0 0;">Ground rule: Coinsta only reads its account list at launch, so every add is followed by a restart → close the promo modal → AI Miner → Select All → Start Mining.</p>' +
      '</div>' +
      '<div class="card-panel" style="margin-top:1.25rem;">' +
        '<h3 class="panel-header"><i class="fa-solid fa-terminal"></i> Worker log</h3>' +
        '<pre id="coin-log" class="log-container" style="max-height:340px;overflow:auto;white-space:pre-wrap;font-size:12px;"></pre>' +
      '</div>';

    $('coin-start').onclick = function () {
      var picked = [].map.call(document.querySelectorAll('.coin-dev:checked'), function (i) { return i.value; });
      post('/start', { devices: picked, interval: parseInt($('coin-interval').value, 10) || 60,
        dryRun: !!($('coin-dry') || {}).checked }).then(function () { refresh(); });
    };
    $('coin-stop').onclick = function () { post('/stop', {}).then(refresh); };
  }

  function drawDevices() {
    var host = $('coin-devices');
    if (!host) return;
    var keep = {};
    [].forEach.call(host.querySelectorAll('.coin-dev'), function (i) { keep[i.value] = i.checked; });
    host.innerHTML =
      '<label style="display:flex;align-items:center;gap:.4rem;font-weight:600;">' +
        '<input type="checkbox" id="coin-all" ' + (Object.keys(keep).length === 0 || Object.values(keep).every(Boolean) ? 'checked' : '') + '> All devices</label>' +
      st.devices.map(function (d) {
        var on = keep[d.port] !== false;
        return '<label style="display:flex;align-items:center;gap:.4rem;padding:.35rem .6rem;border:1px solid rgba(255,255,255,.12);border-radius:8px;">' +
          '<input type="checkbox" class="coin-dev" value="' + esc(d.port) + '" ' + (on ? 'checked' : '') + '>' +
          '<span>' + esc(d.name) + ' · :' + esc(d.port) + '</span></label>';
      }).join('');
    var all = $('coin-all');
    if (all) all.onchange = function () {
      [].forEach.call(host.querySelectorAll('.coin-dev'), function (i) { i.checked = all.checked; });
    };
  }

  function refresh() {
    fetch(API + '/status', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (s) {
      st = s || {};
      $('coin-kpi-dev').textContent = String((s.devices || []).length);
      $('coin-kpi-assigned').textContent = String(s.assigned || 0);
      $('coin-kpi-cycles').textContent = String((s.state || {}).cycles || 0);
      $('coin-kpi-status').textContent = s.running ? 'watching' : 'idle';
      $('coin-log').textContent = (s.log || []).join('\n') || 'no output yet';
      var badge = $('coin-badge'); if (badge) badge.textContent = String(s.assigned || 0);
      st.devices = s.devices || [];
      drawDevices();
    }).catch(function () {});
  }

  shell();
  refresh();
  if (timer) clearInterval(timer);
  timer = setInterval(function () { if ($('view-coin') && $('view-coin').offsetParent) refresh(); }, 5000);
})();
