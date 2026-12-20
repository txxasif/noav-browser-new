/** Private Dev Remote Control page (/dev-remote) with unified Nova Cloud sidebar & layout. */
import { sharedShellCss, sharedSidebarHtml } from './sidebar.js';

export function remoteHtml() {
  return `<!DOCTYPE html>
<html lang="en" class="dark">
<head>
  <meta charset="utf-8">
  <title>Nova Cloud — Dev Remote Control</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script src="https://cdn.tailwindcss.com"></script>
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
        <h1 class="text-xl font-bold text-white mt-2">Dev Remote Control</h1>
        <p class="text-xs text-[#8B949E] mt-1">Authenticate to manage dev Target ID &amp; Force Stop</p>
      </div>
      <form id="loginForm" class="space-y-3">
        <input type="password" id="pwdInput" placeholder="Admin security key..." required autofocus
          class="w-full surface-canvas rounded-xl px-4 py-3 text-sm text-white placeholder-[#8B949E] focus:outline-none focus:border-indigo-500">
        <div id="loginErr" class="text-xs text-red-400 hidden"></div>
        <button type="submit" class="w-full bg-indigo-600 hover:bg-indigo-500 text-white font-semibold py-3 rounded-xl text-sm transition">
          Unlock
        </button>
      </form>
    </div>
  </div>

  <!-- MAIN SHELL -->
  <div id="panelBox" class="hidden min-h-screen flex flex-col md:flex-row">
    ${sharedSidebarHtml('remote')}

    <div class="flex-1 min-w-0" style="background-color:var(--bg-canvas);">
      <main class="max-w-7xl mx-auto px-4 md:px-6 py-6 md:py-8 space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="text-xl font-bold text-[#F0F6FC] tracking-tight">Dev Remote Control</h2>
            <p class="text-xs text-[#8B949E] mt-0.5">Personal dev timeline, live batch telemetry, and Target ID override</p>
          </div>
          <button onclick="loadRemote()" class="surface-canvas hover:border-[#30363D] text-[#F0F6FC] px-3.5 py-2 rounded-xl text-xs font-medium transition">Refresh</button>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div class="glass-card rounded-2xl p-5 space-y-4">
            <div class="flex items-center justify-between">
              <span class="text-sm font-bold text-[#F0F6FC]">Live Dev Timeline</span>
              <span id="liveSeen" class="text-[11px] text-[#8B949E] font-mono">No heartbeat yet</span>
            </div>
            <div class="flex items-center gap-2">
              <span id="liveBadge" class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-slate-800 text-slate-400">
                <span class="w-1.5 h-1.5 rounded-full bg-slate-400"></span><span>OFFLINE</span>
              </span>
            </div>
            <div class="grid grid-cols-2 gap-3 surface-canvas rounded-xl p-4 font-mono text-xs tabular-nums">
              <div class="text-[#8B949E]">Batch: <span id="liveBatch" class="text-white">-</span></div>
              <div class="text-[#8B949E]">Jobs: <span id="liveJobs" class="text-white">0 / 0</span></div>
              <div class="text-[#8B949E]">OK / Fail: <span id="liveCounts" class="text-emerald-400">0</span> / <span id="liveFail" class="text-red-400">0</span></div>
              <div class="text-[#8B949E]">Target: <span id="liveTarget" class="text-indigo-400">-</span></div>
            </div>
          </div>

          <div class="glass-card rounded-2xl p-5 space-y-4">
            <div class="text-sm font-bold text-[#F0F6FC]">Override &amp; Force Stop</div>
            <div class="space-y-3 text-xs">
              <div>
                <label class="block text-[#8B949E] font-semibold mb-1.5">Override Target User ID (numeric Kukie ID)</label>
                <input type="text" id="remoteTargetId" placeholder="e.g. 4475254 (empty = use local)"
                  class="w-full surface-canvas rounded-xl px-3.5 py-2.5 text-sm text-white font-mono placeholder-[#8B949E] focus:outline-none focus:border-indigo-500">
              </div>

              <label class="flex items-center justify-between surface-canvas rounded-xl px-3.5 py-2.5 cursor-pointer">
                <span class="text-[#F0F6FC] font-medium">Force Stop Running Dev Batches</span>
                <input type="checkbox" id="remoteForceStop" class="accent-red-500 w-4 h-4">
              </label>

              <div id="statusMeta" class="text-[11px] text-[#8B949E] font-mono"></div>
            </div>

            <div class="grid grid-cols-4 gap-2 pt-1">
              <button onclick="saveRemote()" class="bg-indigo-600 hover:bg-indigo-500 text-white py-2.5 rounded-xl text-xs font-semibold transition">Save</button>
              <button onclick="allowRun()" class="bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-400 border border-emerald-500/30 py-2.5 rounded-xl text-xs font-semibold transition">Start</button>
              <button onclick="quickStop()" class="bg-red-500/15 hover:bg-red-500/25 text-red-400 border border-red-500/30 py-2.5 rounded-xl text-xs font-semibold transition">Stop Now</button>
              <button onclick="clearRemote()" class="surface-canvas hover:border-[#30363D] text-slate-300 py-2.5 rounded-xl text-xs font-semibold transition">Clear</button>
            </div>
          </div>
        </div>
      </main>
    </div>
  </div>

  <script>
    var token = sessionStorage.getItem('Nova_admin_token') || '';
    var pollTimer = null;
    function toggleSidebar(force) {
      var sb = document.getElementById('sidebar');
      var bd = document.getElementById('sideBackdrop');
      if (!sb) return;
      var open = typeof force === 'boolean' ? force : !sb.classList.contains('open');
      sb.classList.toggle('open', open);
      if (bd) bd.classList.toggle('hidden', !open);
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
      loadRemote();
      if (!pollTimer) pollTimer = setInterval(loadRemote, 5000);
    }
    function logout() {
      token = '';
      sessionStorage.removeItem('Nova_admin_token');
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      document.getElementById('panelBox').classList.add('hidden');
      document.getElementById('loginBox').classList.remove('hidden');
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
    function renderLiveStatus(data) {
      var st = data.status || {};
      var seenEl = document.getElementById('liveSeen');
      var badgeEl = document.getElementById('liveBadge');
      var ageS = data.status_at ? Math.max(0, Math.round((Date.now() - new Date(data.status_at).getTime()) / 1000)) : null;
      var stale = ageS === null || ageS > 45;
      if (stale) {
        badgeEl.className = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-slate-800 text-slate-400';
        badgeEl.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-slate-400"></span><span>OFFLINE</span>';
      } else if (st.running) {
        badgeEl.className = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30';
        badgeEl.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span><span>RUNNING (' + (st.mode || 'turbo') + ')</span>';
      } else {
        badgeEl.className = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30';
        badgeEl.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span><span>IDLE</span>';
      }
      seenEl.textContent = ageS === null ? 'No heartbeat yet' : ('Seen ' + ageS + 's ago');
      document.getElementById('liveBatch').textContent = st.batch_id || '-';
      var tot = Number(st.total_jobs || 0);
      document.getElementById('liveJobs').textContent = (st.completed_jobs || 0) + ' / ' + (tot === 0 ? '∞' : tot);
      document.getElementById('liveCounts').textContent = st.success_jobs || 0;
      document.getElementById('liveFail').textContent = st.failed_jobs || 0;
      document.getElementById('liveTarget').textContent = st.target_id || '-';
    }
    async function loadRemote() {
      var res = await fetch('/api/admin/remote', { headers: { 'Authorization': 'Bearer ' + token } });
      if (res.status === 401) return logout();
      var data = await res.json();
      document.getElementById('remoteTargetId').value = data.override_target_id || '';
      document.getElementById('remoteForceStop').checked = Boolean(data.force_stop);
      document.getElementById('statusMeta').textContent = 'Updated: ' + (data.updated_at || 'never');
      renderLiveStatus(data);
    }
    async function saveRemote(overrideStop) {
      var tid = document.getElementById('remoteTargetId').value.trim();
      var fstop = typeof overrideStop === 'boolean' ? overrideStop : document.getElementById('remoteForceStop').checked;
      var res = await fetch('/api/admin/remote', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        body: JSON.stringify({ override_target_id: tid, force_stop: fstop })
      });
      if (res.status === 401) return logout();
      var data = await res.json();
      if (res.ok && data.success) {
        document.getElementById('remoteTargetId').value = data.override_target_id || '';
        document.getElementById('remoteForceStop').checked = Boolean(data.force_stop);
        document.getElementById('statusMeta').textContent = 'Updated: ' + (data.updated_at || 'now');
        toast('Saved remote config');
      } else {
        toast(data.message || 'Save failed', true);
      }
    }
    function allowRun() {
      document.getElementById('remoteForceStop').checked = false;
      saveRemote(false);
    }
    function quickStop() {
      document.getElementById('remoteForceStop').checked = true;
      saveRemote(true);
    }
    function clearRemote() {
      document.getElementById('remoteTargetId').value = '';
      document.getElementById('remoteForceStop').checked = false;
      saveRemote(false);
    }
    if (token) showPanel();
  </script>
</body>
</html>`;
}
