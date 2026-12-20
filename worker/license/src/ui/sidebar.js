/** Shared sidebar & mobile topbar for standalone admin pages (/fleet, /dev-remote). */

export function sharedShellCss() {
  return `
    :root {
      --bg-shell: #090C10;
      --bg-canvas: #0D1117;
      --bg-panel: #12171F;
      --bg-modal: #161B22;
      --border-subtle: #21262D;
      --border-hover: #30363D;
      --text-primary: #F0F6FC;
      --text-secondary: #8B949E;
    }
    body { background-color: var(--bg-shell); color: var(--text-primary); font-family: 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif; }
    .glass-card { background-color: var(--bg-panel); border: 1px solid var(--border-subtle); }
    .surface-canvas { background-color: var(--bg-canvas); border: 1px solid var(--border-subtle); }
    .surface-modal { background-color: var(--bg-modal); border: 1px solid var(--border-hover); }
    .tabular-nums { font-variant-numeric: tabular-nums; }
    *:focus-visible { outline: 2px solid #818CF8; outline-offset: 2px; }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; }
    }
    .hidden { display: none !important; }
    #sidebar { display: none; }
    #sidebar.open { display: flex; }
    @media (min-width: 768px) {
      #sidebar { display: flex !important; transform: none !important; }
      #sideBackdrop { display: none !important; }
    }
    @media (max-width: 767px) {
      #sidebar { transform: translateX(-100%); transition: transform .25s ease; }
      #sidebar.open { transform: none; }
    }
  `;
}

export function sharedSidebarHtml(activeRoute) {
  const on = 'text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3 bg-indigo-600 text-white';
  const off = 'text-left px-4 py-2.5 rounded-xl transition flex items-center gap-3 text-slate-400 hover:text-white hover:bg-white/5';
  return `
    <div class="md:hidden flex items-center justify-between px-4 py-3 border-b border-[#21262D] sticky top-0 z-40" style="background-color:var(--bg-shell);">
      <div class="flex items-center gap-2">
        <button onclick="toggleSidebar()" class="text-slate-300 hover:text-white p-2 -ml-2" aria-label="Menu">
          <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h16"/></svg>
        </button>
        <span class="font-bold text-white">Nova Cloud</span>
      </div>
      <a href="/" class="bg-indigo-600 text-white text-xs font-semibold px-3 py-2 rounded-xl">Licenses</a>
    </div>

    <div id="sideBackdrop" onclick="toggleSidebar(false)" class="hidden fixed inset-0 bg-black/60 z-40 md:hidden"></div>

    <aside id="sidebar" class="fixed md:sticky top-0 z-50 md:z-auto h-screen overflow-y-auto w-64 shrink-0 border-r border-[#21262D] flex-col p-5 gap-6 transition-transform" style="background-color:var(--bg-shell);">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-indigo-600 flex items-center justify-center text-white font-black text-base">N</div>
        <div>
          <h1 class="text-base font-bold text-white tracking-tight">Nova Cloud</h1>
          <p class="text-xs text-[#8B949E]">Global License Hub</p>
        </div>
      </div>

      <nav class="flex flex-col gap-1 text-sm font-semibold">
        <a href="/#/licenses" class="${activeRoute === 'licenses' ? on : off}">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a3 3 0 11-3-3m3 3a3 3 0 10-3 3m3-3L4 18l3 3 11-11z" transform="rotate(90 12 12)"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.6 2A9 9 0 1112 3a9 9 0 018.6 9z"/></svg>
          Licenses
        </a>
        <a href="/#/money" class="${activeRoute === 'money' ? on : off}">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8c-1.7 0-3 .9-3 2s1.3 2 3 2 3 .9 3 2-1.3 2-3 2m0-8c1.1 0 2.1.4 2.6 1M12 8V7m0 10v1m9-8a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          Money Dashboard
        </a>
        <a href="/fleet" class="${activeRoute === 'fleet' ? on : off}">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
          Fleet Control
        </a>
        <a href="/dev-remote" class="${activeRoute === 'remote' ? on : off}">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
          Dev Remote
        </a>
      </nav>

      <div class="mt-auto flex flex-col gap-2">
        <button onclick="logout()" class="text-slate-400 hover:text-white hover:bg-white/5 border border-[#21262D] text-xs font-semibold px-3 py-2.5 rounded-xl transition">
          Sign Out
        </button>
        <p class="text-[10px] text-slate-600 text-center">v0.2 D1 · Edge Console</p>
      </div>
    </aside>
  `;
}
