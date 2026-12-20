/** Nova Browser UI — Core helpers, theme navigation, modals, toasts. */

const $ = (id) => document.getElementById(id);

/** License gate: delegates to authoritative nova-license.js */
function requireLicense(message = '') {
  if (typeof window.novaRequireLicense === 'function') {
    return window.novaRequireLicense(message);
  }
  return Boolean(window.isSoftwareLicensed);
}

function openModal(modal) {
  if (modal) {
    modal.classList.add('active');
    modal.style.display = 'flex';
  }
}

function closeModal(modal) {
  if (modal) {
    modal.classList.remove('active');
    modal.style.display = 'none';
  }
}

function escapeHtml(str) {
  return (str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

/** Shared debounce helper (used by filter/search inputs across Nova views). */
function debounce(fn, wait = 200) {
  let timer = null;
  return function (...args) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      fn.apply(this, args);
    }, wait);
  };
}

function showToast(message, type = 'info') {
  if (type === 'danger') type = 'error';
  const container = document.getElementById('toast-container');
  if (!container) return;
  const toast = document.createElement('div');
  toast.className = `toast ${type} toast-${type}`;
  let icon = 'fa-circle-info';
  if (type === 'success') icon = 'fa-circle-check';
  if (type === 'error') icon = 'fa-triangle-exclamation';
  toast.innerHTML = `<i class="fa-solid ${icon}"></i> <span>${escapeHtml(message)}</span>`;
  container.appendChild(toast);
  setTimeout(() => toast.remove(), 4500);
}

function initTheme() {
  const savedTheme = localStorage.getItem('nova_theme') || 'dark';
  document.documentElement.setAttribute('data-theme', savedTheme);
  updateThemeIcon(savedTheme);
}

function updateThemeIcon(theme) {
  const btnThemeToggle = document.getElementById('btn-theme-toggle');
  if (btnThemeToggle) {
    btnThemeToggle.innerHTML = theme === 'light'
      ? '<i class="fa-solid fa-sun" style="color: #f59e0b;"></i>'
      : '<i class="fa-solid fa-moon" style="color: #94a3b8;"></i>';
    btnThemeToggle.title = theme === 'light' ? 'Switch to Dark Theme' : 'Switch to Light Theme';
  }
}

function initThemeNav() {
  const btnThemeToggle = document.getElementById('btn-theme-toggle');
  if (btnThemeToggle) {
    btnThemeToggle.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme') || 'dark';
      const next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('nova_theme', next);
      updateThemeIcon(next);
    });
  }

  // Hash routing: every page has its own route, so each TG bot is a
  // separate deep-linkable page (back/forward + refresh keep their place).
  //   #/meta  #/ig  #/tg/taskly  #/tg/paygo  #/tg/fastpay  #/manager  #/guide
  const VIEW_ROUTES = {
    'view-meta-creator': '#/meta',
    'view-metav2': '#/metav2',
    'view-ig-creator': '#/ig',
    'view-igv2': '#/igv2',
    'view-igv3': '#/igv3',
    'view-igv4': '#/igv4',
    'view-coin': '#/coin',
    'view-otp': '#/otp',
    'view-otp2': '#/otp2',
    'view-otp3': '#/otp3',
    'view-otp4': '#/otp4',
    'view-otpcheck': '#/otpcheck',
    'view-horizon': '#/horizon',
    'view-insta2fa': '#/insta2fa',
    'view-proxy': '#/proxy',
    'view-emu': '#/emu',
    'view-ig-checker': '#/igcheck',
    'view-tg-manager': '#/manager',
    'view-guide': '#/guide',
    'view-settings': '#/settings',
    'view-tg-taskly2fa': '#/taskly2fa',
    'view-tg-tasklycookie': '#/tasklycookie',
    'view-tg-fastpay2fa': '#/fastpay2fa',
    'view-tg-paygopool': '#/paygopool',
    'view-tg-paygocookie': '#/paygocookie',
    'view-tg-paygo2fa': '#/paygo2fa',
  };

  function routeForItem(item) {
    const bot = item.getAttribute('data-bot');
    if (bot) {
      const task = item.getAttribute('data-task');
      return '#/tg/' + bot + (task ? '/' + encodeURIComponent(task) : '');
    }
    return VIEW_ROUTES[item.getAttribute('data-view')] || '#/meta';
  }

  function showView(viewId, bot, task) {
    document.querySelectorAll('.nav-item').forEach(i => i.classList.remove('active'));
    let item = null;
    if (bot) {
      const items = Array.prototype.slice.call(
        document.querySelectorAll('.nav-item[data-view="' + viewId + '"][data-bot="' + bot + '"]'));
      if (task) {
        item = items.find(i => i.getAttribute('data-task') === task) || null;
      }
      if (!item) item = items[0] || null;
    }
    if (!item) item = document.querySelector('.nav-item[data-view="' + viewId + '"]');
    if (item) item.classList.add('active');
    // Open the Tools menu when one of its pages is active.
    try {
      if (item && item.closest('#tools-submenu')) {
        document.getElementById('tools-submenu').classList.remove('collapsed');
        document.getElementById('nav-tools-toggle').setAttribute('aria-expanded', 'true');
      }
    } catch (e) {}
    // Auto-expand the per-bot group that contains the active item.
    try {
      const grp = item && item.closest('[data-bot-menu]');
      if (grp) {
        grp.classList.remove('collapsed');
        const p = document.querySelector('.nav-parent[data-bot-group="' + grp.getAttribute('data-bot-menu') + '"]');
        if (p) p.setAttribute('aria-expanded', 'true');
      }
    } catch (e) {}
    document.querySelectorAll('.view-panel').forEach(p => p.classList.remove('active'));
    const targetPanel = document.getElementById(viewId);
    if (targetPanel) targetPanel.classList.add('active');
    // TG submenu: the page IS the bot (and, for classic pages, the task).
    if (bot && typeof window.__setTgBot === 'function') window.__setTgBot(bot, task || '');
    try {
      window.dispatchEvent(new CustomEvent('nova:view-changed', { detail: { viewId, bot, task: task || '' } }));
    } catch (e) {}
  }

  function applyHash() {
    const raw = window.location.hash || '';
    const m = raw.match(/^#\/tg\/([a-zA-Z0-9_-]+)(?:\/(.+))?$/);
    if (m) {
      const bot = m[1].toLowerCase();
      let task = '';
      try { task = m[2] ? decodeURIComponent(m[2]) : ''; } catch (e) { task = ''; }
      if (document.querySelector('.nav-item[data-view="view-tg-classic"][data-bot="' + bot + '"]')) {
        showView('view-tg-classic', bot, task);
        return;
      }
    }
    const h = raw.toLowerCase();
    for (const [viewId, route] of Object.entries(VIEW_ROUTES)) {
      if (h === route.toLowerCase()) {
        showView(viewId, null, '');
        return;
      }
    }
    // Unknown/empty hash → default route (replace: no history spam).
    if (h !== '#/meta') window.location.replace('#/meta');
    else showView('view-meta-creator', null);
  }

  // Sidebar View Switcher (route-driven)
  document.querySelectorAll('.nav-item[data-view]').forEach(item => {
    item.addEventListener('click', () => {
      const route = routeForItem(item);
      if (window.location.hash === route) applyHash();
      else window.location.hash = route;
    });
  });
  window.addEventListener('hashchange', applyHash);

  // Collapsible TG bot submenu (parent toggles the bot list)
  const tgToggle = document.getElementById('nav-tg-toggle');
  const tgSub = document.getElementById('tg-submenu');
  if (tgToggle && tgSub) {
    tgToggle.addEventListener('click', () => {
      const collapsed = tgSub.classList.toggle('collapsed');
      tgToggle.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    });
  }

  // Collapsible Tools menu
  const toolsToggle = document.getElementById('nav-tools-toggle');
  const toolsSub = document.getElementById('tools-submenu');
  if (toolsToggle && toolsSub) {
    toolsToggle.addEventListener('click', () => {
      const collapsed = toolsSub.classList.toggle('collapsed');
      toolsToggle.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    });
  }

  // Per-bot collapsible groups inside the BOTS section (parent toggles its tasks).
  document.querySelectorAll('.nav-parent[data-bot-group]').forEach(btn => {
    const menu = document.querySelector('[data-bot-menu="' + btn.getAttribute('data-bot-group') + '"]');
    if (!menu) return;
    btn.addEventListener('click', () => {
      const collapsed = menu.classList.toggle('collapsed');
      btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    });
  });

  // Sidebar show/hide toggle (persisted across reloads).
  const sidebarCollapse = document.getElementById('sidebar-collapse-btn');
  const sidebarExpand = document.getElementById('sidebar-expand-btn');
  function setSidebarCollapsed(collapsed) {
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    try { localStorage.setItem('nova_sidebar_collapsed', collapsed ? '1' : '0'); } catch (e) {}
  }
  try { if (localStorage.getItem('nova_sidebar_collapsed') === '1') setSidebarCollapsed(true); } catch (e) {}
  if (sidebarCollapse) sidebarCollapse.addEventListener('click', () => setSidebarCollapsed(true));
  if (sidebarExpand) sidebarExpand.addEventListener('click', () => setSidebarCollapsed(false));

  // Guide page → back to TG Classic (route-driven so history stays coherent)
  const guideBack = document.getElementById('guide-back-tg');
  if (guideBack) {
    guideBack.addEventListener('click', () => {
      window.location.hash = '#/tg/taskly';
    });
  }
  // Deep-link on load: refresh keeps the current page/bot.
  applyHash();
}

function initModalDismiss() {
  // Close Modals (by [data-close], .modal-close, or clicking the backdrop overlay)
  document.querySelectorAll('[data-close]').forEach(btn => {
    btn.addEventListener('click', (e) => {
      const modalId = e.currentTarget.getAttribute('data-close');
      const targetModal = document.getElementById(modalId) || e.currentTarget.closest('.modal-overlay');
      if (targetModal) closeModal(targetModal);
    });
  });

  document.querySelectorAll('.modal-close, .close-modal').forEach(btn => {
    btn.addEventListener('click', (e) => {
      const modal = e.currentTarget.closest('.modal-overlay');
      if (modal) closeModal(modal);
    });
  });

  // Close modal when clicking outside modal box on overlay backdrop
  document.querySelectorAll('.modal-overlay').forEach(overlay => {
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) {
        closeModal(overlay);
      }
    });
  });

  // Close modal with Escape key
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      document.querySelectorAll('.modal-overlay.active').forEach(m => closeModal(m));
    }
  });
}

document.addEventListener('DOMContentLoaded', () => {
  initTheme();
  initThemeNav();
  initModalDismiss();

  fetch('/api/build-mode')
    .then(r => r.json())
    .then(data => {
      if (data && data.meta_only) {
        document.body.classList.add('meta-only-mode');
        if (window.location.hash !== '#/meta') {
          window.location.replace('#/meta');
        }
      } else if (data && Array.isArray(data.modules)) {
        const mods = data.modules;
        if (!mods.includes('ig')) {
          const igTab = document.querySelector('button[data-view="view-ig-creator"]');
          if (igTab) igTab.style.display = 'none';
          const igCheckTab = document.querySelector('button[data-view="view-ig-checker"]');
          if (igCheckTab) igCheckTab.style.display = 'none';
          const toolsT = document.getElementById('nav-tools-toggle');
          const toolsS = document.getElementById('tools-submenu');
          if (toolsT) toolsT.style.display = 'none';
          if (toolsS) toolsS.style.display = 'none';
        }
        if (!mods.includes('tg')) {
          const tgToggle = document.getElementById('nav-tg-toggle');
          const tgSub = document.getElementById('tg-submenu');
          const tgmTab = document.querySelector('button[data-view="view-tg-manager"]');
          const guideTab = document.querySelector('button[data-view="view-guide"]');
          const insta2faTab = document.querySelector('button[data-view="view-insta2fa"]');
          if (tgToggle) tgToggle.style.display = 'none';
          if (tgSub) tgSub.style.display = 'none';
          if (tgmTab) tgmTab.style.display = 'none';
          if (guideTab) guideTab.style.display = 'none';
          if (insta2faTab) insta2faTab.style.display = 'none';
        }
      }
    })
    .catch(() => {});

  if (typeof initMetaInsta === 'function') {
    try {
      initMetaInsta();
    } catch (e) {
      console.error('[initMetaInsta error]', e);
    }
  }


  if (typeof initIgChecker === 'function') {
    try {
      initIgChecker();
    } catch (e) {
      console.error('[initIgChecker error]', e);
    }
  }
});

/* Shared TG task-availability preflight: asks GET /api/tg/task-availability
   (single-lease probe, never presses Start). Resolves {proceed, probe}.
   Fail-OPEN: hidden/busy/error probes proceed — a single-account "hidden"
   is flaky (slow menu, stale lease) and the server gate + the mid-run
   all-slots gate still decide. Only soldout/unoffered/flood refuse here.
   `say` logs lines into the panel log. */
window.__tgTaskCheck = function (bot, task, say) {
  say = (typeof say === 'function') ? say : function () {};
  var ctrl = null, timer = null;
  try {
    if (typeof AbortController !== 'undefined') {
      ctrl = new AbortController();
      timer = setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, 85000);
    }
  } catch (e) {}
  var opts = { cache: 'no-store' };
  if (ctrl) opts.signal = ctrl.signal;
  say('> availability probe: ' + bot + ' / ' + task + ' ...');
  return fetch('/api/tg/task-availability?bot=' + encodeURIComponent(bot || '') + '&task=' + encodeURIComponent(task || ''), opts)
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (timer) clearTimeout(timer);
      if (j && j.ok && j.available === false && (j.reason || 'hidden') !== 'hidden') {
        say('! task unavailable (' + (j.reason || 'hidden') + ') — start refused');
        return { proceed: false, probe: j };
      }
      if (j && j.ok && j.available === false) say('< probe says hidden on one account — proceeding (fleet gate decides)');
      else if (j && j.ok) say('< task available (' + (j.reason || 'ok') + ')');
      else say('< probe inconclusive — proceeding (server gate decides)');
      return { proceed: true, probe: j };
    })
    .catch(function (e) {
      if (timer) clearTimeout(timer);
      say('< probe inconclusive (' + e + ') — proceeding');
      return { proceed: true, probe: null };
    });
};

/* Shared SSE hub: exactly ONE EventSource per page. Each panel script used to
   open its own stream (7 total), exceeding Chrome's 6-connections-per-host
   limit and starving every fetch/XHR — all status/reasons/logs/activate calls
   sat at "(pending)" with 0 bytes. Panels subscribe their single-event
   handler here; batch envelopes are unwrapped centrally. */
(function () {
  var subs = [];
  var es = null;
  function ensure() {
    if (es && es.readyState !== 2) return es; // 2 = CLOSED; otherwise reuse
    try { if (es) es.close(); } catch (e) {}
    es = new EventSource('/api/meta-insta/events');
    es.onmessage = function (ev) {
      var d = null;
      try { d = JSON.parse(ev.data); } catch (e) { return; }
      var items = (d && d.type === 'batch' && Array.isArray(d.items)) ? d.items : [d];
      for (var i = 0; i < subs.length; i++) {
        for (var j = 0; j < items.length; j++) {
          try { subs[i](items[j]); } catch (e) {}
        }
      }
    };
    es.onerror = function () {}; // silent like the panels were; browser auto-retries
    return es;
  }
  window.__novaEsSubscribe = function (fn) {
    if (typeof fn !== 'function') return function () {};
    subs.push(fn);
    try { ensure(); } catch (e) {}
    return function () {
      var k = subs.indexOf(fn);
      if (k !== -1) subs.splice(k, 1);
    };
  };
})();
