/** Private Fleet & User Control console (/fleet) with unified Nova Cloud sidebar & layout. */
import { sharedShellCss, sharedSidebarHtml } from './sidebar.js';

export function fleetHtml() {
  return `<!DOCTYPE html>
<html lang="en" class="dark">
<head>
  <meta charset="utf-8">
  <title>Nova Cloud — Fleet &amp; User Control</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script src="https://cdn.tailwindcss.com"></script>
  <!-- REMOTE START MODAL -->
  <div id="startModal" class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 hidden">
    <div class="glass-card w-full max-w-sm rounded-2xl p-6 space-y-4">
      <div class="flex items-center justify-between">
        <div>
          <h2 class="text-lg font-bold text-white">Remote Start Job</h2>
          <p id="sSubtitle" class="text-xs text-slate-400 font-mono mt-0.5"></p>
        </div>
        <button onclick="closeStartModal()" class="text-slate-400 hover:text-white text-sm px-2 py-1">✕</button>
      </div>
      <input type="hidden" id="sHwid">
      <div class="space-y-3 text-xs">
        <div>
          <label class="block text-slate-400 mb-1">Mode</label>
          <select id="sMode" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white">
            <option value="pure-api">Pure-API</option>
            <option value="turbo">Turbo (Redroid)</option>
            <option value="unidbg">Unidbg</option>
          </select>
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Target ID (numeric)</label>
          <input type="text" id="sTargetId" placeholder="e.g. 4475254" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-slate-400 mb-1">Count (0 = ∞)</label>
            <input type="number" id="sCount" min="0" value="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Workers</label>
            <input type="number" id="sConc" min="1" value="8" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
        </div>
      </div>
      <div class="flex justify-end gap-2 pt-2 text-xs">
        <button onclick="closeStartModal()" class="px-4 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 text-slate-300">Cancel</button>
        <button onclick="submitStartJob()" class="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-semibold">Start Now</button>
      </div>
    </div>
  </div>

  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          fontFamily: { sans: ['"Plus Jakarta Sans"', 'sans-serif'], mono: ['"JetBrains Mono"', 'monospace'] },
          colors: { dark: { 950: '#07090e', 900: '#0c1017', 850: '#111722', 800: '#172033' } }
        }
      }
    };
  </script>
  <style>${sharedShellCss()}</style>
</head>
<body class="min-h-screen flex flex-col justify-between selection:bg-indigo-500 selection:text-white">
  <div id="toast" class="fixed top-5 right-5 z-50 px-4 py-2.5 rounded-xl text-xs font-semibold bg-indigo-600 text-white shadow-xl hidden"></div>

  <!-- LOGIN -->
  <div id="loginBox" class="min-h-screen flex items-center justify-center p-4">
    <div class="glass-card w-full max-w-md p-8 rounded-2xl space-y-5">
      <div>
        <span class="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[11px] font-semibold border border-indigo-500/30">PRIVATE</span>
        <h1 class="text-xl font-bold text-white mt-2">Fleet &amp; User Control</h1>
        <p class="text-xs text-slate-400 mt-1">Authenticate to monitor devices, running jobs &amp; limits</p>
      </div>
      <form id="loginForm" class="space-y-3">
        <input type="password" id="pwdInput" placeholder="Admin security key..." required autofocus
          class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-4 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500">
        <div id="loginErr" class="text-xs text-red-400 hidden"></div>
        <button type="submit" class="w-full bg-indigo-600 hover:bg-indigo-500 text-white font-semibold py-2.5 rounded-xl text-sm transition">
          Unlock
        </button>
      </form>
    </div>
  </div>

  <!-- MAIN CONSOLE -->
  <div id="panelBox" class="hidden min-h-screen flex flex-col md:flex-row">
    ${sharedSidebarHtml('fleet')}
    <div class="flex-1 min-w-0" style="background-color:var(--bg-canvas);">
      <main class="max-w-7xl mx-auto px-4 md:px-6 py-6 md:py-8 space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 class="text-xl font-bold text-[#F0F6FC] tracking-tight">Connected Devices &amp; Job Control</h2>
        <p class="text-xs text-[#8B949E] mt-0.5"><span id="syncPill" class="font-mono">Auto-refresh: 5s</span> · Monitor live jobs, target IDs &amp; optional limits</p>
      </div>
      <div class="flex items-center gap-2">
        <button onclick="stopAllRunning()" class="bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/30 text-rose-300 px-3 py-2 rounded-xl text-xs font-semibold">Stop All Running</button>
        <button onclick="toggleAutoRefresh()" id="btnAuto" class="surface-canvas hover:border-[#30363D] text-slate-300 px-3 py-2 rounded-xl text-xs">Pause Auto</button>
        <button onclick="loadDevices()" class="bg-indigo-600/20 hover:bg-indigo-600/30 border border-indigo-500/40 text-indigo-300 px-3 py-2 rounded-xl text-xs font-semibold">Refresh</button>
      </div>
    </div>

    <!-- KPI STRIP -->
    <div class="grid grid-cols-2 md:grid-cols-4 gap-3">
      <div class="glass-card rounded-2xl p-4">
        <div class="text-[11px] uppercase tracking-wider text-slate-400">Total Devices</div>
        <div id="kpiTotal" class="text-2xl font-bold text-white mt-1">0</div>
      </div>
      <div class="glass-card rounded-2xl p-4">
        <div class="text-[11px] uppercase tracking-wider text-slate-400">Running Now</div>
        <div id="kpiRunning" class="text-2xl font-bold text-emerald-400 mt-1">0</div>
      </div>
      <div class="glass-card rounded-2xl p-4">
        <div class="text-[11px] uppercase tracking-wider text-slate-400">Online (Idle)</div>
        <div id="kpiIdle" class="text-2xl font-bold text-amber-300 mt-1">0</div>
      </div>
      <div class="glass-card rounded-2xl p-4">
        <div class="text-[11px] uppercase tracking-wider text-slate-400">Blocked / Limited</div>
        <div id="kpiLimited" class="text-2xl font-bold text-rose-400 mt-1">0</div>
      </div>
    </div>

    <!-- SEARCH & FILTER -->
    <div class="glass-card rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
      <input type="text" id="searchBox" oninput="renderDevices()" placeholder="Search license key, customer, HWID, hostname, or target ID..."
        class="w-full md:w-96 bg-dark-900 border border-slate-700/80 rounded-xl px-3.5 py-2 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500">
      <div class="flex items-center gap-1.5 text-xs">
        <button onclick="setFilter('all')" id="flt-all" class="px-3 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold">All</button>
        <button onclick="setFilter('online')" id="flt-online" class="px-3 py-1.5 rounded-lg bg-dark-900 text-slate-400 hover:text-white">Online</button>
        <button onclick="setFilter('running')" id="flt-running" class="px-3 py-1.5 rounded-lg bg-dark-900 text-slate-400 hover:text-white">Running</button>
        <button onclick="setFilter('blocked')" id="flt-blocked" class="px-3 py-1.5 rounded-lg bg-dark-900 text-slate-400 hover:text-white">Blocked/Limited</button>
      </div>
    </div>

    <!-- DEVICES LIST -->
    <div id="devicesList" class="space-y-3"></div>
      </main>
    </div>
  </div>

  <!-- LIMITS / CONTROL MODAL -->
  <div id="limitModal" class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 hidden">
    <div class="glass-card w-full max-w-lg rounded-2xl p-6 space-y-4">
      <div class="flex items-center justify-between">
        <div>
          <h2 class="text-lg font-bold text-white">Device Limits &amp; Control</h2>
          <p id="mSubtitle" class="text-xs text-slate-400 font-mono mt-0.5"></p>
        </div>
        <button onclick="closeModal()" class="text-slate-400 hover:text-white text-sm px-2 py-1">✕</button>
      </div>

      <input type="hidden" id="mHwid">
      <div class="flex flex-wrap gap-1.5 text-[11px]">
        <span class="text-slate-400 self-center mr-1">Presets:</span>
        <button type="button" onclick="applyPreset(0, 0)" class="px-2.5 py-1 rounded-lg bg-dark-900 hover:bg-slate-800 border border-slate-700/80 text-slate-300">Unlimited</button>
        <button type="button" onclick="applyPreset(50, 4)" class="px-2.5 py-1 rounded-lg bg-dark-900 hover:bg-slate-800 border border-slate-700/80 text-slate-300">Light (50/24h · 4w)</button>
        <button type="button" onclick="applyPreset(20, 2)" class="px-2.5 py-1 rounded-lg bg-dark-900 hover:bg-slate-800 border border-slate-700/80 text-slate-300">Strict (20/24h · 2w)</button>
      </div>

      <div class="grid grid-cols-2 gap-3 text-xs">
        <div>
          <label class="block text-slate-400 mb-1">Max 24h Mined (0 = ∞)</label>
          <div class="flex gap-1.5">
            <input type="number" id="mMaxDailySuccess" min="0" placeholder="0 = unlimited" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
            <button type="button" onclick="resetDaily()" class="px-2.5 py-2 rounded-xl bg-dark-900 border border-slate-700/80 text-slate-300 hover:text-white whitespace-nowrap" title="Reset 24h counters">Reset</button>
          </div>
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Max HTTP Workers (0 = ∞)</label>
          <input type="number" id="mMaxConc" min="0" placeholder="0 = unlimited" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Max Containers / Minters (0 = ∞)</label>
          <input type="number" id="mMaxContainers" min="0" placeholder="0 = unlimited" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Allowed Mode</label>
          <select id="mModes" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white">
            <option value="">All Modes</option>
            <option value="turbo,unidbg">Turbo + Unidbg Only</option>
            <option value="pure-api">Pure-API Only</option>
            <option value="turbo">Turbo Only</option>
            <option value="unidbg">Unidbg Only</option>
          </select>
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Force Target ID (optional)</label>
          <input type="text" id="mTargetId" placeholder="Empty = user choice" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
        </div>
      </div>

      <label class="flex items-center justify-between bg-dark-900 border border-slate-700/80 rounded-xl px-3.5 py-2.5 cursor-pointer text-xs">
        <span class="text-rose-300 font-semibold">Block Tool (Shows API 503 Error)</span>
        <input type="checkbox" id="mBlocked" class="accent-rose-500 w-4 h-4">
      </label>

      <details class="text-xs bg-dark-900/50 border border-slate-800 rounded-xl p-3">
        <summary class="cursor-pointer text-slate-400 hover:text-slate-200 font-semibold select-none">Advanced Limits &amp; Notes</summary>
        <div class="grid grid-cols-2 gap-3 mt-3">
          <div>
            <label class="block text-slate-400 mb-1">Max 24h Coins (0 = ∞)</label>
            <input type="number" id="mMaxDailyCoins" min="0" placeholder="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Max 24h Attempts (0 = ∞)</label>
            <input type="number" id="mMaxDaily" min="0" placeholder="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Max Per Batch (0 = ∞)</label>
            <input type="number" id="mMaxBatch" min="0" placeholder="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Min Delay (sec)</label>
            <input type="number" id="mMinInterval" min="0" step="0.5" placeholder="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div class="col-span-2">
            <input type="text" id="mNotes" placeholder="Private admin notes..." class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white">
          </div>
        </div>
      </details>

      <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[#21262D] text-xs">
        <div class="flex gap-1.5">
          <button type="button" onclick="modalAction('force_reauth')" class="px-2.5 py-2 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 font-semibold">Kick / Re-auth</button>
          <button type="button" onclick="modalAction('unbind_hwid')" class="px-2.5 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 border border-slate-700/80 text-slate-300">Unbind HWID</button>
          <button type="button" onclick="modalAction('revoke_key')" class="px-2.5 py-2 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30 font-semibold">Revoke Key</button>
        </div>
        <div class="flex gap-2">
          <button onclick="clearLimits()" class="px-3 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 border border-slate-700/80 text-slate-300">Reset Limits</button>
          <button onclick="closeModal()" class="px-3 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 text-slate-300">Cancel</button>
          <button onclick="saveLimits()" class="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-semibold">Save Policy</button>
        </div>
      </div>
    </div>
  </div>

  <!-- REMOTE START MODAL -->
  <div id="startModal" class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 hidden">
    <div class="glass-card w-full max-w-sm rounded-2xl p-6 space-y-4">
      <div class="flex items-center justify-between">
        <div>
          <h2 class="text-lg font-bold text-white">Remote Start Job</h2>
          <p id="sSubtitle" class="text-xs text-slate-400 font-mono mt-0.5"></p>
        </div>
        <button onclick="closeStartModal()" class="text-slate-400 hover:text-white text-sm px-2 py-1">✕</button>
      </div>
      <input type="hidden" id="sHwid">
      <div class="space-y-3 text-xs">
        <div>
          <label class="block text-slate-400 mb-1">Mode</label>
          <select id="sMode" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white">
            <option value="pure-api">Pure-API</option>
            <option value="turbo">Turbo (Redroid)</option>
            <option value="unidbg">Unidbg</option>
          </select>
        </div>
        <div>
          <label class="block text-slate-400 mb-1">Target ID (numeric)</label>
          <input type="text" id="sTargetId" placeholder="e.g. 4475254" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-slate-400 mb-1">Count (0 = ∞)</label>
            <input type="number" id="sCount" min="0" value="0" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Workers</label>
            <input type="number" id="sConc" min="1" value="8" class="w-full bg-dark-900 border border-slate-700/80 rounded-xl px-3 py-2 text-white font-mono">
          </div>
        </div>
      </div>
      <div class="flex justify-end gap-2 pt-2 text-xs">
        <button onclick="closeStartModal()" class="px-4 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 text-slate-300">Cancel</button>
        <button onclick="submitStartJob()" class="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-semibold">Start Now</button>
      </div>
    </div>
  </div>

  <script>
    var token = sessionStorage.getItem('Nova_admin_token') || '';
    var pollTimer = null;
    var autoOn = true;
    var allDevices = [];
    var currentFilter = 'all';

    function toggleSidebar(force) {
      var sb = document.getElementById('sidebar');
      var bd = document.getElementById('sideBackdrop');
      if (!sb) return;
      var open = typeof force === 'boolean' ? force : !sb.classList.contains('open');
      sb.classList.toggle('open', open);
      if (bd) bd.classList.toggle('hidden', !open);
    }

    function esc(s) {
      return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
        return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c];
      });
    }
    function toast(msg, err) {
      var el = document.getElementById('toast');
      el.textContent = msg;
      el.className = 'fixed top-5 right-5 z-50 px-4 py-2.5 rounded-xl text-xs font-semibold shadow-xl text-white ' + (err ? 'bg-red-500' : 'bg-indigo-600');
      el.classList.remove('hidden');
      setTimeout(function() { el.classList.add('hidden'); }, 2600);
    }
    function showPanel() {
      document.getElementById('loginBox').classList.add('hidden');
      document.getElementById('panelBox').classList.remove('hidden');
      loadDevices();
      if (!pollTimer) pollTimer = setInterval(function() { if (autoOn) loadDevices(); }, 5000);
    }
    function logout() {
      token = '';
      sessionStorage.removeItem('Nova_admin_token');
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      document.getElementById('panelBox').classList.add('hidden');
      document.getElementById('loginBox').classList.remove('hidden');
    }
    function toggleAutoRefresh() {
      autoOn = !autoOn;
      document.getElementById('btnAuto').textContent = autoOn ? 'Pause Auto' : 'Resume Auto';
      document.getElementById('syncPill').textContent = autoOn ? 'Auto-refresh: 5s' : 'Auto-refresh: paused';
    }
    document.getElementById('loginForm').addEventListener('submit', async function(e) {
      e.preventDefault();
      var pwd = document.getElementById('pwdInput').value.trim();
      var err = document.getElementById('loginErr');
      err.classList.add('hidden');
      var res = await fetch('/api/admin/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pwd })
      });
      var data = await res.json();
      if (res.ok && data.success) {
        token = data.token;
        sessionStorage.setItem('Nova_admin_token', token);
        showPanel();
      } else {
        err.textContent = data.message || 'Invalid password';
        err.classList.remove('hidden');
      }
    });

    function setFilter(f) {
      currentFilter = f;
      ['all', 'online', 'running', 'blocked'].forEach(function(k) {
        var b = document.getElementById('flt-' + k);
        b.className = k === f
          ? 'px-3 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold'
          : 'px-3 py-1.5 rounded-lg bg-dark-900 text-slate-400 hover:text-white';
      });
      renderDevices();
    }

    function ageSeconds(iso) {
      if (!iso) return null;
      return Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    }
    function fmtAge(s) {
      if (s === null) return 'never';
      if (s < 60) return s + 's ago';
      if (s < 3600) return Math.floor(s / 60) + 'm ago';
      if (s < 86400) return Math.floor(s / 3600) + 'h ago';
      return Math.floor(s / 86400) + 'd ago';
    }
    function hasLimits(d) {
      return Boolean(d.is_blocked || d.override_target_id || d.max_concurrency > 0 || d.max_containers > 0 || d.max_jobs_per_batch > 0 || d.max_daily_jobs > 0 || d.max_daily_success > 0 || d.max_daily_coins > 0 || d.min_interval_s > 0 || d.allowed_modes);
    }

    async function loadDevices() {
      var res = await fetch('/api/admin/devices', { headers: { 'Authorization': 'Bearer ' + token } });
      if (res.status === 401) return logout();
      var data = await res.json();
      if (data.success) {
        allDevices = data.devices || [];
        renderDevices();
      }
    }

    function renderDevices() {
      var q = (document.getElementById('searchBox').value || '').trim().toLowerCase();
      var total = allDevices.length, runningCnt = 0, idleCnt = 0, limitedCnt = 0;

      var enriched = allDevices.map(function(d) {
        var age = ageSeconds(d.last_seen_at);
        var online = age !== null && age <= 75;
        var isRunning = online && Boolean(d.running);
        if (isRunning) runningCnt++;
        else if (online) idleCnt++;
        if (hasLimits(d)) limitedCnt++;
        return { d: d, age: age, online: online, isRunning: isRunning };
      });

      document.getElementById('kpiTotal').textContent = total;
      document.getElementById('kpiRunning').textContent = runningCnt;
      document.getElementById('kpiIdle').textContent = idleCnt;
      document.getElementById('kpiLimited').textContent = limitedCnt;

      var filtered = enriched.filter(function(item) {
        var d = item.d;
        if (currentFilter === 'online' && !item.online) return false;
        if (currentFilter === 'running' && !item.isRunning) return false;
        if (currentFilter === 'blocked' && !hasLimits(d)) return false;
        if (!q) return true;
        var hay = [d.effective_key, d.hwid, d.lic_customer_name, d.lic_username, d.hostname, d.target_id, d.override_target_id, d.country].join(' ').toLowerCase();
        return hay.indexOf(q) !== -1;
      });

      var container = document.getElementById('devicesList');
      if (!filtered.length) {
        container.innerHTML = '<div class="glass-card rounded-2xl p-8 text-center text-xs text-slate-400">No devices match this filter yet. Devices appear automatically as soon as the tool runs.</div>';
        return;
      }

      container.innerHTML = filtered.map(function(item) {
        var d = item.d;
        var badge = item.isRunning
          ? '<span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>RUNNING (' + esc(d.mode || 'api') + ')</span>'
          : (item.online
            ? '<span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30"><span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span>ONLINE (IDLE)</span>'
            : '<span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-slate-800 text-slate-400"><span class="w-1.5 h-1.5 rounded-full bg-slate-500"></span>OFFLINE</span>');

        var blockBadge = d.is_blocked
          ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500/20 text-rose-300 border border-rose-500/40">BLOCKED</span>'
          : '';
        var isFailing = Boolean(d.last_error) || (Number(d.failed_jobs || 0) > 0 && Number(d.success_jobs || 0) === 0);
        var healthBadge = isFailing
          ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-red-500/20 text-red-300 border border-red-500/40">FAILING</span>'
          : (item.isRunning && Number(d.success_jobs || 0) > 0
            ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">HEALTHY</span>'
            : '');

        var limits = [];
        if (d.override_target_id) limits.push('Target→' + esc(d.override_target_id));
        if (d.max_concurrency > 0) limits.push('Workers≤' + d.max_concurrency);
        if (d.max_containers > 0) limits.push('Cont/Mint≤' + d.max_containers);
        if (d.max_jobs_per_batch > 0) limits.push('Batch≤' + d.max_jobs_per_batch);
        if (d.max_daily_jobs > 0) limits.push('24hJobs≤' + d.max_daily_jobs);
        if (d.max_daily_success > 0) limits.push('24hMined≤' + d.max_daily_success);
        if (d.max_daily_coins > 0) limits.push('24hCoins≤' + d.max_daily_coins);
        if (d.min_interval_s > 0) limits.push('Delay≥' + d.min_interval_s + 's');
        if (d.allowed_modes) limits.push('Mode:' + esc(d.allowed_modes));
        var limitHtml = limits.length
          ? limits.map(function(l) { return '<span class="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/25 font-mono text-[10px]">' + l + '</span>'; }).join(' ')
          : '<span class="text-[11px] text-slate-500">Unlimited</span>';

        var cust = d.lic_customer_name || d.lic_username || 'Unbound / Dev';
        var keyLabel = d.effective_key || '(no key)';
        var tot = Number(d.total_jobs || 0);
        var minedCap = d.max_daily_success > 0 ? d.max_daily_success : '∞';
        var coinsCap = d.max_daily_coins > 0 ? d.max_daily_coins : '∞';
        var recents = [];
        try { recents = d.recent_targets ? JSON.parse(d.recent_targets) : []; } catch (_) {}
        var recHtml = Array.isArray(recents) && recents.length ? (' · Recent: ' + recents.map(esc).join(', ')) : '';
        var errHtml = d.last_error
          ? '<div class="text-[11px] font-mono text-rose-300 bg-rose-500/10 border border-rose-500/25 rounded-lg px-2.5 py-1.5">Last Error: ' + esc(d.last_error) + '</div>'
          : '';

        return '<div class="glass-card rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">' +
          '<div class="space-y-2 flex-1 min-w-0">' +
            '<div class="flex flex-wrap items-center gap-2">' +
              badge + blockBadge + healthBadge +
              '<span class="text-sm font-bold text-white">' + esc(cust) + '</span>' +
              '<span class="text-xs font-mono text-indigo-300 bg-dark-900 px-2 py-0.5 rounded border border-slate-700/70">' + esc(keyLabel) + '</span>' +
              (d.lic_plan ? '<span class="text-[11px] text-slate-400">' + esc(d.lic_plan) + '</span>' : '') +
              '<span class="text-[11px] text-slate-500 font-mono ml-auto">' + fmtAge(item.age) + '</span>' +
            '</div>' +
            '<div class="grid grid-cols-2 md:grid-cols-6 gap-2 text-[11px] font-mono bg-dark-900/70 rounded-xl p-2.5 border border-slate-800/80 tabular-nums">' +
              '<div><span class="text-slate-500">Target ID:</span> <span class="text-indigo-300 font-bold">' + esc(d.target_id || '-') + '</span></div>' +
              '<div><span class="text-slate-500">Batch:</span> <span class="text-slate-200">' + esc(d.batch_id || '-') + '</span></div>' +
              '<div><span class="text-slate-500">Progress:</span> <span class="text-white">' + (d.completed_jobs || 0) + ' / ' + (tot === 0 ? '∞' : tot) + '</span></div>' +
              '<div><span class="text-slate-500">OK/Fail:</span> <span class="text-emerald-400">' + (d.success_jobs || 0) + '</span>/<span class="text-rose-400">' + (d.failed_jobs || 0) + '</span></div>' +
              '<div><span class="text-slate-500">24h Mined:</span> <span class="text-amber-300">' + (d.daily_success || 0) + ' / ' + minedCap + '</span></div>' +
              '<div><span class="text-slate-500">24h Coins:</span> <span class="text-pink-400">' + (d.daily_coins || 0) + ' / ' + coinsCap + '</span></div>' +
            '</div>' +
            errHtml +
            '<div class="flex flex-wrap items-center gap-2 text-[11px]">' +
              '<span class="text-slate-500 font-mono">HWID: ' + esc(d.hwid.slice(0, 14)) + '… · ' + esc(d.hostname || '?') + ' (' + esc(d.platform || '?') + (d.country ? ' · ' + esc(d.country) : '') + ')' + recHtml + '</span>' +
              '<span class="text-slate-600">|</span>' +
              limitHtml +
              (d.notes ? '<span class="text-slate-400 italic">· ' + esc(d.notes) + '</span>' : '') +
            '</div>' +
          '</div>' +
          '<div class="flex flex-wrap lg:flex-nowrap items-center gap-2 shrink-0 text-xs">' +
            '<button data-hwid="' + esc(d.hwid) + '" data-act="start" class="px-3 py-2 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 font-semibold">Start Job</button>' +
            '<button data-hwid="' + esc(d.hwid) + '" data-act="stop" class="px-3 py-2 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 font-semibold">Stop Job</button>' +
            (d.is_blocked
              ? '<button data-hwid="' + esc(d.hwid) + '" data-act="unblock" class="px-3 py-2 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 font-semibold">Unblock</button>'
              : '<button data-hwid="' + esc(d.hwid) + '" data-act="block" class="px-3 py-2 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30 font-semibold">Block</button>') +
            '<button data-hwid="' + esc(d.hwid) + '" data-act="limits" class="px-3 py-2 rounded-xl bg-indigo-600/20 hover:bg-indigo-600/35 text-indigo-300 border border-indigo-500/30 font-semibold">Limits</button>' +
            (hasLimits(d) || d.force_stop
              ? '<button data-hwid="' + esc(d.hwid) + '" data-act="reset_all" class="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-emerald-300 border border-emerald-500/30 font-semibold" title="Remove all limits, stops, and blocks">Free / Reset</button>'
              : '') +
            '<button data-hwid="' + esc(d.hwid) + '" data-act="delete" class="px-2.5 py-2 rounded-xl bg-dark-900 hover:bg-slate-800 text-slate-400 hover:text-rose-400 border border-slate-700/70" title="Remove entry">✕</button>' +
          '</div>' +
        '</div>';
      }).join('');
    }

    document.getElementById('devicesList').addEventListener('click', function(e) {
      var btn = e.target.closest('button[data-hwid]');
      if (!btn) return;
      var hwid = btn.getAttribute('data-hwid');
      var act = btn.getAttribute('data-act');
      if (act === 'limits') openModal(hwid);
      else if (act === 'start') openStartModal(hwid);
      else if (act === 'delete') deleteDevice(hwid);
      else devAction(hwid, act);
    });

    async function devAction(hwid, action) {
      var res = await fetch('/api/admin/devices/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        body: JSON.stringify({ hwid: hwid, action: action })
      });
      if (res.status === 401) return logout();
      var data = await res.json();
      if (res.ok && data.success) {
        toast('Action "' + action + '" applied');
        loadDevices();
      } else {
        toast(data.message || 'Action failed', true);
      }
    }

    async function deleteDevice(hwid) {
      if (!confirm('Remove this device telemetry record?')) return;
      await devAction(hwid, 'delete');
    }

    function openModal(hwid) {
      var d = allDevices.find(function(x) { return x.hwid === hwid; });
      if (!d) return;
      document.getElementById('mHwid').value = d.hwid;
      document.getElementById('mSubtitle').textContent = (d.effective_key || 'NO KEY') + ' · ' + d.hwid.slice(0, 20) + '…';
      document.getElementById('mTargetId').value = d.override_target_id || '';
      document.getElementById('mModes').value = d.allowed_modes || '';
      document.getElementById('mMaxConc').value = d.max_concurrency || '';
      document.getElementById('mMaxContainers').value = d.max_containers || '';
      document.getElementById('mMaxBatch').value = d.max_jobs_per_batch || '';
      document.getElementById('mMaxDaily').value = d.max_daily_jobs || '';
      document.getElementById('mMaxDailySuccess').value = d.max_daily_success || '';
      document.getElementById('mMaxDailyCoins').value = d.max_daily_coins || '';
      document.getElementById('mMinInterval').value = d.min_interval_s || '';
      document.getElementById('mBlocked').checked = Boolean(d.is_blocked);
      document.getElementById('mNotes').value = d.notes || '';
      document.getElementById('limitModal').classList.remove('hidden');
    }
    function applyPreset(dailyMined, conc) {
      document.getElementById('mMaxDailySuccess').value = dailyMined || '';
      document.getElementById('mMaxConc').value = conc || '';
      if (!dailyMined && !conc) {
        document.getElementById('mBlocked').checked = false;
      }
    }
    function closeModal() {
      document.getElementById('limitModal').classList.add('hidden');
    }
    async function stopAllRunning() {
      if (!confirm('Stop all currently running devices?')) return;
      await devAction('*', 'stop_all');
    }
    async function modalAction(act) {
      var hwid = document.getElementById('mHwid').value;
      if (act === 'revoke_key' && !confirm('Revoke this license key and stop the device?')) return;
      if (act === 'unbind_hwid' && !confirm('Unbind HWID and kick this device?')) return;
      await devAction(hwid, act);
      closeModal();
    }
    async function resetDaily() {
      var hwid = document.getElementById('mHwid').value;
      await devAction(hwid, 'reset_daily');
    }
    function clearLimits() {
      document.getElementById('mTargetId').value = '';
      document.getElementById('mModes').value = '';
      document.getElementById('mMaxConc').value = '';
      document.getElementById('mMaxContainers').value = '';
      document.getElementById('mMaxBatch').value = '';
      document.getElementById('mMaxDaily').value = '';
      document.getElementById('mMaxDailySuccess').value = '';
      document.getElementById('mMaxDailyCoins').value = '';
      document.getElementById('mMinInterval').value = '';
      document.getElementById('mBlocked').checked = false;
    }
    async function saveLimits() {
      var hwid = document.getElementById('mHwid').value;
      var payload = {
        hwid: hwid,
        action: 'set_limits',
        override_target_id: document.getElementById('mTargetId').value.trim(),
        allowed_modes: document.getElementById('mModes').value,
        max_concurrency: parseInt(document.getElementById('mMaxConc').value || '0', 10) || 0,
        max_containers: parseInt(document.getElementById('mMaxContainers').value || '0', 10) || 0,
        max_jobs_per_batch: parseInt(document.getElementById('mMaxBatch').value || '0', 10) || 0,
        max_daily_jobs: parseInt(document.getElementById('mMaxDaily').value || '0', 10) || 0,
        max_daily_success: parseInt(document.getElementById('mMaxDailySuccess').value || '0', 10) || 0,
        max_daily_coins: parseInt(document.getElementById('mMaxDailyCoins').value || '0', 10) || 0,
        min_interval_s: parseFloat(document.getElementById('mMinInterval').value || '0') || 0,
        is_blocked: document.getElementById('mBlocked').checked,
        block_reason: '',
        notes: document.getElementById('mNotes').value.trim(),
      };
      var res = await fetch('/api/admin/devices/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        body: JSON.stringify(payload)
      });
      if (res.status === 401) return logout();
      var data = await res.json();
      if (res.ok && data.success) {
        closeModal();
        toast('Device policy saved');
        loadDevices();
      } else {
        toast(data.message || 'Save failed', true);
      }
    }

    function openStartModal(hwid) {
      var d = allDevices.find(function(x) { return x.hwid === hwid; });
      if (!d) return;
      document.getElementById('sHwid').value = d.hwid;
      document.getElementById('sSubtitle').textContent = (d.effective_key || 'NO KEY') + ' · ' + d.hwid.slice(0, 18) + '…';
      document.getElementById('sMode').value = d.mode || 'pure-api';
      document.getElementById('sTargetId').value = d.override_target_id || d.target_id || '4475254';
      document.getElementById('sCount').value = '0';
      document.getElementById('sConc').value = d.concurrency || '8';
      document.getElementById('startModal').classList.remove('hidden');
    }
    function closeStartModal() {
      document.getElementById('startModal').classList.add('hidden');
    }
    async function submitStartJob() {
      var hwid = document.getElementById('sHwid').value;
      var payload = {
        hwid: hwid,
        action: 'start_job',
        mode: document.getElementById('sMode').value,
        target_id: document.getElementById('sTargetId').value.trim(),
        count: parseInt(document.getElementById('sCount').value || '0', 10) || 0,
        concurrency: parseInt(document.getElementById('sConc').value || '8', 10) || 8,
      };
      var res = await fetch('/api/admin/devices/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        body: JSON.stringify(payload)
      });
      if (res.status === 401) return logout();
      var data = await res.json();
      if (res.ok && data.success) {
        closeStartModal();
        toast('Start command queued (starts within ~25s)');
        loadDevices();
      } else {
        toast(data.message || 'Start failed', true);
      }
    }

    if (token) showPanel();
  </script>
</body>
</html>`;
}
