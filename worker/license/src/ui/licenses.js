/**
 * Dashboard shell: responsive sidebar + two views (Licenses, Money).
 * Sidebar is a fixed drawer on desktop, slide-over on mobile.
 */

export function dashboardHtml() {
  return `
  <!-- 2. MAIN CONSOLE DASHBOARD -->
  <div id="dashboardView" class="hidden min-h-screen flex flex-col md:flex-row">
    <!-- MOBILE TOPBAR -->
    <div class="md:hidden flex items-center justify-between px-4 py-3 border-b border-white/10 bg-dark-950/90 sticky top-0 z-40">
      <div class="flex items-center gap-2">
        <button onclick="toggleSidebar()" class="text-slate-300 hover:text-white p-2 -ml-2" aria-label="Menu">
          <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h16"/></svg>
        </button>
        <span class="font-bold text-white">Nova Cloud</span>
      </div>
      <button onclick="openGenerateModal()" class="bg-indigo-600 text-white text-xs font-semibold px-3 py-2 rounded-xl">+ Keys</button>
    </div>

    <!-- SIDEBAR BACKDROP (mobile) -->
    <div id="sideBackdrop" onclick="toggleSidebar(false)" class="hidden fixed inset-0 bg-black/60 z-40 md:hidden"></div>

    <!-- SIDEBAR -->
    <aside id="sidebar" class="fixed md:sticky top-0 z-50 md:z-auto h-screen overflow-y-auto w-64 shrink-0 border-r border-[#21262D] flex-col p-5 gap-6 transition-transform" style="background-color:var(--bg-shell);">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-indigo-600 flex items-center justify-center text-white font-black text-base">N</div>
        <div>
          <h1 class="text-base font-bold text-white tracking-tight">Nova Cloud</h1>
          <p class="text-xs text-slate-400">Global License Hub</p>
        </div>
      </div>

      <nav class="flex flex-col gap-1 text-sm font-semibold">
        <button onclick="showView('licenses')" id="navLicenses" class="text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a3 3 0 11-3-3m3 3a3 3 0 10-3 3m3-3L4 18l3 3 11-11z" transform="rotate(90 12 12)"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.6 2A9 9 0 1112 3a9 9 0 018.6 9z"/></svg>
          Licenses
        </button>
        <button onclick="showView('money')" id="navMoney" class="text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8c-1.7 0-3 .9-3 2s1.3 2 3 2 3 .9 3 2-1.3 2-3 2m0-8c1.1 0 2.1.4 2.6 1M12 8V7m0 10v1m9-8a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          Money Dashboard
        </button>
        <a href="/fleet" class="text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3 text-slate-400 hover:text-white hover:bg-white/5">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
          Fleet Control
        </a>
        <a href="/dev-remote" class="text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3 text-slate-400 hover:text-white hover:bg-white/5">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
          Dev Remote
        </a>
      </nav>

      <div class="mt-auto flex flex-col gap-2">
        <button onclick="openGenerateModal()" class="hidden md:flex bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold px-4 py-2.5 rounded-xl transition items-center justify-center gap-2">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
          <span>Generate Keys</span>
        </button>
        <button onclick="logout()" class="text-slate-400 hover:text-white hover:bg-white/5 border border-slate-800 text-xs font-semibold px-3 py-2.5 rounded-xl transition">
          Sign Out
        </button>
        <p class="text-[10px] text-slate-600 text-center">v0.2 D1 · Edge Console</p>
      </div>
    </aside>

    <!-- CONTENT -->
    <div class="flex-1 min-w-0" style="background-color:var(--bg-canvas);">
    <!-- LICENSES VIEW -->
    <div id="viewLicenses">
    <main class="max-w-7xl mx-auto px-4 md:px-6 py-6 md:py-8 flex-1 w-full space-y-6">
    <div id="licenseSection" class="space-y-5">
      <!-- PAGE HEADER -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-xl font-bold text-[#F0F6FC] tracking-tight">License Keys &amp; Bindings</h2>
          <p class="text-xs text-[#8B949E] mt-0.5">Manage active keys, hardware bindings, and monthly billing status</p>
        </div>
      </div>

      <!-- ANALYTICS CARDS -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
        <div class="glass-card p-4 md:p-5 rounded-2xl">
          <div class="text-xs font-semibold text-[#8B949E] mb-1">Total Licenses</div>
          <div class="text-2xl md:text-3xl font-extrabold text-[#F0F6FC] font-mono tabular-nums" id="statTotal">0</div>
          <div class="text-xs text-[#8B949E] mt-1">Issued in database</div>
        </div>

        <div class="glass-card p-4 md:p-5 rounded-2xl">
          <div class="text-xs font-semibold text-emerald-400 mb-1">Active</div>
          <div class="text-2xl md:text-3xl font-extrabold text-emerald-400 font-mono tabular-nums" id="statActive">0</div>
          <div class="text-xs text-[#8B949E] mt-1">Validated &amp; running</div>
        </div>

        <div class="glass-card p-4 md:p-5 rounded-2xl">
          <div class="text-xs font-semibold text-purple-400 mb-1">Trials</div>
          <div class="text-2xl md:text-3xl font-extrabold text-purple-400 font-mono tabular-nums" id="statTrials">0</div>
          <div class="text-xs text-[#8B949E] mt-1">3-Day hardware trials</div>
        </div>

        <div class="glass-card p-4 md:p-5 rounded-2xl">
          <div class="text-xs font-semibold text-red-400 mb-1">Revoked</div>
          <div class="text-2xl md:text-3xl font-extrabold text-red-400 font-mono tabular-nums" id="statRevoked">0</div>
          <div class="text-xs text-[#8B949E] mt-1">Blocked access</div>
        </div>
      </div>

      <!-- FILTER & SEARCH BAR -->
      <div class="glass-card p-3.5 rounded-2xl flex flex-col md:flex-row md:items-center gap-3">
        <div class="relative w-full md:w-72">
          <svg class="w-4 h-4 text-[#8B949E] absolute left-3.5 top-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
          <input type="text" id="searchInput" oninput="applyFilters()" placeholder="Search key, customer, phone, HWID..." class="w-full surface-canvas rounded-xl pl-10 pr-4 py-2 text-xs text-[#F0F6FC] placeholder-[#8B949E] focus:outline-none focus:border-indigo-500">
        </div>

        <div class="flex items-center gap-2 md:gap-2.5 flex-wrap">
          <select id="statusFilter" onchange="applyFilters()" class="surface-canvas rounded-xl px-3 py-2 text-xs text-[#F0F6FC] focus:outline-none focus:border-indigo-500">
            <option value="ALL">All Statuses</option>
            <option value="ACTIVE">Active Only</option>
            <option value="REVOKED">Revoked Only</option>
          </select>
          <input type="month" id="billMonthFilter" onchange="loadBilling()" title="Billing month" class="surface-canvas rounded-xl px-3 py-2 text-xs text-[#F0F6FC] focus:outline-none focus:border-indigo-500">
          <select id="payFilter" onchange="applyFilters()" title="Payment status" class="surface-canvas rounded-xl px-3 py-2 text-xs text-[#F0F6FC] focus:outline-none focus:border-indigo-500">
            <option value="ALL">All Payments</option>
            <option value="PAID">Paid</option>
            <option value="UNPAID">Unpaid</option>
            <option value="FREE_TOKEN">Free token</option>
            <option value="NONE">Not recorded</option>
          </select>
          <button onclick="loadLicenses()" class="surface-canvas hover:border-[#30363D] text-[#F0F6FC] px-3.5 py-2 rounded-xl text-xs font-medium transition flex items-center gap-2">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>
            <span>Refresh</span>
          </button>
          <button onclick="openGenerateModal()" class="bg-indigo-600 hover:bg-indigo-500 text-white px-4 py-2 rounded-xl text-xs font-semibold transition flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
            <span>New Key</span>
          </button>
        </div>
      </div>

      <!-- TABLE CARD -->
      <div class="glass-card rounded-2xl overflow-hidden">
        <div class="overflow-x-auto custom-scrollbar">
          <table class="w-full text-left text-xs min-w-[960px]">
            <thead class="bg-[#0D1117] text-[#8B949E] font-semibold border-b border-[#21262D]">
              <tr>
                <th class="px-4 py-3.5 whitespace-nowrap">License Key</th>
                <th class="px-4 py-3.5 whitespace-nowrap">Customer / Phone</th>
                <th class="px-4 py-3.5 whitespace-nowrap">Plan</th>
                <th class="px-4 py-3.5 whitespace-nowrap">HWID Binding</th>
                <th class="px-4 py-3.5 whitespace-nowrap">Expires At</th>
                <th class="px-4 py-3.5 whitespace-nowrap">Status</th>
                <th class="px-4 py-3.5 whitespace-nowrap">Billing <span id="billMonthLabel" class="text-slate-500"></span></th>
                <th class="px-4 py-3.5 whitespace-nowrap text-right">Actions</th>
              </tr>
            </thead>
            <tbody id="licenseTableBody" class="divide-y divide-[#21262D] font-medium">
              <tr><td colspan="8" class="text-center py-10 text-[#8B949E]">Loading licenses from Cloudflare D1...</td></tr>
            </tbody>
          </table>
        </div>
        <div id="licPager" class="flex items-center justify-between px-4 py-3 border-t border-[#21262D] text-xs text-[#8B949E]"></div>
      </div>
    </div>
    </main>
    </div>
`;
}
