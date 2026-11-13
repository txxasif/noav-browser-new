/* nova-emu-miner.js — "Coin Miner" mode of the emulator panel.
 * Adds a mode switch (IG Creator | Coin Miner) on top of #emu-root. The existing
 * dashboard (nova-emu.js) is moved, untouched, into the IG Creator pane.
 * Backend: /api/emu/miner/* (server/emu/miner.js). Styles reuse #emu-root's.
 */
(function () {
  'use strict';
  var root, igPane, cmPane;
  var insts = [], opts = null, timer = null;
  var MODE_KEY = 'emu.mode';

  var esc = function (s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var $ = function (id) { return root.querySelector('#cm-' + id); };
  var ic = function (n) { return '<svg><use href="#emu-i-' + n + '"/></svg>'; };
  var sz = function (n) { return n > 1e9 ? (n / 1e9).toFixed(1) + ' GB' : (n / 1e6).toFixed(0) + ' MB'; };

  function toast(m, kind) {
    var d = document.createElement('div');
    d.className = 'toast ' + (kind || '');
    d.textContent = m;
    $('toasts').appendChild(d);
    setTimeout(function () { d.remove(); }, kind === 'bad' ? 7000 : 4000);
  }
  function api(path, method, body) {
    var o = { method: method || 'GET' };
    if (body !== undefined) { o.headers = { 'Content-Type': 'application/json' }; o.body = JSON.stringify(body); }
    return fetch('/api/emu/miner/' + path, o).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error(j.error || r.statusText);
        return j;
      });
    });
  }
  function act(fn, ok) {
    return Promise.resolve().then(fn).then(function () { if (ok) toast(ok, 'ok'); return refresh(); })
      .catch(function (e) { toast(e.message, 'bad'); });
  }
  function visible() { var p = root.closest('.view-panel'); return !!(p && p.classList.contains('active')) && cmPane && !cmPane.hidden; }

  var CSS = '\
#emu-root .mode-bar{display:flex;align-items:center;gap:14px;padding:14px 32px 0;flex-wrap:wrap}\
#emu-root .seg{display:inline-flex;padding:4px;gap:4px;border-radius:13px;background:var(--bg2);border:1px solid var(--line)}\
#emu-root .seg button{all:unset;cursor:pointer;display:inline-flex;align-items:center;gap:8px;padding:8px 16px;border-radius:9px;font-weight:600;font-size:13px;color:var(--mut);transition:.15s}\
#emu-root .seg button:hover{color:var(--tx)}\
#emu-root .seg button.on{background:var(--panel2);color:var(--tx);box-shadow:inset 0 0 0 1px var(--line2),0 4px 14px -6px rgba(0,0,0,.6)}\
#emu-root .seg button.on[data-mode=miner]{box-shadow:inset 0 0 0 1px rgba(251,191,36,.45),0 4px 14px -6px rgba(251,191,36,.25)}\
#emu-root .seg button.on[data-mode=miner] svg{color:var(--warn)}\
#emu-root .cm-wrap{padding:6px 8px 60px;max-width:none;width:100%}\
#emu-root .mode-bar{padding:6px 8px 0}\
#emu-root .cm-wrap .stats{margin-bottom:22px}\
#emu-root .tile.y{--glow:rgba(251,191,36,.2)}\
#emu-root .cm-sys{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:5px}\
#emu-root .cm-opt{all:unset;cursor:pointer;box-sizing:border-box;border:1px solid var(--line2);background:var(--bg2);border-radius:11px;padding:11px 13px;transition:.15s;display:block}\
#emu-root .cm-opt:hover{border-color:var(--ac)}\
#emu-root .cm-opt.on{border-color:var(--warn);background:rgba(251,191,36,.07);box-shadow:0 0 0 3px rgba(251,191,36,.12)}\
#emu-root .cm-opt[aria-disabled=true]{opacity:.45;cursor:not-allowed}\
#emu-root .cm-opt b{display:block;color:var(--tx);font-size:13px}#emu-root .cm-opt span{color:var(--mut);font-size:12px}\
#emu-root .cm-apps{margin-top:10px;border-top:1px solid var(--line);padding-top:8px}\
#emu-root .cm-apps .a{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:5px 0;font-size:12.5px}\
#emu-root .cm-toasts{position:fixed;right:20px;bottom:20px;display:flex;flex-direction:column;gap:8px;z-index:50}\
#emu-root .cm-coin{width:16px;height:16px}\
@media(max-width:820px){#emu-root .mode-bar{padding:12px 16px 0}#emu-root .cm-wrap{padding:18px 16px}}';

  var ICONS = '<svg width="0" height="0" style="position:absolute"><defs>\
<symbol id="emu-i-coin" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M14.5 9.2c-.6-.8-1.5-1.2-2.5-1.2-1.4 0-2.5.8-2.5 2s1 1.7 2.5 2 2.5.8 2.5 2-1.1 2-2.5 2c-1 0-1.9-.4-2.5-1.2M12 6.5V8m0 8v1.5"/></symbol>\
</defs></svg>';

  var PANE = '\
<div class="cm-wrap">\
 <div class="top"><div><h1>Coin Miner</h1><div class="sub">Clean Android instances for mining apps — no identity spoofing, GApps optional</div></div>\
  <div class="row" style="margin:0;flex-wrap:nowrap"><button class="b" onclick="EmuMiner.all(\'stop\')" title="Stop every miner">' + '<svg><use href="#emu-i-stop"/></svg>Stop all</button><button class="b" onclick="EmuMiner.all(\'start\')" title="Start every stopped miner">' + '<svg><use href="#emu-i-play"/></svg>Start all</button><button class="b" onclick="EmuMiner.refresh(true)" title="Refresh">' + '<svg><use href="#emu-i-re"/></svg></button><button class="b pri" onclick="EmuMiner.openCreate()"><svg><use href="#emu-i-plus"/></svg>New miner instance</button></div></div>\
 <div class="stats" id="cm-stats"></div>\
 <div class="cards" id="cm-insts"></div>\
</div>\
<div class="modal" id="cm-modal" onclick="if(event.target===this)EmuMiner.closeCreate()"><div class="card">\
 <h3><svg class="cm-coin" style="color:var(--warn)"><use href="#emu-i-coin"/></svg>New miner instance <button class="b sm ic" style="margin-left:auto" onclick="EmuMiner.closeCreate()"><svg><use href="#emu-i-x"/></svg></button></h3>\
 <label>Name<input id="cm-n_name" placeholder="miner1" autocomplete="off"></label>\
 <label style="margin-top:12px">System</label>\
 <div class="cm-sys">\
  <button type="button" class="cm-opt on" id="cm-sys-plain" onclick="EmuMiner.pickSys(0)"><b>Plain Android</b><span>No Google apps or services</span></button>\
  <button type="button" class="cm-opt" id="cm-sys-gapps" onclick="EmuMiner.pickSys(1)"><b>With GApps</b><span id="cm-gapps-sub">Play Store &amp; Google services</span></button>\
 </div>\
 <div class="grid3" style="margin-top:14px">\
  <label>RAM (MB)<input id="cm-n_mem" type="number" value="3072"></label>\
  <label>CPUs<input id="cm-n_cpu" type="number" value="2"></label>\
  <label>DPI<input id="cm-n_dpi" type="number" value="280"></label>\
  <label>Width<input id="cm-n_w" type="number" value="720"></label>\
  <label>Height<input id="cm-n_h" type="number" value="1280"></label>\
 </div>\
 <label style="margin-top:14px">Install app after boot <span class="muted">(from ~/Downloads or ~/redroid-apps)</span><select id="cm-n_apk"></select></label>\
 <div class="muted" id="cm-n_note" style="margin-top:8px"></div>\
 <div class="row" style="margin-top:18px;justify-content:flex-end"><button class="b" onclick="EmuMiner.closeCreate()">Cancel</button><button class="b pri" id="cm-createbtn" onclick="EmuMiner.create()">Create instance</button></div>\
</div></div>\
<div class="cm-toasts" id="cm-toasts"></div>';

  var gappsOn = false;

  var shotTick = 0;
  function memOf(i) {
    var m = i.stats && i.stats.mem && i.stats.mem.match(/([\d.]+)\s*(\w+)\s*\/\s*([\d.]+)\s*(\w+)/);
    if (!m) return null;
    var mb = function (v, u) { return parseFloat(v) * (/G/i.test(u) ? 1024 : /K/i.test(u) ? 1 / 1024 : 1); };
    return { used: mb(m[1], m[2]), cap: mb(m[3], m[4]) };
  }
  function card(i) {
    var live = i.running && i.adb, n = esc(i.name), mem = memOf(i);
    var pct = mem ? Math.min(100, Math.round(mem.used / mem.cap * 100)) : 0;
    var state = live ? 'online' : (i.running ? 'adb offline' : 'stopped');
    return '<div class="card inst2 ' + (live ? 'run' : i.running ? 'wait' : 'off') + '">\
     <span class="state ' + (live ? 'on' : i.running ? 'wait' : '') + '"><i></i>' + state + '</span>\
     <div class="thumb"' + (live ? ' onclick="EmuMiner.scrcpy(\'' + n + '\')" title="Open screen"' : '') + '>' +
       (live ? '<img id="cm-shot-' + n + '" alt="">' : '<span>' + (i.running ? 'connecting…' : 'powered off') + '</span>') + '</div>\
     <div class="meta"><b>' + n + '</b><span class="mdl">' + (i.gapps ? 'GAPPS' : 'PLAIN') + '</span></div>\
     <div class="sub mono">' + esc(i.serial || '—') + ' · ' + esc(i.display || '—') + '</div>\
     <div class="use"><div class="bar"><i class="' + (pct > 85 ? 'hot' : '') + '" style="width:' + pct + '%"></i></div>\
       <span class="mono">' + (mem ? Math.round(mem.used) + ' MB' : '—') + ' · ' + (i.stats ? esc(i.stats.cpu) : '—') + '</span></div>\
     <div class="acts">' + (i.running
        ? '<button class="b sm stop" onclick="EmuMiner.power(\'' + n + '\',\'stop\')">' + ic('stop') + 'Stop</button>'
        : '<button class="b sm go" onclick="EmuMiner.power(\'' + n + '\',\'start\')">' + ic('play') + 'Start</button>') +
       '<button class="b sm" ' + (live ? '' : 'disabled') + ' onclick="EmuMiner.installPreferred(\'' + n + '\')">' + ic('down') + 'Coinsta</button>\
        <button class="b sm" ' + (live ? '' : 'disabled') + ' onclick="EmuMiner.scrcpy(\'' + n + '\')">' + ic('mon') + 'Screen</button>\
        <details class="more"><summary class="b sm ic" title="More">⋯</summary><div class="menu">\
          <button onclick="EmuMiner.del(\'' + n + '\',0)" class="dng">Remove</button>\
          <button onclick="EmuMiner.del(\'' + n + '\',1)" class="dng">Remove + data</button></div></details></div>\
     <div class="acts2">' + (i.running ? '<button onclick="EmuMiner.power(\'' + n + '\',\'restart\')">' + ic('re') + 'Restart</button>\
        <button onclick="EmuMiner.apps(\'' + n + '\')">' + ic('grid') + 'Apps</button>' : '') + '</div>' +
     (i.task && !i.task.done ? '<div class="task">' + esc(i.task.lines[i.task.lines.length - 1] || '') + ' <span class="live"></span></div>' : '') +
     '<div class="cm-apps" id="cm-apps-' + n + '" hidden></div></div>';
  }

  function refresh(force) {
    if (!force && !visible()) return Promise.resolve();
    return api('instances').then(function (list) {
      insts = list;
      var run = list.filter(function (i) { return i.running; }).length;
      var gp = list.filter(function (i) { return i.gapps; }).length;
      var mem = list.reduce(function (a, i) {
        var m = i.stats && i.stats.mem.split(' / ')[0].match(/([\d.]+)(\w+)/);
        return m ? a + parseFloat(m[1]) * (/G/.test(m[2]) ? 1024 : /K/.test(m[2]) ? 1 / 1024 : 1) : a;
      }, 0);
      $('stats').innerHTML =
        '<div class="tile y"><div class="l">' + ic('coin') + 'Miner instances</div><div class="v">' + list.length + '</div></div>' +
        '<div class="tile o"><div class="l">' + ic('play') + 'Running</div><div class="v">' + run + '<small>/ ' + list.length + '</small></div></div>' +
        '<div class="tile g"><div class="l">' + ic('box') + 'With GApps</div><div class="v">' + gp + '</div></div>' +
        '<div class="tile w"><div class="l">' + ic('mon') + 'Container RAM</div><div class="v">' + (mem / 1024).toFixed(1) + '<small>GB</small></div></div>';
      var openApps = {};
      root.querySelectorAll('.cm-apps:not([hidden])').forEach(function (el) { openApps[el.id] = el.innerHTML; });
      $('insts').innerHTML = list.length ? list.map(card).join('') :
        '<div class="empty" style="grid-column:1/-1">' + ic('coin') + '<div><b>No miner instances yet</b></div><div class="muted">Create a clean Android instance and Coinsta gets installed automatically.</div><div class="row" style="justify-content:center;margin-top:14px"><button class="b pri" onclick="EmuMiner.openCreate()">' + ic('plus') + 'New miner instance</button></div></div>';
      Object.keys(openApps).forEach(function (id) { var el = root.querySelector('#' + id); if (el) { el.innerHTML = openApps[id]; el.hidden = false; } });
      shotTick = (shotTick + 1) % 3;                       // screenshots are ~650 KB each: every 3rd refresh
      if (shotTick === 1) list.filter(function (i) { return i.running && i.adb; }).forEach(function (i, k) {
        setTimeout(function () { var el = $('shot-' + i.name); if (el) el.src = '/api/emu/miner/instances/' + encodeURIComponent(i.name) + '/screenshot?t=' + Date.now(); }, k * 400);
      });
    }).catch(function (e) { toast(e.message, 'bad'); });
  }

  function loadOptions() {
    return api('options').then(function (o) {
      opts = o;
      var g = $('sys-gapps');
      var none = !o.gapps.length;
      g.setAttribute('aria-disabled', none ? 'true' : 'false');
      $('gapps-sub').textContent = none ? 'No GApps image built yet (IG Creator → Images & GApps)' : 'Play Store & Google services';
      if (none && gappsOn) pickSys(0);
      var pref = o.apks.find(function (a) { return a.preferred; });
      $('n_apk').innerHTML = '<option value="">— none —</option>' + o.apks.map(function (a) {
        return '<option value="' + esc(a.path) + '"' + (pref && pref.path === a.path ? ' selected' : '') + '>' + esc(a.app ? a.app + ' ' + (a.version || '') : a.name) + ' · ' + sz(a.size) + '</option>';
      }).join('');
      var warn = [];
      if (!o.binder) warn.push('binder_linux is not loaded — run: sudo modprobe binder_linux devices=binder,hwbinder,vndbinder');
      if (!o.plain) warn.push('plain image redroid/redroid:13.0.0-latest is not pulled');
      if (!pref) warn.push('Coinsta APK not found in ~/Downloads');
      $('n_note').textContent = warn.join(' · ');
    }).catch(function (e) { toast(e.message, 'bad'); });
  }

  function pickSys(g) {
    if (g && $('sys-gapps').getAttribute('aria-disabled') === 'true') return;
    gappsOn = !!g;
    $('sys-plain').classList.toggle('on', !g);
    $('sys-gapps').classList.toggle('on', !!g);
  }
  function openCreate() { loadOptions(); $('modal').classList.add('on'); $('n_name').focus(); }
  function closeCreate() { $('modal').classList.remove('on'); }

  function create() {
    var b = $('createbtn'); b.disabled = true;
    api('instances', 'POST', {
      name: $('n_name').value.trim(), gapps: gappsOn, apk: $('n_apk').value,
      memory: $('n_mem').value, cpus: $('n_cpu').value, dpi: $('n_dpi').value, width: $('n_w').value, height: $('n_h').value
    }).then(function () {
      toast('Instance created. Booting takes ~15s', 'ok'); closeCreate(); $('n_name').value = ''; return refresh(true);
    }).catch(function (e) { toast(e.message, 'bad'); }).then(function () { b.disabled = false; });
  }

  function power(n, a) { return act(function () { return api('instances/' + encodeURIComponent(n) + '/' + a, 'POST'); }, { start: 'Starting', stop: 'Stopped', restart: 'Restarting' }[a]); }
  function all(kind) {
    var want = insts.filter(function (i) { return kind === 'stop' ? i.running : !i.running; });
    if (!want.length) return toast(kind === 'stop' ? 'No running miners' : 'No stopped miners', 'bad');
    if (kind === 'stop' && !confirm('Stop ' + want.length + ' miner instance(s)? Mining pauses until you start them again.')) return;
    return Promise.all(want.map(function (i) { return api('instances/' + encodeURIComponent(i.name) + '/' + kind, 'POST').catch(function (e) { toast(e.message, 'bad'); }); }))
      .then(function () { toast((kind === 'stop' ? 'Stopped ' : 'Starting ') + want.length, 'ok'); return refresh(true); });
  }
  function scrcpy(n) { return act(function () { return api('instances/' + encodeURIComponent(n) + '/scrcpy', 'POST'); }, 'Opening scrcpy'); }
  function del(n, d) { if (!confirm('Remove ' + n + (d ? ' AND delete its data' : '') + '?')) return; return act(function () { return api('instances/' + encodeURIComponent(n) + '?data=' + d, 'DELETE'); }, 'Removed'); }
  function installPreferred(n) {
    var go = function () {
      var pref = opts && opts.apks.find(function (a) { return a.preferred; });
      if (!pref) return toast('Coinsta APK not found in ~/Downloads', 'bad');
      toast('Installing ' + pref.name + '…');
      return api('instances/' + encodeURIComponent(n) + '/install', 'POST', { path: pref.path })
        .then(function () { toast('Coinsta installed', 'ok'); return apps(n, true); })
        .catch(function (e) { toast(e.message, 'bad'); });
    };
    return opts ? go() : loadOptions().then(go);
  }
  function apps(n, keepOpen) {
    var el = root.querySelector('#cm-apps-' + CSS.escape(n));
    if (!el) return;
    if (!el.hidden && !keepOpen) { el.hidden = true; return; }
    return api('instances/' + encodeURIComponent(n) + '/apps').then(function (list) {
      el.innerHTML = list.length ? list.map(function (p) {
        return '<div class="a"><span class="mono">' + esc(p) + '</span><button class="b sm" onclick="EmuMiner.launch(\'' + esc(n) + '\',\'' + esc(p) + '\')">Open</button></div>';
      }).join('') : '<div class="muted">No user apps installed.</div>';
      el.hidden = false;
    }).catch(function (e) { toast(e.message, 'bad'); });
  }
  function launch(n, p) { return api('instances/' + encodeURIComponent(n) + '/launch', 'POST', { package: p }).then(function () { toast('Launched', 'ok'); }).catch(function (e) { toast(e.message, 'bad'); }); }

  function setMode(mode) {
    var miner = mode === 'miner';
    igPane.hidden = miner; cmPane.hidden = !miner;
    root.querySelectorAll('.seg button').forEach(function (b) { b.classList.toggle('on', b.dataset.mode === mode); });
    try { localStorage.setItem(MODE_KEY, mode); } catch (e) {}
    if (miner) refresh(true);
  }

  function boot() {
    root = document.getElementById('emu-root');
    if (!root) return;
    var app = root.querySelector('.app');
    if (!app) { if ((boot.tries = (boot.tries || 0) + 1) < 40) setTimeout(boot, 100); return; }
    if (root.dataset.cmInit) return;
    root.dataset.cmInit = '1';

    var st = document.createElement('style'); st.textContent = CSS; root.appendChild(st);
    var defs = document.createElement('div'); defs.innerHTML = ICONS; root.appendChild(defs.firstChild);

    var bar = document.createElement('div');
    bar.className = 'mode-bar';
    bar.innerHTML = '<div class="seg" role="tablist">\
      <button type="button" data-mode="ig" class="on"><svg><use href="#emu-i-phone"/></svg>IG Creator</button>\
      <button type="button" data-mode="miner"><svg><use href="#emu-i-coin"/></svg>Coin Miner</button></div>';
    igPane = document.createElement('div'); igPane.id = 'emu-mode-ig';
    cmPane = document.createElement('div'); cmPane.id = 'emu-mode-miner'; cmPane.hidden = true;
    cmPane.innerHTML = PANE;
    app.parentNode.insertBefore(bar, app);
    app.parentNode.insertBefore(igPane, app);
    igPane.appendChild(app);
    igPane.parentNode.insertBefore(cmPane, igPane.nextSibling);
    // modal + toasts are fixed-position: keep them as direct children of #emu-root, like the IG ones
    ['cm-modal', 'cm-toasts'].forEach(function (id) { var el = cmPane.querySelector('#' + id); if (el) root.appendChild(el); });
    bar.addEventListener('click', function (e) { var b = e.target.closest('button[data-mode]'); if (b) setMode(b.dataset.mode); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeCreate(); });

    window.EmuMiner = { refresh: refresh, openCreate: openCreate, closeCreate: closeCreate, create: create, pickSys: pickSys,
      power: power, all: all, scrcpy: scrcpy, del: del, installPreferred: installPreferred, apps: apps, launch: launch };

    setInterval(function () { if (visible()) refresh(); }, 10000);
    window.addEventListener('hashchange', function () { setTimeout(function () { if (visible()) refresh(); }, 80); });
    var saved = 'ig';
    try { saved = localStorage.getItem(MODE_KEY) || 'ig'; } catch (e) {}
    if (saved === 'miner') setMode('miner');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
