/**
 * Nova Browser UI — Meta Creator Workspace.
 *
 * Dedicated Meta & Instagram Account Creation Engine.
 * Supports independent concurrent execution for Meta-only and Meta->IG pipelines.
 */

// =============================================================================
// 1. CONFIGURATION & CONSTANTS
// =============================================================================

const MI_WORKSPACE_DEFS = {
  meta: {
    kind: 'meta',
    mode: 'meta',
    title: 'Meta Account Creator',
    subtitle: 'Create Meta accounts in an anti-detect browser.',
    accent: '#0081fb',
    icon: 'fa-brands fa-meta',
    countLabel: 'Accounts Created',
    countSub: 'Accounts created',
    savedSub: 'JSON + CSV + TXT + Cookies',
    usernameLabel: 'Account username (optional)',
    usernamePlaceholder: 'leave empty = auto',
    startLabel: 'Start Creator',
    flowHint: 'Flow: Meta signup → selfie verify → save credentials (Meta-only, no Instagram join).',
  },
  ig: {
    kind: 'ig',
    mode: 'meta-ig',
    title: 'Instagram Creator',
    subtitle: 'Create Instagram accounts (via Meta signup) in an anti-detect browser.',
    accent: '#f472b6',
    icon: 'fa-brands fa-instagram',
    countLabel: 'Instagram Accounts',
    countSub: 'Instagram accounts created',
    savedSub: 'JSON + CSV + TXT + cookies',
    usernameLabel: 'Instagram username (optional)',
    usernamePlaceholder: 'leave empty = auto',
    startLabel: 'Start Creating Instagram',
    flowHint: 'Flow: Meta signup → verify → join Instagram → save credentials + cookies.',
  },
};

// tempmail.fish inbox type (API = Premium developer API, Web = free browser inbox) and the API alias
// style (random characters or a name-like address). Both are saved on the server.
(function miMailModeSwitch() {
  var state = { mode: 'api', alias: 'random' };
  function paint() {
    document.querySelectorAll('[data-role="mail-mode"]').forEach(function (s) { if (s.value !== state.mode) s.value = state.mode; });
    document.querySelectorAll('[data-role="mail-alias"]').forEach(function (s) {
      if (s.value !== state.alias) s.value = state.alias;
      s.disabled = state.mode === 'web';      // the alias style only applies to API inboxes
    });
  }
  function load(j) {
    state.mode = j.mode === 'web' ? 'web' : 'api';
    state.alias = j.alias === 'name' ? 'name' : 'random';
    paint();
  }
  fetch('/api/meta-insta/mail-mode').then(function (r) { return r.json(); }).then(load).catch(function () {});
  document.addEventListener('change', function (ev) {
    var t = ev.target;
    var role = t && t.getAttribute && t.getAttribute('data-role');
    if (role !== 'mail-mode' && role !== 'mail-alias') return;
    var body = {};
    if (role === 'mail-mode') { state.mode = t.value === 'web' ? 'web' : 'api'; body.mode = state.mode; }
    else { state.alias = t.value === 'name' ? 'name' : 'random'; body.alias = state.alias; }
    paint();
    fetch('/api/meta-insta/mail-mode', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) }).catch(function () {});
  });
  // Panels are rendered later: keep the new selects on the saved value.
  new MutationObserver(paint).observe(document.body, { childList: true, subtree: true });
})();

const MI_MAIL_PROVIDERS = [
  { value: 'yamin', icon: 'fa-solid fa-bolt', color: '#f59e0b', label: 'Yamin.bd (@epicz.xyz — APK)', hint: 'Fastest / Direct API', disabled: true },
  { value: 'mailcf', icon: 'fa-solid fa-envelope', color: 'var(--accent-green)', label: 'Cloudflare Catch-All (@lumencreative.site)', hint: 'Catch-All', disabled: true },
  { value: 'mailtd', icon: 'fa-solid fa-inbox', color: 'var(--accent-green)', label: 'mail.td' },
  { value: 'mailfish', icon: 'fa-solid fa-fish', color: '#38bdf8', label: 'tempmail.fish', hint: '(Clean domains)' },
  { value: 'tmailor', icon: 'fa-solid fa-envelope-circle-check', color: '#fb7185', label: 'tmailor.com', hint: '(browser tab)' },
  { value: 'priyo', icon: 'fa-solid fa-paper-plane', color: '#34d399', label: 'priyo.email', hint: '(API, no browser tab · recommended)' },
  { value: 'grabmail', icon: 'fa-solid fa-envelope-open-text', color: '#a3e635', label: 'grabmail.io', hint: '(API, no browser tab)' },
  // DISABLED (no longer offered): { value: 'guerrilla', icon: 'fa-solid fa-mask', color: '#a78bfa', label: 'Guerrilla Mail', hint: 'API, no browser tab' },
];

const MI_ALL_COLS = ['id', 'uname', 'name', 'email', 'password', 'cookies', 'health', 'created', 'actions'];

// Health pill for one account row. Mirrors ig_backup.is_damaged()
// (Failed/Banned, 'Dead:…' note, or 3+ failed submits) so the list shows
// exactly what "Leave out damaged" will skip.
function miIsDamaged(a) {
  const status = String((a && a.status) || '');
  const extra = String((a && a.extra) || '');
  const deadReason = (a && (a.dead_reason || (a.extra && a.extra.dead_reason))) || '';
  const attempts = parseInt((a && a.attempts) || 0, 10) || 0;
  return status === 'Failed' || status === 'Banned' || extra.indexOf('Dead:') === 0 || Boolean(deadReason) || attempts >= 3;
}

function miHealthBadge(a) {
  const status = String((a && a.status) || '');
  if (miIsDamaged(a)) {
    return '<span class="badge-pill bg-rose" title="Failed / banned / dead session — skipped by “Leave out damaged”">Damaged</span>';
  }
  if (status.indexOf('Submitting') === 0) {
    return '<span class="badge-pill" style="background: rgba(245,158,11,.15); color: #fbbf24;" title="Claimed by a running drain">Busy</span>';
  }
  if (status.indexOf('Submitted') === 0 || (a && (a.tg_submitted || a.nitro_submitted || a.coinsta_submitted))) {
    return '<span class="badge-pill" style="background: rgba(56,189,248,.15); color: #38bdf8;" title="Already submitted to a bot">Used</span>';
  }
  if (status === 'MetaCreated') {
    return '<span class="badge-pill bg-muted" title="Meta-only (no Instagram joined)">Meta</span>';
  }
  const f = parseInt((a && a.followed) || 0, 10) || 0;
  const five = f >= 5
    ? ' <span class="badge-pill" style="background: rgba(244,114,182,.15); color: #f472b6;" title="Already followed 5 profiles — the Taskly cookie task takes these first">5 follows</span>'
    : '';
  return '<span class="badge-pill bg-emerald" title="Healthy">OK</span>' + five;
}

// Minimal CSV parser (quoted commas + escaped quotes) for the import preview.
function miParseCsvPreview(text) {
  const rows = [];
  let cur = [''];
  let inQ = false;
  const s = String(text || '').replace(/^\uFEFF/, '');
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (inQ) {
      if (c === '"') {
        if (s[i + 1] === '"') { cur[cur.length - 1] += '"'; i++; }
        else inQ = false;
      } else {
        cur[cur.length - 1] += c;
      }
    } else if (c === '"') {
      inQ = true;
    } else if (c === ',') {
      cur.push('');
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && s[i + 1] === '\n') i++;
      rows.push(cur);
      cur = [''];
    } else {
      cur[cur.length - 1] += c;
    }
  }
  if (cur.length > 1 || (cur.length === 1 && cur[0] !== '')) rows.push(cur);
  if (!rows.length) return { header: [], rows: [] };
  const header = rows[0].map((h) => h.trim());
  return { header, rows: rows.slice(1).filter((r) => r.some((cell) => String(cell).trim() !== '')) };
}

function miRowIsDamaged(header, row) {
  const idx = (name) => header.indexOf(name);
  const at = (name) => {
    const i = idx(name);
    return i === -1 ? '' : String(row[i] == null ? '' : row[i]);
  };
  const status = at('status');
  if (status === 'Failed' || status === 'Banned') return true;
  const attempts = parseInt(at('attempts') || '0', 10) || 0;
  if (attempts >= 3) return true;
  return false;
}

// =============================================================================
// 2. TEMPLATE BUILDERS (HTML GENERATORS)
// =============================================================================

function miMailOptionsHtml(kind) {
  return MI_MAIL_PROVIDERS.filter((m) => !m.disabled).map((m, i) => `
    <label class="creator-option">
      <input type="radio" name="mi-mail-${kind}" value="${m.value}" ${m.value === 'grabmail' ? 'checked' : ''}>
      <i class="${m.icon}" style="color: ${m.color};"></i> ${m.label}${m.hint ? ` <span class="creator-option-hint">${m.hint}</span>` : ''}
    </label>`).join('');
}

function miCreatorPanelHtml(def) {
  const k = def.kind;
  const cols = [
    ['id', '# (Index)'], ['uname', 'Username'], ['name', 'Name'], ['email', 'Email'],
    ['password', 'Password'], ['cookies', k === 'meta' ? 'Number' : 'Cookies'], ['health', 'Health'], ['created', 'Created'], ['actions', 'Actions'],
  ];
  const colMenu = cols.map(([col, label]) => `
    <label class="creator-col-option">
      <input type="checkbox" class="metainsta-col-cb" data-col="${col}" checked> ${label}
    </label>`).join('');

  return `
  <div class="page-title-box">
    <div class="page-title-row">
      <div>
        <h2><i class="${def.icon}" style="color: ${def.accent};"></i> ${def.title}</h2>
        <p>${def.subtitle}</p>
      </div>
      <div class="page-title-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-role="export-full" title="Save this list to a CSV file (passwords, cookies, mail sessions, 2FA)"><i class="fa-solid fa-download"></i> Export</button>
        <button type="button" class="btn btn-sm" data-role="import-open" title="Add accounts from a CSV file exported earlier" style="background: transparent; border: 1px solid transparent; color: var(--text-dim);"><i class="fa-solid fa-upload"></i> Import</button>
        ${k === 'ig' ? `<button type="button" class="btn btn-secondary btn-sm" data-role="check-health" title="Live-check saved Instagram accounts now (public profile lookup, no login) — dead ones get flagged Damaged after your OK"><i class="fa-solid fa-heart-pulse" style="color: var(--accent-green);"></i> Check health</button>` : ''}
        ${k === 'ig' ? `<button type="button" class="btn btn-secondary btn-sm" data-role="copy-lines" title="Copy EVERY account that has cookies, one per line: username|password|datr=..; ig_did=..; sessionid=..; ds_user_id=..; rur=.."><i class="fa-solid fa-list"></i> Copy all lines</button>` : ''}
        ${k === 'meta' ? `<button type="button" class="btn btn-secondary btn-sm" data-role="purge-numbered" title="Delete only the accounts that already have a number connected — accounts without a number stay"><i class="fa-solid fa-phone-slash" style="color: #f87171;"></i> Delete with number</button>` : ''}
        ${k === 'ig' ? `<button type="button" class="btn btn-secondary btn-sm" data-role="purge-damaged" title="Delete only the damaged rows (Failed / Banned / dead session / 3+ failed submits) — healthy accounts stay"><i class="fa-solid fa-user-slash" style="color: #f87171;"></i> Remove damaged</button>` : ''}
        <button type="button" class="btn btn-secondary btn-sm" data-role="clear" title="Delete EVERY account in THIS list — saved data is gone (files on disk stay)"><i class="fa-solid fa-trash-can"></i> Clear list</button>
        <button type="button" class="btn btn-secondary btn-sm" data-role="deep-clean" title="Delete orphaned session files, cookies and dead browser profiles from DISK — your saved account list is NOT touched. Stop the engine first."><i class="fa-solid fa-broom"></i> Clean files</button>
      </div>
    </div>
  </div>

  <div class="insta-stats-grid">
    <div class="insta-stat-card">
      <span class="insta-stat-label">${def.countLabel}</span>
      <span class="insta-stat-value" data-role="stat-total">0</span>
      <span class="insta-stat-sub">${def.countSub}</span>
    </div>
    <div class="insta-stat-card">
      <span class="insta-stat-label" style="color: var(--accent-green);">Engine State</span>
      <span class="insta-stat-value" style="color: var(--accent-green);" data-role="stat-running">IDLE</span>
      <span class="insta-stat-sub" data-role="state">IDLE</span>
    </div>
    <div class="insta-stat-card">
      <span class="insta-stat-label" style="color: var(--accent-cyan);">Saved</span>
      <span class="insta-stat-value" style="color: var(--accent-cyan);" data-role="stat-created">0</span>
      <span class="insta-stat-sub">${def.savedSub}</span>
    </div>
    ${k === 'meta' ? `<div class="insta-stat-card" title="Accounts with a phone number connected (OTP Lab) vs without">
      <span class="insta-stat-label" style="color: #4ade80;">With number</span>
      <span class="insta-stat-value" style="color: #4ade80;" data-role="stat-withnum">0</span>
      <span class="insta-stat-sub" data-role="stat-withnum-sub">0 without a number</span>
    </div>` : ''}
    ${k === 'ig' ? `<div class="insta-stat-card" title="Healthy accounts that already followed 5 profiles — the Taskly cookie task takes these first">
      <span class="insta-stat-label" style="color: #f472b6;">With 5 follows</span>
      <span class="insta-stat-value" style="color: #f472b6;" data-role="stat-follow5">0</span>
      <span class="insta-stat-sub" data-role="stat-follow5-sub">ready for the cookie task</span>
    </div>` : ''}
  </div>

  <div class="card-panel creator-panel">
    <div class="creator-grid">
      <div class="creator-field">
        <label>Parallel</label>
        <input type="number" class="form-control" data-role="concurrency" min="1" value="1">
      </div>
      <div class="creator-field">
        <label>Target (0 = ∞)</label>
        <input type="number" class="form-control" data-role="target" min="0" value="0">
      </div>
      <div class="creator-field creator-field--switch">
        <label>Headless</label>
        <label class="switch" title="Run browsers headless (no visible window)">
          <input type="checkbox" data-role="headless" checked>
          <span class="slider"></span>
        </label>
      </div>
      <div class="creator-field creator-field--switch" data-role="nord-rotate-field">
        <label>NordVPN rotate</label>
        <label class="switch" title="Switch to another NordVPN server (Canada / USA / Singapore) when Meta blocks the IP or the same failure repeats. NordVPN has no servers in Cameroon / Togo / Guinea, so those Add-number ranges need ProtonVPN. Needs Parallel = 1; the VPN is system-wide so it cannot rotate per slot.">
          <input type="checkbox" data-role="nord-rotate">
          <span class="slider"></span>
        </label>
      </div>
      <div class="creator-field creator-field--switch" data-role="proton-rotate-field">
        <label>ProtonVPN rotate</label>
        <label class="switch" title="Switch to another ProtonVPN server (Cameroon / Togo / Guinea) when Meta blocks the IP or the same failure repeats. Each swap picks a different server by name, so the exit IP really changes. One provider at a time — turning this on turns NordVPN off. Needs Parallel = 1.">
          <input type="checkbox" data-role="proton-rotate">
          <span class="slider"></span>
        </label>
      </div>
      <div class="mi-vpn" data-role="vpn-note" style="display:none">
        <i class="fa-solid fa-shield-halved"></i><span data-role="vpn-note-text"></span>
      </div>
      <style>
        .mi-vpn{flex:1 1 100%;order:8;display:flex;align-items:flex-start;gap:.5rem;padding:.45rem .7rem;border:1px solid var(--border,#2a3140);border-radius:10px;background:rgba(99,102,241,.07);font-size:.72rem;line-height:1.4;color:var(--text-muted,#94a3b8)}
        .mi-vpn i{margin-top:.15rem;color:#818cf8}
        .mi-vpn b{color:#c7d2fe;font-weight:600}
        .mi-vpn--warn{border-color:rgba(248,113,113,.45);background:rgba(248,113,113,.07);color:#fca5a5}
        .mi-vpn--warn i,.mi-vpn--warn b{color:#f87171}
        .creator-field--switch :disabled + .slider{opacity:.45;cursor:not-allowed}
        .creator-field--switch :disabled ~ .slider{opacity:.45}
        .creator-field--switch:has(input:disabled) > label:first-child{opacity:.45}
      </style>
      ${k === 'meta' ? `
      <div class="creator-field creator-field--switch">
        <label>Add number</label>
        <label class="switch" title="After the account passes human verification, add a Zenex phone number to it IN THE SAME browser session (Account Center → two-factor → SMS), type the SMS code and save the account marked “number connected”. Uses the Zenex key and the ranges picked on the OTP Lab page. Each account buys one number.">
          <input type="checkbox" data-role="add-number">
          <span class="slider"></span>
        </label>
        <span class="muted" data-role="add-number-hint" style="font-size:.7rem;"></span>
      </div>
      <div class="creator-field creator-field--switch">
        <label>Connect Meta Horizon</label>
        <label class="switch" title="After the Meta account passes verification, finish the horizon.meta.com onboarding in the same browser session (profile name + username, Private, starter avatar).">
          <input type="checkbox" data-role="horizon">
          <span class="slider"></span>
        </label>
      </div>
      <div data-role="number-panel" class="mi-np" style="display:none">
        <style>
          .mi-np{flex:1 1 100%;order:9;margin:.2rem 0 .4rem;padding:.8rem 1rem;border:1px solid var(--border,#2a3140);border-radius:12px;background:linear-gradient(180deg,rgba(99,102,241,.06),rgba(255,255,255,.01))}
          .mi-np-head{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap;margin-bottom:.7rem}
          .mi-np-title{font-size:.78rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase;display:flex;align-items:center;gap:.45rem}
          .mi-np-count{font-size:.7rem;padding:.1rem .5rem;border-radius:999px;background:rgba(99,102,241,.18);color:#a5b4fc;font-weight:600}
          .mi-np-sp{flex:1}
          .mi-np-rs{display:flex;align-items:center;gap:.45rem;font-size:.72rem;color:var(--text-muted,#94a3b8)}
          .mi-np-rs input{width:4rem;padding:.3rem .5rem;border-radius:8px;border:1px solid var(--border,#2a3140);background:rgba(255,255,255,.03);color:inherit;text-align:center;font-weight:600}
          .mi-np-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:.5rem;max-height:230px;overflow:auto;padding:2px}
          .mi-np-card{display:flex;align-items:center;gap:.6rem;padding:.5rem .7rem;border:1px solid var(--border,#2a3140);border-radius:10px;cursor:pointer;transition:border-color .15s,background .15s}
          .mi-np-card:hover{border-color:rgba(129,140,248,.6)}
          .mi-np-card input{display:none}
          .mi-np-card:has(input:checked){border-color:#6366f1;background:rgba(99,102,241,.14)}
          .mi-np-dot{width:16px;height:16px;border-radius:50%;border:2px solid var(--border,#475569);flex:none;display:grid;place-items:center}
          .mi-np-card:has(input:checked) .mi-np-dot{border-color:#6366f1;background:#6366f1;box-shadow:inset 0 0 0 3px #1e1b4b}
          .mi-np-main{display:flex;flex-direction:column;min-width:0;gap:1px}
          .mi-np-rng{font-family:ui-monospace,monospace;font-size:.8rem;font-weight:600}
          .mi-np-sub{font-size:.68rem;color:var(--text-muted,#94a3b8);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
          .mi-np-tag{margin-left:auto;font-size:.62rem;padding:.12rem .45rem;border-radius:999px;background:rgba(148,163,184,.15);color:#cbd5e1;white-space:nowrap}
        </style>
        <div class="mi-np-head">
          <span class="mi-np-title"><i class="fa-solid fa-tower-cell"></i> Number ranges <span class="mi-np-count" data-role="number-count">0 selected</span></span>
          <span class="mi-np-sp"></span>
          <label class="mi-np-rs">Resend up to <input type="number" min="0" max="60" data-role="number-resend" value="20"> times</label>
          <button type="button" class="btn btn-secondary btn-sm" data-role="number-reload" title="Reload ranges from Zenex"><i class="fa-solid fa-rotate"></i></button>
        </div>
        <div data-role="number-list" class="mi-np-list"></div>
      </div>` : ''}
      ${k === 'ig' ? `
      <div class="creator-field creator-field--switch">
        <label>Follow (5)</label>
        <label class="switch" title="Follow 5 suggested profiles after creating the account (required by the PayGo cookie task). The count is saved on the account, so the PayGo cookie pool drain skips its own follow step for accounts that already followed 5. Off = the follow step is skipped entirely. On: an account that follows fewer than 5 is NOT added to the IG list (the slot logs “Follow incomplete”).">
          <input type="checkbox" data-role="follow">
          <span class="slider"></span>
        </label>
      </div>
      <div class="creator-field">
        <label>Follow Mode</label>
        <select class="form-control" data-role="follow-mode" title="Method used to follow 5 profiles: Web (in-browser UI clicks), Private API (fast in-tab API requests), or Multi-Insta (standalone Selenium engine from multi_insta.exe).">
          <option value="ui" selected>Web (Browser UI)</option>
          <option value="api">Private API</option>
          <option value="multi">Multi-Insta Engine</option>
        </select>
      </div>
      <div class="creator-field">
        <label>Meta Method</label>
        <select class="form-control" data-role="meta-flow" title="Old way = the tested Meta creation flow (default). New way (experimental) = 1:1 PC tool post-OTP state machine (auth.meta.com, account chooser, avatar upload, interactive checks); if not conclusive normal checks still run.">
          <option value="old" selected>Old way (tested)</option>
          <option value="new">New way (experimental)</option>
        </select>
      </div>
      <div class="creator-field creator-field--switch">
        <label>Bio via API</label>
        <label class="switch" title="Set a random bio (from ig_media/bios.txt) through the API after the account is created.">
          <input type="checkbox" data-role="api-bio">
          <span class="slider"></span>
        </label>
      </div>
      <div class="creator-field creator-field--switch">
        <label>Profile photo via API</label>
        <label class="switch" title="Upload a random image from the ig_media folder as the profile picture, through the API.">
          <input type="checkbox" data-role="api-avatar">
          <span class="slider"></span>
        </label>
      </div>
      <div class="creator-field creator-field--switch">
        <label>First post via API</label>
        <label class="switch" title="Publish a random image from the ig_media folder (caption from captions.txt) through the API.">
          <input type="checkbox" data-role="api-post">
          <span class="slider"></span>
        </label>
      </div>` : ''}
      <div class="creator-field creator-field--wide">
        <label>${def.usernameLabel}</label>
        <input type="text" class="form-control" data-role="username" placeholder="${def.usernamePlaceholder}">
      </div>
    </div>

    <div class="creator-services">
      <div class="creator-service">
        <div class="creator-service-title"><i class="fa-solid fa-envelope" style="color: var(--accent-cyan);"></i> Mail Inbox</div>
        <div class="creator-options">${miMailOptionsHtml(k)}</div>
        <div class="creator-service-note">tempmail.fish inbox type:
          <select class="form-control" data-role="mail-mode" style="display:inline-block;width:auto;margin-left:6px;">
            <option value="api">API (Premium, new inboxes on premium domains)</option>
            <option value="web">Web (free browser inbox)</option>
          </select>
        </div>
        <div class="creator-service-note">Address style (API inboxes):
          <select class="form-control" data-role="mail-alias" style="display:inline-block;width:auto;margin-left:6px;">
            <option value="random">Random (e.g. 5uln0arvbkq@…)</option>
            <option value="name">Name-like (e.g. emmasmith482@…)</option>
          </select>
        </div>
      </div>

      <div class="creator-service">
        <div class="creator-service-title"><i class="fa-solid fa-shield-halved" style="color: var(--accent-purple);"></i> Captcha Solver</div>
        <div class="creator-options">
          <label class="creator-option" title="Visual challenge solver via in-browser YOLOv5 ONNX AI extension">
            <input type="radio" name="mi-captcha-${k}" value="extension" checked>
            <i class="fa-solid fa-eye" style="color: var(--accent-green);"></i> Visual AI (JA) <span class="creator-option-hint">(YOLOv5 ONNX)</span>
          </label>
        </div>
        <div class="creator-service-note">Visual AI (YOLOv5 ONNX) is the only enabled solver — fast &amp; lightweight.</div>
      </div>
    </div>

    <div data-role="progress-box" style="display: none; margin-top: 1rem;">
      <div style="display: flex; justify-content: space-between; font-size: 0.8rem; margin-bottom: 0.35rem;">
        <span data-role="progress-label" style="color: var(--text-dim);">Creating accounts...</span>
        <span data-role="progress-pct" style="font-weight: 700; color: var(--accent-purple);"></span>
      </div>
      <div class="insta-progress-track">
        <div data-role="progress-bar" class="insta-progress-fill" style="width: 100%;"></div>
      </div>
    </div>

    <div class="creator-actions">
      <button type="button" class="btn btn-primary" data-role="start"><i class="fa-solid fa-play"></i> ${def.startLabel}</button>
      <button type="button" class="btn btn-danger" data-role="stop" style="display: none;"><i class="fa-solid fa-stop"></i> Stop</button>
      <span data-role="engine-hint" class="creator-hint" style="display: none; color: #f87171;">Mining engine not installed on this machine.</span>
      <span class="creator-hint">${def.flowHint}</span>
    </div>
  </div>

  <div class="card-panel" style="margin-top: 1.25rem;">
    <div class="insta-results-header">
      <div class="insta-tab-row">
        <button type="button" class="insta-tab active">
          <span>Created Accounts</span>
          <span class="badge-pill bg-muted" data-role="badge-all">0</span>
        </button>
      </div>
      <div class="creator-results-tools">
        <div class="creator-sort">
          <span style="font-size: 0.75rem; color: var(--text-dim);"><i class="fa-solid fa-arrow-down-short-wide"></i></span>
          <select class="form-control" data-role="sort" style="font-size: 0.8rem; padding: 0.35rem 0.6rem; width: auto;" title="Sort accounts">
            <option value="newest" selected>⬇️ Newest First</option>
            <option value="oldest">⬆️ Oldest First</option>
            <option value="uname_asc">🔤 Username (A-Z)</option>
            <option value="uname_desc">🔤 Username (Z-A)</option>
            <option value="name_asc">👤 Name (A-Z)</option>
            <option value="email_asc">✉️ Email (A-Z)</option>
          </select>
        </div>
        <select class="form-control" data-role="per-page" style="font-size: 0.8rem; padding: 0.35rem 0.6rem; width: auto;">
          <option value="10" selected>10 / page</option>
          <option value="25">25 / page</option>
          <option value="50">50 / page</option>
          <option value="100">100 / page</option>
        </select>

        <button type="button" class="btn btn-secondary btn-sm" data-role="combo" style="display: flex; align-items: center; gap: 6px; padding: 0.35rem 0.65rem;" title="Download combos for this workspace">
          <i class="fa-solid fa-file-export" style="color: var(--accent-green);"></i>
          <span>Combo</span>
        </button>

        <div class="dropdown-wrapper" style="position: relative;">
          <button type="button" class="btn btn-secondary btn-sm" data-role="col-toggle" style="display: flex; align-items: center; gap: 6px; padding: 0.35rem 0.65rem;" title="Show or hide table columns">
            <i class="fa-solid fa-table-columns" style="color: var(--accent-cyan);"></i>
            <span>Columns</span>
            <i class="fa-solid fa-chevron-down" style="font-size: 0.65rem; opacity: 0.7;"></i>
          </button>
          <div data-role="col-menu" class="creator-col-menu" style="display: none;">
            <div class="creator-col-menu-head">
              <span>Columns</span>
              <button type="button" data-role="cols-reset">Reset All</button>
            </div>
            ${colMenu}
          </div>
        </div>

        <div style="min-width: 170px;">
          <input type="search" name="mi-filter-${k}" autocomplete="off" readonly onfocus="this.removeAttribute('readonly')" autocapitalize="off" spellcheck="false" class="form-control" data-role="search" placeholder="Filter results..." style="font-size: 0.8rem; padding: 0.35rem 0.75rem;">
        </div>
      </div>
    </div>

    <div class="table-wrap">
      <table class="metainsta-table">
        <thead>
          <tr>
            <th style="cursor: pointer; user-select: none;" data-role="th" data-sort="newest" data-col="id" title="Click to toggle Newest/Oldest"># <span data-role="sort-icon-id" style="font-size: 0.72rem; color: var(--accent-purple); margin-left: 2px;">▼</span></th>
            <th style="cursor: pointer; user-select: none;" data-role="th" data-sort="uname_asc" data-col="uname" title="Click to sort by Username">Uname <span data-role="sort-icon-uname" style="font-size: 0.72rem; opacity: 0.4; margin-left: 2px;">⇅</span></th>
            <th style="cursor: pointer; user-select: none;" data-role="th" data-sort="name_asc" data-col="name" title="Click to sort by Name">Name <span data-role="sort-icon-name" style="font-size: 0.72rem; opacity: 0.4; margin-left: 2px;">⇅</span></th>
            <th style="cursor: pointer; user-select: none;" data-role="th" data-sort="email_asc" data-col="email" title="Click to sort by Email">Email <span data-role="sort-icon-email" style="font-size: 0.72rem; opacity: 0.4; margin-left: 2px;">⇅</span></th>
            <th data-col="password">Password</th>
            <th data-col="cookies">${k === 'meta' ? 'Number' : 'Cookies'}</th>
            <th data-col="health" title="OK = healthy · Damaged = Failed/Banned/dead session (skipped by “Leave out damaged”) · Busy = claimed by a running drain · Used = already submitted">Health</th>
            <th style="cursor: pointer; user-select: none;" data-role="th" data-sort="newest" data-col="created" title="Click to sort by Creation Time">Created <span data-role="sort-icon-created" style="font-size: 0.72rem; opacity: 0.4; margin-left: 2px;">⇅</span></th>
            <th data-col="actions" style="text-align: right;">Actions</th>
          </tr>
        </thead>
        <tbody data-role="results"></tbody>
      </table>
    </div>

    <div data-role="pagination" class="metainsta-pagination"></div>
  </div>

  <div class="card-panel" style="margin-top: 1.25rem;">
    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.6rem;">
      <h3 class="panel-header" style="margin: 0;"><i class="fa-solid fa-terminal"></i> Live Engine Log (SSE)</h3>
      <div style="display: flex; gap: 0.5rem; align-items: center;">
        <label style="display: flex; align-items: center; gap: 0.4rem; font-size: 0.78rem; color: var(--text-dim);">
          <input type="checkbox" data-role="autoscroll" checked> Auto-scroll
        </label>
        <button type="button" class="btn btn-secondary btn-sm" data-role="copy-log">Copy Log</button>
        <button type="button" class="btn btn-secondary btn-sm" data-role="clear-log">Clear Log</button>
      </div>
    </div>
    <div data-role="log" class="log-container" style="height: 220px; overflow-y: auto; background: #060910; border: 1px solid var(--border-color); border-radius: 8px; padding: 0.75rem; font-family: var(--font-mono); font-size: 0.78rem; white-space: pre-wrap;"></div>
  </div>
  ${window.NovaDiag ? NovaDiag.renderHtml(def.kind, def.kind) : ''}`;
}

// =============================================================================
// 3. SHARED MODAL MANAGERS
// =============================================================================

const MiModals = {
  confirmDelete: null,
  pendingDeleteResolver: null,

  initDeleteConfirm() {
    const modal = document.getElementById('modal-metainsta-confirm-delete');
    const title = document.getElementById('metainsta-delete-modal-title');
    const msg = document.getElementById('metainsta-delete-modal-msg');
    const sub = document.getElementById('metainsta-delete-modal-sub');
    const targetBox = document.getElementById('metainsta-delete-modal-target-box');
    const targetText = document.getElementById('metainsta-delete-modal-target-text');
    const btnSubmit = document.getElementById('btn-metainsta-confirm-delete-submit');

    const resolve = (val) => {
      if (this.pendingDeleteResolver) {
        const fn = this.pendingDeleteResolver;
        this.pendingDeleteResolver = null;
        fn(val);
      }
    };

    if (btnSubmit) {
      btnSubmit.addEventListener('click', () => {
        resolve(true);
        if (modal) closeModal(modal);
      });
    }

    if (modal) {
      modal.querySelectorAll('[data-close], .close-modal').forEach((b) => {
        b.addEventListener('click', () => resolve(false));
      });
      modal.addEventListener('click', (e) => {
        if (e.target === modal) resolve(false);
      });
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && modal && modal.classList.contains('active')) {
        resolve(false);
      }
    });

    this.confirmDelete = ({ title: t, message: m, subtext: s, targetHtml: th, confirmText = 'Confirm Delete' } = {}) => {
      return new Promise((res) => {
        if (!modal) {
          res(window.confirm(m || 'Are you sure you want to delete?'));
          return;
        }
        if (this.pendingDeleteResolver) this.pendingDeleteResolver(false);
        this.pendingDeleteResolver = res;

        if (title) title.textContent = t || 'Delete Account';
        if (msg) msg.textContent = m || 'Are you sure you want to delete this account?';
        if (sub) sub.textContent = s || 'This action cannot be undone.';
        if (targetText) targetText.innerHTML = th || '';
        if (targetBox) targetBox.style.display = th ? 'block' : 'none';
        if (btnSubmit) btnSubmit.innerHTML = `<i class="fa-solid fa-trash-can"></i> ${confirmText}`;
        openModal(modal);
      });
    };
  },

  initEditAccount(onSaved) {
    const editModal = document.getElementById('modal-metainsta-edit');
    const editForm = document.getElementById('form-metainsta-edit');
    if (!editForm) return editModal;

    editForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const id = document.getElementById('metainsta-edit-id').value;
      const patch = {
        username: document.getElementById('metainsta-edit-username').value.trim(),
        password: document.getElementById('metainsta-edit-password').value.trim(),
        email: document.getElementById('metainsta-edit-email').value.trim(),
        name: document.getElementById('metainsta-edit-name').value.trim(),
      };
      try {
        const r = await (await fetch('/api/meta-insta/update', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, patch }),
        })).json();
        if (r.status === 'SUCCESS') {
          showToast('Account updated.', 'success');
          closeModal(editModal);
          if (typeof onSaved === 'function') await onSaved();
        } else {
          showToast(r.error || 'Update failed.', 'error');
        }
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
    return editModal;
  },

  initGlobalPassword() {
    const gpStatus = document.getElementById('global-pass-status');
    const gpModal = document.getElementById('modal-global-password');
    const gpForm = document.getElementById('form-global-password');
    const gpInput = document.getElementById('input-global-password');
    const gpBtn = document.getElementById('nav-item-global-pass');

    function renderStatus(pass) {
      if (!gpStatus) return;
      const isSet = Boolean(pass);
      gpStatus.textContent = isSet ? 'Set' : 'Not set';
      gpStatus.style.background = isSet ? 'rgba(16, 185, 129, 0.15)' : 'rgba(148, 163, 184, 0.15)';
      gpStatus.style.color = isSet ? '#34d399' : '#94a3b8';
    }

    async function load() {
      try {
        const r = await (await fetch('/api/meta-insta/settings')).json();
        const pass = (r && r.globalPassword) || '';
        if (gpInput) gpInput.value = pass;
        renderStatus(pass);
      } catch (e) {}
    }

    if (gpBtn && gpModal) {
      gpBtn.addEventListener('click', async () => { await load(); openModal(gpModal); });
    }
    if (gpForm) {
      gpForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const pass = ((gpInput && gpInput.value) || '').trim();
        try {
          const r = await (await fetch('/api/meta-insta/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ globalPassword: pass }),
          })).json();
          if (r && r.status === 'SUCCESS') {
            renderStatus(pass);
            closeModal(gpModal);
            showToast(pass ? 'Global password saved.' : 'Global password cleared (auto-generated passwords will be used).', 'success');
          } else {
            showToast((r && r.error) || 'Failed to save password.', 'error');
          }
        } catch (err) {
          showToast(err.message, 'error');
        }
      });
    }
    load();
  },
};

// =============================================================================
// 4. BROWSER PROFILE LAUNCHER (Nova Browser Parity)
// =============================================================================

async function miLaunchAccount(id, site, account) {
  site = site === 'mail' ? 'mail' : 'meta';
  if (!requireLicense('Active license key required to open browser profiles.')) return;
  const flightKey = `meta-open:${id}:${site}`;
  if (typeof tryClaimLaunch === 'function' && !tryClaimLaunch(flightKey)) {
    showToast('This session is already opening — please wait.', 'info');
    return;
  }
  try {
    const data = await (await fetch(`/api/meta-insta/prepare-launch?id=${encodeURIComponent(id)}&site=${site}`)).json();
    if (data.status !== 'SUCCESS') {
      showToast(data.error || 'Failed to prepare browser session.', 'error');
      return;
    }
    const url = data.url;
    const cookies = Array.isArray(data.cookies) ? data.cookies : [];
    let profile = typeof ProfileManager !== 'undefined' && ProfileManager.getProfile ? ProfileManager.getProfile(data.profileId) : null;
    if (!profile && typeof FingerprintGenerator !== 'undefined') {
      profile = FingerprintGenerator.generateProfile({
        name: data.profileName || 'Meta account',
        type: 'ANDROID_MOBILE',
        customUrl: url,
      });
      profile.id = data.profileId;
    }
    if (profile) {
      profile.name = data.profileName || profile.name;
      profile.cookies = cookies;
      profile.customUrl = url;
      if (typeof ProfileManager !== 'undefined' && ProfileManager.saveProfile) ProfileManager.saveProfile(profile);
    }
    if (typeof renderProfiles === 'function') renderProfiles();
    const extra = data.seeded ? 'persisted profile restored, ' : (data.persisted ? '' : 'no persisted profile, cookies only, ');
    showToast(`Opening ${(profile && profile.name) || 'session'} (${extra}${cookies.length} cookies, ${site} tab)...`, 'info');
    const out = await (await fetch('/api/launch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile: { ...(profile || {}), forceMobile: true }, url: [url], isSiteLauncher: false }),
    })).json();
    if (out.status === 'SUCCESS') {
      showToast(site === 'mail' ? 'Mail inbox opened in persisted session!' : 'Meta session opened in persisted session!', 'success');
    } else {
      showToast(out.error || out.message || 'Browser failed to launch.', 'error');
    }
    if (typeof syncActiveSessions === 'function') syncActiveSessions();
  } catch (e) {
    showToast(`Open failed: ${e.message}`, 'error');
  } finally {
    if (typeof freeLaunch === 'function') freeLaunch(flightKey);
  }
}

// =============================================================================
// 5. BATCHED LOG STREAM (RAF-Throttled)
// =============================================================================

function createLogStream(logEl, autoScrollEl) {
  const MAX_LINES = 600;
  let queue = [];
  let rafId = null;

  function flush() {
    rafId = null;
    if (!logEl || queue.length === 0) return;
    const auto = autoScrollEl ? autoScrollEl.checked : true;
    const frag = document.createDocumentFragment();
    for (const line of queue) {
      const row = document.createElement('div');
      row.textContent = line;
      frag.appendChild(row);
    }
    queue = [];
    logEl.appendChild(frag);
    while (logEl.childElementCount > MAX_LINES) logEl.removeChild(logEl.firstChild);
    if (auto) logEl.scrollTop = logEl.scrollHeight;
  }

  return {
    append(line) {
      if (!logEl) return;
      queue.push(line);
      if (!rafId) rafId = requestAnimationFrame(flush);
    },
    clear() {
      if (logEl) logEl.textContent = '';
      queue = [];
    },
    hasContent() {
      return Boolean(logEl && (logEl.textContent || '').trim());
    },
  };
}

// =============================================================================
// 6. WORKSPACE INSTANCE FACTORY (Single Workspace Controller)
// =============================================================================

function createCreatorWorkspace(root, def, state, shared) {
  const q = (role) => root.querySelector(`[data-role="${role}"]`);
  // Windows build ships build_mode.json with nord_rotate/proton_rotate:false -> hide both switches.
  fetch('/api/build-mode').then(r => r.json()).then(m => {
    if (!m) return;
    const off = [];
    if (m.nord_rotate === false) off.push(['nord-rotate-field', 'nordRotate']);
    if (m.proton_rotate === false) off.push(['proton-rotate-field', 'protonRotate']);
    off.forEach(([field, key]) => {
      const f = q(field);
      if (f) f.style.display = 'none';
      if (els[key]) els[key].checked = false;
    });
    if (off.length && els.vpnNote) els.vpnNote.style.display = 'none';
  }).catch(() => {});

  const els = {
    conc: q('concurrency'),
    target: q('target'),
    headless: q('headless'),
    nordRotate: q('nord-rotate'),
    protonRotate: q('proton-rotate'),
    vpnNote: q('vpn-note'),
    vpnNoteText: q('vpn-note-text'),
    follow: q('follow'),
    addNumber: q('add-number'),
    addNumberHint: q('add-number-hint'),
    horizon: q('horizon'),
    followMode: q('follow-mode'),
    metaFlow: q('meta-flow'),
    followApi: q('follow-api'),
    apiBio: q('api-bio'),
    apiAvatar: q('api-avatar'),
    apiPost: q('api-post'),
    username: q('username'),
    btnStart: q('start'),
    btnStop: q('stop'),
    btnExportFull: q('export-full'),
    btnImportOpen: q('import-open'),
    btnPurge: q('purge-damaged'),
    btnPurgeNum: q('purge-numbered'),
    statWithNum: q('stat-withnum'),
    statWithNumSub: q('stat-withnum-sub'),
    btnCheckHealth: q('check-health'),
    btnCopyLines: q('copy-lines'),
    btnClear: q('clear'),
    btnDeepClean: q('deep-clean'),
    statTotal: q('stat-total'),
    statRunning: q('stat-running'),
    statCreated: q('stat-created'),
    statFollow5: q('stat-follow5'),
    statFollow5Sub: q('stat-follow5-sub'),
    state: q('state'),
    progressBox: q('progress-box'),
    progressBar: q('progress-bar'),
    progressLabel: q('progress-label'),
    progressPct: q('progress-pct'),
    resultsList: q('results'),
    pager: q('pagination'),
    perPage: q('per-page'),
    sort: q('sort'),
    search: q('search'),
    log: q('log'),
    btnClearLog: q('clear-log'),
    btnCopyLog: q('copy-log'),
    autoScroll: q('autoscroll'),
    badgeAll: q('badge-all'),
    engineHint: q('engine-hint'),
    table: root.querySelector('.metainsta-table'),
    btnColToggle: q('col-toggle'),
    colMenu: q('col-menu'),
    btnColsReset: q('cols-reset'),
    combo: q('combo'),
  };

  const STORAGE_KEY_COLS = `nova_metainsta_cols_${def.kind}`;
  let page = 1;
  let currentSort = 'newest';

  // --- Logger ---
  const logger = createLogStream(els.log, els.autoScroll);

  // --- Column Visibility ---
  function getVisibleCols() {
    try {
      const stored = localStorage.getItem(STORAGE_KEY_COLS);
      if (stored) {
        const arr = JSON.parse(stored);
        if (Array.isArray(arr) && arr.length > 0) {
          const known = arr.filter((c) => MI_ALL_COLS.includes(c));
          return [...known, ...MI_ALL_COLS.filter((c) => !known.includes(c))];
        }
      }
    } catch (e) {}
    return MI_ALL_COLS.slice();
  }

  function applyColumnVisibility() {
    const visible = getVisibleCols();
    if (!els.table) return;
    MI_ALL_COLS.forEach((col) => {
      els.table.classList.toggle(`hide-col-${col}`, !visible.includes(col));
      const cb = root.querySelector(`.metainsta-col-cb[data-col="${col}"]`);
      if (cb) cb.checked = visible.includes(col);
    });
  }
  applyColumnVisibility();

  // --- Stats & Badges ---
  function myAccounts() {
    return state.accounts.filter((a) => (a.target || '') !== 'telegram' && ((def.kind === 'ig') === shared.isIgAccount(a)));
  }

  function updateStats() {
    const mine = myAccounts();
    if (els.statTotal) els.statTotal.textContent = String(mine.length);
    if (els.statCreated) els.statCreated.textContent = String(mine.length);
    if (els.statWithNum) {
      const wn = mine.filter((a) => a.phone_connected).length;
      els.statWithNum.textContent = String(wn);
      if (els.statWithNumSub) els.statWithNumSub.textContent = `${mine.length - wn} without a number`;
    }
    if (els.statFollow5) {
      const healthy = mine.filter((a) => !miIsDamaged(a));
      const f5 = healthy.filter((a) => (parseInt(a.followed, 10) || 0) >= 5).length;
      const need = healthy.filter((a) => (parseInt(a.followed, 10) || 0) < 5 && String(a.status || '').indexOf('Submitting') !== 0).length;
      els.statFollow5.textContent = String(f5);
      if (els.statFollow5Sub) els.statFollow5Sub.textContent = `${need} still need follows · ${mine.length - healthy.length} damaged`;
    }
    if (els.badgeAll) els.badgeAll.textContent = String(mine.length);

    // Sidebar badges
    const badgeMeta = document.getElementById('metainsta-badge-meta');
    const badgeIg = document.getElementById('metainsta-badge-ig');
    const isMeta = (a) => a && (a.target || '') !== 'telegram' && String(a.status || '') === 'MetaCreated';
    if (badgeMeta) badgeMeta.textContent = String(state.accounts.filter(isMeta).length);
    if (badgeIg) badgeIg.textContent = String(state.accounts.filter(shared.isIgAccount).length);

    const runningHere = def.kind === 'meta' ? state.meta_running : state.ig_running;

    if (els.statRunning) {
      els.statRunning.textContent = runningHere ? 'RUNNING' : 'IDLE';
      els.statRunning.style.color = runningHere ? 'var(--accent-green)' : 'var(--text-muted)';
    }
    if (els.state) {
      els.state.textContent = runningHere ? 'RUNNING' : 'IDLE';
      els.state.style.color = runningHere ? 'var(--accent-green)' : 'var(--text-muted)';
    }
    if (els.btnStart) {
      els.btnStart.disabled = !state.engineOk;
      els.btnStart.style.display = runningHere ? 'none' : 'inline-flex';
      els.btnStart.title = !state.engineOk ? 'Mining engine not installed on this machine' : '';
    }
    if (els.btnStop) els.btnStop.style.display = runningHere ? 'inline-flex' : 'none';
    if (els.progressBox) els.progressBox.style.display = runningHere ? 'block' : 'none';
    if (els.engineHint) els.engineHint.style.display = state.engineOk ? 'none' : 'inline';
  }

  // --- Sorting & Filtering ---
  function updateSortIndicators() {
    const icons = { 'sort-icon-id': '⇅', 'sort-icon-uname': '⇅', 'sort-icon-name': '⇅', 'sort-icon-email': '⇅', 'sort-icon-created': '⇅' };
    const mark = (id, char) => {
      const el = q(id);
      if (el) { el.textContent = char; el.style.color = 'var(--accent-purple)'; el.style.opacity = '1'; }
    };
    for (const [id, char] of Object.entries(icons)) {
      const el = q(id);
      if (el) { el.textContent = char; el.style.color = ''; el.style.opacity = '0.4'; }
    }
    if (currentSort === 'newest') { mark('sort-icon-id', '▼'); mark('sort-icon-created', '▼'); }
    else if (currentSort === 'oldest') { mark('sort-icon-id', '▲'); mark('sort-icon-created', '▲'); }
    else if (currentSort === 'uname_asc') mark('sort-icon-uname', '▲');
    else if (currentSort === 'uname_desc') mark('sort-icon-uname', '▼');
    else if (currentSort === 'name_asc') mark('sort-icon-name', '▲');
    else if (currentSort === 'email_asc') mark('sort-icon-email', '▲');
  }

  function getProcessedAccounts() {
    const query = ((els.search && els.search.value) || '').toLowerCase().trim();
    let list = myAccounts().map((a, idx) => ({ ...a, _origIndex: idx + 1 }));
    if (query) {
      list = list.filter((a) => `${a.instagram_username || ''} ${a.username || ''} ${a.email || ''} ${a.name || ''}`.toLowerCase().includes(query));
    }
    const sortVal = (els.sort && els.sort.value) || currentSort || 'newest';
    list.sort((a, b) => {
      if (sortVal === 'newest' || sortVal === 'oldest') {
        const tA = a.created_at ? new Date(a.created_at).getTime() : 0;
        const tB = b.created_at ? new Date(b.created_at).getTime() : 0;
        if (tA && tB && tA !== tB) return sortVal === 'newest' ? tB - tA : tA - tB;
        return sortVal === 'newest' ? (b._origIndex || 0) - (a._origIndex || 0) : (a._origIndex || 0) - (b._origIndex || 0);
      }
      if (sortVal === 'uname_asc') return (a.instagram_username || a.username || '').toLowerCase().localeCompare((b.instagram_username || b.username || '').toLowerCase());
      if (sortVal === 'uname_desc') return (b.instagram_username || b.username || '').toLowerCase().localeCompare((a.instagram_username || a.username || '').toLowerCase());
      if (sortVal === 'name_asc') return (a.name || '').toLowerCase().localeCompare((b.name || '').toLowerCase());
      if (sortVal === 'email_asc') return (a.email || '').toLowerCase().localeCompare((b.email || '').toLowerCase());
      return 0;
    });
    return list;
  }

  function perPageCount() {
    return Math.max(1, parseInt((els.perPage && els.perPage.value) || '10', 10) || 10);
  }

  function renderResults() {
    updateSortIndicators();
    const filtered = getProcessedAccounts();
    const total = filtered.length;
    const pp = perPageCount();
    const pages = Math.max(1, Math.ceil(total / pp));
    if (page > pages) page = pages;
    if (page < 1) page = 1;
    const start = (page - 1) * pp;
    const slice = filtered.slice(start, start + pp);

    if (slice.length === 0) {
      const colCount = getVisibleCols().length || 1;
      els.resultsList.innerHTML = `
        <tr><td colspan="${colCount}"><div class="insta-empty-state">
          <i class="fa-solid fa-wand-magic-sparkles" style="font-size: 2rem; color: var(--text-muted); opacity: 0.5; margin-bottom: 0.5rem;"></i>
          <p>No accounts yet. Set Parallel + Target and click <strong>${def.startLabel}</strong>.</p>
        </div></td></tr>`;
    } else {
      els.resultsList.innerHTML = slice.map((a, i) => {
        const n = start + i + 1;
        const u = a.instagram_username || a.username || '';
        const masked = (a.password || '').replace(/.(?=.{3})/g, '•');
        const cVal = a.cookies || a.cookie || '';
        return `
        <tr>
          <td data-col="id" style="color: var(--text-muted); font-variant-numeric: tabular-nums;" title="Original Order: #${a._origIndex}">${n}</td>
          <td data-col="uname" class="mono"><span>${escapeHtml(u || '—')}</span> <button type="button" class="btn btn-secondary btn-sm" data-copyuname="${a.id}" title="Copy username" style="padding: 0.15rem 0.45rem;"><i class="fa-solid fa-copy"></i></button></td>
          <td data-col="name">${escapeHtml(a.name || '—')}${a.horizon_connected ? ` <span title="Meta Horizon connected${a.horizon_username ? ' — @' + escapeHtml(a.horizon_username) : ''}" style="display:inline-flex;align-items:center;gap:3px;margin-left:4px;padding:1px 6px;border-radius:999px;font-size:.68rem;background:rgba(167,139,250,.15);color:#a78bfa;border:1px solid rgba(167,139,250,.35);"><i class="fa-solid fa-vr-cardboard"></i>Horizon</span>` : ''}</td>
          <td data-col="email" class="mono"><span>${escapeHtml(a.email || '—')}</span><button type="button" class="btn btn-secondary btn-sm" data-copyemail="${a.id}" title="Copy email" style="padding: 0.15rem 0.45rem;"><i class="fa-solid fa-copy"></i></button></td>
          <td data-col="password" class="mono"><span title="Use Copy for the full combo">${escapeHtml(masked || '—')}</span> <button type="button" class="btn btn-secondary btn-sm" data-copypass="${a.id}" title="Copy password" style="padding: 0.15rem 0.45rem;"><i class="fa-solid fa-copy"></i></button></td>
          <td data-col="cookies" class="mono">${def.kind === 'meta' ? (a.phone_connected ? '<span style="color:#4ade80;font-size:1.1rem;" title="'+escapeHtml(a.phone_number||'')+'">✓</span>' : '<span style="color:#f87171;font-size:1.1rem;">✗</span>') : `<span title="${escapeHtml(cVal || '—')}">${escapeHtml(cVal.slice(0, 20) + (cVal.length > 20 ? '…' : '') || '—')}</span> <button type="button" class="btn btn-secondary btn-sm" data-copyrawcookie="${a.id}" title="Copy cookies only (datr=..; ig_did=..; sessionid=..; ds_user_id=..; rur=..)" style="padding: 0.15rem 0.45rem;"><i class="fa-solid fa-cookie"></i></button> <button type="button" class="btn btn-secondary btn-sm" data-copyline="${a.id}" title="Copy one line: username|password|datr=..; ig_did=..; sessionid=..; ds_user_id=..; rur=.." style="padding: 0.15rem 0.45rem;"><i class="fa-solid fa-list"></i></button>`}</td>
          <td data-col="health">${miHealthBadge(a)}</td>
          <td data-col="created" style="color: var(--text-muted); font-size: 0.78rem; white-space: nowrap;">${escapeHtml(a.created_at || '—')}</td>
          <td data-col="actions"><div class="metainsta-actions">
            ${def.kind === 'meta' ? '' : `<button type="button" class="btn btn-primary btn-sm" data-open-meta="${a.id}" title="Open persisted Meta session (auth.meta.com)${a.metaPersisted === false ? ' — no persisted profile, cookies only' : ''}"><i class="fa-brands fa-meta"></i> Meta</button>
            ${((a.mail_provider || 'mailtd') !== 'mailtd' || a.mailPersisted === false) ? '' : `<button type="button" class="btn btn-secondary btn-sm" data-open-mail="${a.id}" title="Open persisted mail inbox (mail.td)"><i class="fa-solid fa-envelope"></i> Mail</button>`}
            <button type="button" class="btn btn-secondary btn-sm" data-copy="${a.id}" title="Copy uname|pass|email|cookie"><i class="fa-solid fa-copy"></i></button>
            ${(a.twofa_secret || a.twofa_key || a.totp_secret) ? `<button type="button" class="btn btn-secondary btn-sm" data-copy2fa="${a.id}" title="Copy 2FA Key: ${escapeHtml(a.twofa_secret || a.twofa_key || a.totp_secret)}" style="color: #60a5fa;"><i class="fa-solid fa-key"></i></button>` : ''}
            <button type="button" class="btn btn-secondary btn-sm" data-cookie="${a.id}" title="Export saved browser cookies (JSON)"><i class="fa-solid fa-cookie-bite"></i></button>
            <button type="button" class="btn btn-secondary btn-sm" data-edit="${a.id}" title="Edit stored fields"><i class="fa-solid fa-pen"></i></button>`}
            <button type="button" class="btn btn-secondary btn-sm" data-del="${a.id}" title="Delete account" style="color: #f87171;"><i class="fa-solid fa-xmark"></i></button>
          </div></td>
        </tr>`;
      }).join('');
    }

    renderPagination(total, pages);
    wireRowButtons();
  }

  function renderPagination(total, pages) {
    if (!els.pager) return;
    const pp = perPageCount();
    const from = total === 0 ? 0 : (page - 1) * pp + 1;
    const to = Math.min(total, page * pp);
    let nums = [];
    if (pages <= 7) {
      for (let i = 1; i <= pages; i++) nums.push(i);
    } else {
      const set = new Set([1, 2, page - 1, page, page + 1, pages - 1, pages]);
      nums = [...set].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
    }
    let html = `<span>Showing ${from}–${to} of ${total}</span><div class="metainsta-page-btns">`;
    html += `<button type="button" class="btn btn-secondary btn-sm" data-pg="prev" ${page <= 1 ? 'disabled' : ''}>‹ Prev</button>`;
    let last = 0;
    for (const n of nums) {
      if (n - last > 1) html += `<span style="color: var(--text-muted);">…</span>`;
      html += `<button type="button" class="btn btn-sm ${n === page ? 'btn-primary' : 'btn-secondary'}" data-pg="${n}">${n}</button>`;
      last = n;
    }
    html += `<button type="button" class="btn btn-secondary btn-sm" data-pg="next" ${page >= pages ? 'disabled' : ''}>Next ›</button></div>`;
    els.pager.innerHTML = html;
    els.pager.querySelectorAll('[data-pg]').forEach((b) => {
      b.addEventListener('click', () => {
        const v = b.getAttribute('data-pg');
        if (v === 'prev' && page > 1) page -= 1;
        else if (v === 'next') page += 1;
        else page = parseInt(v, 10) || 1;
        renderResults();
      });
    });
  }

  function findAccount(id) {
    return state.accounts.find((x) => String(x.id) === String(id));
  }

  // --- Table Action Button Delegation ---
  let rowsDelegated = false;
  function wireRowButtons() {
    if (rowsDelegated || !els.resultsList) return;
    rowsDelegated = true;
    els.resultsList.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('button[data-del],button[data-copy],button[data-copy2fa],button[data-copypass],button[data-copyuname],button[data-copyemail],button[data-copyrawcookie],button[data-cookie],button[data-edit],button[data-open-meta],button[data-open-mail]');
      if (!btn) return;
      const d = btn.dataset;
      const id = d.del || d.copy || d.copy2fa || d.copypass || d.copyuname || d.copyemail || d.copyrawcookie || d.cookie || d.edit || d.openMeta || d.openMail;
      const a = findAccount(id);
      if (!a) return;

      if (d.del !== undefined) return handleDelete(a);
      if (d.copy !== undefined) {
        const combo = `${a.instagram_username || a.username || ''}|${a.password || ''}|${a.email || ''}|${a.cookies || a.cookie || ''}`;
        return navigator.clipboard.writeText(combo).then(() => showToast('Copied uname|pass|email|cookie!', 'success'));
      }
      if (d.copy2fa !== undefined) {
        const k2 = a.twofa_secret || a.twofa_key || a.totp_secret || '';
        return k2 ? navigator.clipboard.writeText(k2).then(() => showToast('2FA Key copied!', 'success')) : showToast('No 2FA Key found.', 'warning');
      }
      if (d.copypass !== undefined) return navigator.clipboard.writeText(a.password || '').then(() => showToast('Password copied!', 'success'));
      if (d.copyuname !== undefined) return navigator.clipboard.writeText(a.instagram_username || a.username || '').then(() => showToast('Username copied!', 'success'));
      if (d.copyemail !== undefined) return navigator.clipboard.writeText(a.email || '').then(() => showToast('Email copied!', 'success'));
      if (d.copyline !== undefined) {
        const uname = a.instagram_username || a.username || '';
        const ck = (a.cookies || a.cookie || '').replace(/\s+/g, ' ').trim();
        if (!ck) return showToast('No cookies found.', 'warning');
        const line = `${uname}|${a.password || ''}|${ck}`;
        return navigator.clipboard.writeText(line).then(() => showToast('Line copied!', 'success'));
      }
      if (d.copyrawcookie !== undefined) {
        return (a.cookies || a.cookie) ? navigator.clipboard.writeText(a.cookies || a.cookie).then(() => showToast('Cookies copied!', 'success')) : showToast('No cookies found.', 'warning');
      }
      if (d.cookie !== undefined) return handleCookieExport(a, btn);
      if (d.edit !== undefined) return handleEdit(a);
      if (d.openMeta !== undefined) return miLaunchAccount(a.id, 'meta', a);
      if (d.openMail !== undefined) return miLaunchAccount(a.id, 'mail', a);
    });
  }

  async function handleDelete(a) {
    const uname = a.instagram_username || a.username || 'Unknown';
    const email = a.email || 'N/A';
    const targetHtml = `
      <div style="display: flex; flex-direction: column; gap: 4px;">
        <div><strong style="color: var(--text-main);">Username:</strong> <span style="color: #60a5fa;">@${escapeHtml(uname)}</span></div>
        <div><strong style="color: var(--text-main);">Email:</strong> <span>${escapeHtml(email)}</span></div>
        ${a.name ? `<div><strong style="color: var(--text-main);">Name:</strong> <span>${escapeHtml(a.name)}</span></div>` : ''}
        <div style="font-size: 0.72rem; color: var(--text-dim); margin-top: 3px;"><strong>Record ID:</strong> ${escapeHtml(a.id)}</div>
      </div>`;
    const confirmed = await MiModals.confirmDelete({
      title: 'Delete Account',
      message: `Delete account @${uname}?`,
      subtext: 'This permanently removes the account credentials, 2FA secret, and cookie session files.',
      targetHtml,
      confirmText: 'Delete Account',
    });
    if (!confirmed) return;
    try {
      const res = await fetch('/api/meta-insta/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: a.id }),
      });
      if (res.ok) {
        showToast(`Account @${uname} deleted`, 'success');
        logger.append(`[storage] Deleted account @${uname} (${a.id}).`);
      } else {
        showToast('Failed to delete account', 'error');
      }
    } catch (err) {
      showToast('Error deleting account: ' + err.message, 'error');
    }
    await shared.refreshShared();
  }

  async function handleCookieExport(a, btn) {
    btn.disabled = true;
    try {
      const r = await (await fetch(`/api/meta-insta/cookies?id=${encodeURIComponent(a.id)}`)).json();
      if (!r || r.status !== 'SUCCESS' || !Array.isArray(r.cookies) || r.cookies.length === 0) {
        showToast('No saved cookies for this account.', 'warning');
        return;
      }
      const uname = a.instagram_username || a.username || a.id;
      const blob = new Blob([JSON.stringify(r.cookies, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `cookies_${uname}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      showToast(`Exported ${r.cookies.length} cookies.`, 'success');
    } catch (e) {
      showToast('Cookie export failed: ' + e.message, 'error');
    } finally {
      btn.disabled = false;
    }
  }

  function handleEdit(a) {
    if (!shared.editModal) return;
    document.getElementById('metainsta-edit-id').value = a.id;
    document.getElementById('metainsta-edit-username').value = a.instagram_username || a.username || '';
    const passEl = document.getElementById('metainsta-edit-password');
    passEl.value = '';
    passEl.placeholder = 'Leave empty to keep current';
    document.getElementById('metainsta-edit-email').value = a.email || '';
    document.getElementById('metainsta-edit-name').value = a.name || '';
    openModal(shared.editModal);
  }

  // --- VPN rotate: NordVPN or ProtonVPN, exactly one at a time ----------------
  // A number range's dialing prefix decides the country the exit IP must be in
  // (mirrors the PREFIX map in nova-otp.js). Togo ranges -> Togolese servers only;
  // NordVPN has none there, so ProtonVPN takes over automatically.
  const RANGE_COUNTRY = {
    '880': 'BD', '44': 'GB', '62': 'ID', '63': 'PH', '84': 'VN', '91': 'IN', '92': 'PK',
    '1': 'US', '60': 'MY', '65': 'SG', '66': 'TH', '7': 'RU', '95': 'MM', '977': 'NP',
    '94': 'LK', '224': 'GN', '223': 'ML', '228': 'TG', '229': 'BJ', '236': 'CF', '237': 'CM',
    '255': 'TZ', '261': 'MG', '374': 'AM', '32': 'BE', '47': 'NO', '49': 'DE'
  };
  const RANGE_PREFIXES = Object.keys(RANGE_COUNTRY).sort((a, b) => b.length - a.length);
  const rangeCountries = () => {
    let ranges = [];
    try { ranges = JSON.parse(localStorage.getItem('otp_ranges') || '[]') || []; } catch (e) { ranges = []; }
    const out = new Set();
    ranges.forEach((r) => {
      const digits = String(r).replace(/\D/g, '');
      const hit = RANGE_PREFIXES.find((p) => digits.startsWith(p));
      if (hit) out.add(RANGE_COUNTRY[hit]);
    });
    return [...out];
  };
  const VPN_NAMES = { nord: 'NordVPN', proton: 'ProtonVPN' };
  const vpnPools = { nord: null, proton: null };   // provider -> {ISO: server count}
  const vpnPool = (prov) => {
    if (vpnPools[prov]) return Promise.resolve(vpnPools[prov]);
    return fetch(`/api/vpn/countries?provider=${prov}`)
      .then((r) => r.json())
      .then((j) => { if (j && j.countries) vpnPools[prov] = j.countries; return vpnPools[prov]; })
      .catch(() => vpnPools[prov]);
  };
  const vpnSelected = () => (els.protonRotate && els.protonRotate.checked) ? 'proton'
    : ((els.nordRotate && els.nordRotate.checked) ? 'nord' : '');
  const setVpn = (prov) => {
    if (els.nordRotate) els.nordRotate.checked = prov === 'nord';
    if (els.protonRotate) els.protonRotate.checked = prov === 'proton';
  };
  function renderVpnUi() {
    const locked = Boolean(els.addNumber && els.addNumber.checked);
    const countries = locked ? rangeCountries() : [];
    const supports = (prov) => {
      const pool = vpnPools[prov];
      return !countries.length || !pool || countries.every((c) => pool[c]);
    };
    let current = vpnSelected();
    if (current && !supports(current)) {
      const other = current === 'nord' ? 'proton' : 'nord';
      setVpn(countries.length && supports(other) ? other : '');
      current = vpnSelected();
    }
    if (els.nordRotate) els.nordRotate.disabled = !supports('nord');
    if (els.protonRotate) els.protonRotate.disabled = !supports('proton');
    const note = els.vpnNote, textEl = els.vpnNoteText;
    if (!note || !textEl) return;
    const pool = current ? vpnPools[current] : null;
    const missing = ['nord', 'proton'].filter((p) => vpnPools[p] && !supports(p)).map((p) => VPN_NAMES[p]);
    let warn = false, msg = '';
    if (current) {
      // With Add number on, only the number's countries are in play — showing the
      // provider's whole pool (CM, GN, TG) next to "locked to TG" only confused people.
      const scope = (locked && countries.length) ? countries : Object.keys(pool || {});
      const total = (locked && countries.length && pool)
        ? countries.reduce((n, c) => n + (pool[c] || 0), 0) : null;
      msg = `Rotating <b>${VPN_NAMES[current]}</b> in <b>${scope.join(', ') || '—'}</b>`;
      if (total) msg += ` — ${total} server${total === 1 ? '' : 's'}, exit IP fixed by the Add-number ranges`;
      else if (locked && countries.length) msg += ' — exit IP fixed by the Add-number ranges';
      else msg += '. Turn Add number on to fix the exit IP to the number’s country.';
    } else if (locked && countries.length) {
      warn = true;
      msg = `Exit IP locked to <b>${countries.join(', ')}</b>, but ` +
        (missing.length ? `<b>${missing.join(' / ')}</b> has no server there.` : 'no rotate provider has a server there.') +
        (supports('proton') ? ' Turn on <b>ProtonVPN rotate</b>.' : '');
    }
    note.style.display = msg ? '' : 'none';
    note.classList.toggle('mi-vpn--warn', warn);
    textEl.innerHTML = msg;
  }
  const refreshVpnUi = () => {
    renderVpnUi();
    Promise.all([vpnPool('nord'), vpnPool('proton')]).then(renderVpnUi);
  };
  if (els.nordRotate) els.nordRotate.addEventListener('change', () => {
    if (els.nordRotate.checked) setVpn('nord');
    renderVpnUi();
  });
  if (els.protonRotate) els.protonRotate.addEventListener('change', () => {
    if (els.protonRotate.checked) setVpn('proton');
    renderVpnUi();
  });
  refreshVpnUi();

  // --- Engine Controls (Start / Stop) ---
  if (els.horizon) {
    try { els.horizon.checked = localStorage.getItem('mi_horizon') === '1'; } catch (e) {}
    els.horizon.addEventListener('change', () => {
      try { localStorage.setItem('mi_horizon', els.horizon.checked ? '1' : '0'); } catch (e) {}
    });
  }
  // "Add number" switch: remembered, and the hint says which ranges it will use (picked on the OTP Lab page)
  if (els.addNumber) {
    const refreshNumberHint = () => {
      let n = 0;
      try { n = (JSON.parse(localStorage.getItem('otp_ranges') || '[]') || []).length; } catch (e) {}
      if (els.addNumberHint) {
        els.addNumberHint.textContent = els.addNumber.checked
          ? (n ? `${n} range(s) from OTP Lab` : 'no range picked — open OTP Lab → Ranges')
          : '';
        els.addNumberHint.style.color = els.addNumber.checked && !n ? '#f87171' : '';
      }
    };
    try { els.addNumber.checked = localStorage.getItem('mi_add_number') === '1'; } catch (e) {}
    els.addNumber.addEventListener('change', () => {
      try { localStorage.setItem('mi_add_number', els.addNumber.checked ? '1' : '0'); } catch (e) {}
      refreshNumberHint();
      refreshVpnUi();
    });
    refreshNumberHint();

    // ranges picker, shown while the switch is on; shares the OTP Lab selection (localStorage otp_ranges)
    const panel = root.querySelector('[data-role="number-panel"]');
    const listEl = root.querySelector('[data-role="number-list"]');
    const resendEl = root.querySelector('[data-role="number-resend"]');
    const loadSel = () => { try { return JSON.parse(localStorage.getItem('otp_ranges') || '[]') || []; } catch (e) { return []; } };
    const countEl = root.querySelector('[data-role="number-count"]');
    const updCount = () => { if (countEl) countEl.textContent = listEl.querySelectorAll('input[data-rng]:checked').length + ' selected'; };
    const drawRanges = (rows) => {
      const sel = new Set(loadSel());
      const seen = new Set();
      const uniq = rows.filter((r) => !seen.has(r.range) && seen.add(r.range));
      listEl.innerHTML = uniq.length ? uniq.map((r) => `<label class="mi-np-card">
          <input type="checkbox" data-rng="${escapeHtml(r.range)}" ${sel.has(r.range) ? 'checked' : ''}><span class="mi-np-dot"></span>
          <span class="mi-np-main"><span class="mi-np-rng">${escapeHtml(r.range)}</span><span class="mi-np-sub">${r.hits || 0} hits · ${r.tries || 0} tries${r.otps ? ' · ' + r.otps + ' otp' : ''}</span></span>
          <span class="mi-np-tag">${escapeHtml(r.tag || r.service || '')}</span></label>`).join('')
        : '<span class="muted">no ranges — save the Zenex key on OTP Lab first</span>';
      updCount();
    };
    const withTogo = (rows) => rows.some((x) => x.range === '228979XXX') ? rows : rows.concat([{ range: '228979XXX', service: 'General', tag: 'Togo', hits: 0, tries: 0, otps: 0 }]);
    const fetchRanges = () => fetch('/api/otp/ranges').then((r) => r.json()).then((j) => drawRanges(withTogo(j.rows || []))).catch(() => {});
    const showPanel = () => { if (panel) panel.style.display = els.addNumber.checked ? '' : 'none'; if (els.addNumber.checked && !listEl.children.length) fetchRanges(); };
    listEl.addEventListener('change', () => {
      const picked = [...listEl.querySelectorAll('input[data-rng]:checked')].map((c) => c.dataset.rng);
      try { localStorage.setItem('otp_ranges', JSON.stringify(picked)); } catch (e) {}
      updCount();
      refreshNumberHint();
      refreshVpnUi();
    });
    try { resendEl.value = localStorage.getItem('otp_r') || '20'; } catch (e) {}
    resendEl.addEventListener('change', () => { try { localStorage.setItem('otp_r', JSON.stringify(parseInt(resendEl.value, 10) || 0)); } catch (e) {} });
    root.querySelector('[data-role="number-reload"]').addEventListener('click', fetchRanges);
    els.addNumber.addEventListener('change', showPanel);
    showPanel();
  }

  const otpLab = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } };
  els.btnStart.addEventListener('click', async () => {
    if (!requireLicense('Active license key required to create accounts.')) return;
    const isRunning = def.kind === 'meta' ? state.meta_running : state.ig_running;
    if (isRunning) {
      showToast('This workspace is already running.', 'info');
      return;
    }
    if (els.btnStart.disabled) return;
    els.btnStart.disabled = true;
    try {
      const mailRadio = root.querySelector(`input[name="mi-mail-${def.kind}"]:checked`);
      const captchaRadio = root.querySelector(`input[name="mi-captcha-${def.kind}"]:checked`);
      const body = {
        concurrency: parseInt(els.conc.value, 10) || 2,
        target: parseInt(els.target.value, 10) || 0,
        delay: 4,
        headless: Boolean(els.headless && els.headless.checked),
        nord_rotate: Boolean(els.nordRotate && els.nordRotate.checked),
        proton_rotate: Boolean(els.protonRotate && els.protonRotate.checked),
        // Locked to the Add-number country (Togo ranges -> Togolese exit IPs only).
        vpn_country: (els.addNumber && els.addNumber.checked) ? rangeCountries().join(',') : '',
        twofa: false,
        // Follow step toggle (IG workspace only). Absent element -> keep the
        // default (enabled) so Meta-only workspaces are unaffected.
        follow: els.follow ? Boolean(els.follow.checked) : true,
        // "Add number" (Meta workspace): the ranges / country code are the ones chosen on the OTP Lab page
        add_number: Boolean(els.addNumber && els.addNumber.checked),
        horizon: Boolean(els.horizon && els.horizon.checked),
        number_ranges: (() => { try { return JSON.parse(localStorage.getItem('otp_ranges') || '[]'); } catch (e) { return []; } })(),
        number_max_resend: otpLab('otp_r', 20),     // OTP Lab settings win: whatever is set there is used here
        number_timeout: otpLab('otp_t', 240),
        number_strip_cc: String(otpLab('otp_cc', '')),
        number_strip_cc: (() => { try { return JSON.parse(localStorage.getItem('otp_cc') || '""'); } catch (e) { return ''; } })(),
        api_bio: Boolean(els.apiBio && els.apiBio.checked),
        api_avatar: Boolean(els.apiAvatar && els.apiAvatar.checked),
        api_post: Boolean(els.apiPost && els.apiPost.checked),
        meta_flow: (els.metaFlow && els.metaFlow.value) || 'old',
        follow_mode: (els.followMode && els.followMode.value) || ((els.followApi && els.followApi.checked) ? 'api' : 'ui'),
        new_username: (els.username.value || '').trim() || undefined,
        mail_provider: (mailRadio && mailRadio.value) || 'grabmail',
        captcha_mode: (captchaRadio && captchaRadio.value) || 'extension',
        mode: def.mode,
      };
      let r;
      try {
        r = await (await fetch('/api/meta-insta/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })).json();
      } catch (e) {
        showToast(e.message, 'error');
        return;
      }
      if (r.status === 'SUCCESS') {
        if (def.kind === 'meta') state.meta_running = true;
        else state.ig_running = true;
        state.running = state.meta_running || state.ig_running;
        showToast(r.message || 'Creator started.', 'success');
        logger.append(`[controller] ${r.message || 'started'}`);
      } else {
        if (r.status === 'UNLICENSED' && typeof requireLicense === 'function') {
          requireLicense(r.error || 'Active license key required to create accounts.');
        }
        showToast(r.error || 'Failed to start.', 'error');
        logger.append(`[controller] ${r.error || 'start failed'}`);
      }
    } finally {
      els.btnStart.disabled = false;
    }
    await shared.refreshShared();
  });

  let stopBusy = false;
  els.btnStop.addEventListener('click', async () => {
    if (stopBusy) return;
    const runningHere = def.kind === 'meta' ? state.meta_running : state.ig_running;
    if (!runningHere) {
      showToast('Engine is not running.', 'info');
      return;
    }
    stopBusy = true;
    try {
      await fetch('/api/meta-insta/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: def.kind, mode: def.mode }),
      });
      if (def.kind === 'meta') state.meta_running = false;
      else state.ig_running = false;
      state.running = state.meta_running || state.ig_running;
      logger.append('[controller] Stop requested.');
    } finally {
      stopBusy = false;
    }
    await shared.refreshShared();
  });

  // --- Export and Utility Actions ---
  // NOTE: legacy per-format exports (CSV/TXT/XLSX buttons) were removed from
  // the UI — Export (full backup) + Import is the only path. Backend routes stay.

  // --- Import / Export (Meta + IG): one CSV both ways, cookies + mail
  // session + 2FA included, "leave out damaged" for both directions, plus
  // import how-many / newest-or-oldest. The modal lives once in index.html
  // and is wired once; each panel's button selects the active kind (export
  // scope + preview scope) before opening it.
  window.__miLoggers = window.__miLoggers || {};
  window.__miLoggers[def.kind] = logger;

  if (els.btnExportFull || els.btnImportOpen) {
    const openBackupModal = (tab) => {
      window.__miBackupKind = def.kind;
      const showImport = tab === 'import';
      const title = document.getElementById('ig-backup-kind-title');
      if (title) title.textContent = def.kind === 'meta' ? 'Meta' : 'IG';
      const action = document.getElementById('ig-backup-action-title');
      if (action) action.textContent = showImport ? 'Import' : 'Export';
      const pe = document.getElementById('ig-backup-pane-export');
      const pi = document.getElementById('ig-backup-pane-import');
      if (pe) pe.style.display = showImport ? 'none' : 'flex';
      if (pi) pi.style.display = showImport ? 'flex' : 'none';
      const list = state.accounts.filter((a) => (a.target || '') !== 'telegram' && ((def.kind === 'ig') === shared.isIgAccount(a)));
      const cnt = document.getElementById('ig-backup-count');
      if (cnt) cnt.textContent = `${list.length} account(s) in this list right now`;
      const dlbl = document.getElementById('ig-backup-download-label');
      if (dlbl) dlbl.textContent = `Export ${list.length} account(s)`;
      window.__miStagedText = '';
      const fi = document.getElementById('ig-backup-file-input');
      if (fi) fi.value = '';
      const badge = document.getElementById('ig-backup-file-badge');
      if (badge) { badge.style.display = 'none'; badge.innerHTML = ''; }
      const pv = document.getElementById('ig-backup-preview');
      if (pv) pv.textContent = '';
      const bi = document.getElementById('btn-ig-backup-import');
      if (bi) bi.disabled = true;
      openModal(document.getElementById('modal-ig-backup'));
    };
    if (els.btnExportFull) els.btnExportFull.addEventListener('click', () => openBackupModal('export'));
    if (els.btnImportOpen) els.btnImportOpen.addEventListener('click', () => openBackupModal('import'));
  }

  if (!window.__miBackupWired) {
    window.__miBackupWired = true;
    window.__miBackupKind = window.__miBackupKind || 'ig';
    window.__miStagedText = '';
    const modal = () => document.getElementById('modal-ig-backup');
    const cbExclude = () => document.getElementById('ig-backup-exclude-damaged');
    const btnDownload = () => document.getElementById('btn-ig-backup-download');
    const fileInput = () => document.getElementById('ig-backup-file-input');
    const preview = () => document.getElementById('ig-backup-preview');
    const cbSkip = () => document.getElementById('ig-backup-skip-existing');
    const btnImport = () => document.getElementById('btn-ig-backup-import');
    const miKindLabel = () => ((window.__miBackupKind || 'ig') === 'meta' ? 'Meta' : 'Instagram');
    const miBackupSay = (msg) => {
      const L = window.__miLoggers[window.__miBackupKind || 'ig'];
      if (L) L.append(msg);
    };

    if (btnDownload()) {
      btnDownload().addEventListener('click', () => {
        const k = window.__miBackupKind || 'ig';
        const ex = cbExclude() && cbExclude().checked ? '1' : '0';
        window.location = `/api/meta-insta/export-full?kind=${k}&exclude_damaged=${ex}`;
        showToast(ex === '1' ? `Exporting your ${miKindLabel()} accounts (damaged left out)…` : `Exporting your ${miKindLabel()} accounts…`, 'success');
      });
    }

    const refreshBackupPreview = () => {
      const pv = preview();
      const bi = btnImport();
      const staged = window.__miStagedText || '';
      if (!staged) {
        if (pv) pv.textContent = '';
        if (bi) bi.disabled = true;
        return;
      }
      try {
        const parsed = miParseCsvPreview(staged);
        const hasUser = parsed.header.includes('username') || parsed.header.includes('instagram_username');
        if (!hasUser) {
          if (pv) pv.innerHTML = '<span style="color: #f87171;">Not a Meta Creator backup — username columns missing.</span>';
          window.__miStagedText = '';
          if (bi) bi.disabled = true;
          return;
        }
        const rows = parsed.rows;
        const damaged = rows.filter((r) => miRowIsDamaged(parsed.header, r)).length;
        const k = window.__miBackupKind || 'ig';
        const mine = new Set(state.accounts
          .filter((a) => (a.target || '') !== 'telegram' && ((k === 'ig') === shared.isIgAccount(a)))
          .map((a) => String(a.instagram_username || a.username || '').toLowerCase()));
        const ui = parsed.header.indexOf('instagram_username') !== -1 ? 'instagram_username' : 'username';
        const uidx = parsed.header.indexOf(ui);
        const dup = rows.filter((r) => mine.has(String(r[uidx] || '').toLowerCase())).length;
        const names = rows.slice(0, 5)
          .map((r) => String(r[uidx] || '').trim()).filter(Boolean);
        const chips = names.map((n) => `<span class="badge-pill bg-muted" style="margin: 0 2px;">${escapeHtml(n)}</span>`).join('') +
          (rows.length > 5 ? ` <span style="color: var(--text-dim);">+${rows.length - 5} more</span>` : '');
        if (pv) {
          pv.innerHTML =
            `<strong style="color: var(--text-main);">${rows.length} row(s)</strong>` +
            ` · <span style="color: #f87171;">${damaged} damaged</span>` +
            ` · <span style="color: #a5b4fc;">${dup} already in list</span>` +
            (chips ? `<br><span style="color: var(--text-dim);">Starts with:</span> ${chips}` : '') +
            ((cbExclude() && cbExclude().checked && damaged)
              ? `<br>“Leave out damaged” is ON — ~${rows.length - damaged} will import.` : '');
        }
        if (bi) bi.disabled = false;
      } catch (e) {
        if (pv) pv.textContent = 'Could not read this file: ' + e.message;
        window.__miStagedText = '';
        if (bi) bi.disabled = true;
      }
    };

    const stageBackupFile = (f) => {
      window.__miStagedText = '';
      if (btnImport()) btnImport().disabled = true;
      const badge = document.getElementById('ig-backup-file-badge');
      if (!f) {
        if (preview()) preview().textContent = '';
        if (badge) { badge.style.display = 'none'; badge.innerHTML = ''; }
        return;
      }
      if (badge) {
        badge.style.display = 'inline-flex';
        badge.innerHTML = `<span><i class="fa-solid fa-file-${/\.xlsx$/i.test(f.name || '') ? 'excel' : 'csv'}"></i> ${escapeHtml(f.name)}</span>`;
      }
      if (/\.xlsx$/i.test(f.name || '')) {
        // Older builds exported the backup as .xlsx — convert it server-side to
        // the standard CSV text, then use the normal preview/import path.
        const xr = new FileReader();
        xr.onload = async (ev) => {
          try {
            const bytes = new Uint8Array(ev.target.result);
            let bin = '';
            for (let i = 0; i < bytes.length; i += 0x8000) {
              bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
            }
            const r = await (await fetch('/api/meta-insta/xlsx-to-csv', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ xlsx_base64: btoa(bin) }),
            })).json();
            if (r.status !== 'SUCCESS') throw new Error(r.error || 'could not read the .xlsx');
            window.__miStagedText = String(r.csv_text || '');
          } catch (e) {
            window.__miStagedText = '';
            if (preview()) preview().innerHTML = '<span style="color: #f87171;">' + escapeHtml(e.message) + '</span>';
            return;
          }
          refreshBackupPreview();
        };
        xr.readAsArrayBuffer(f);
        return;
      }
      const reader = new FileReader();
      reader.onload = (ev) => {
        window.__miStagedText = String(ev.target.result || '');
        refreshBackupPreview();
      };
      reader.readAsText(f);
    };

    if (fileInput()) {
      fileInput().addEventListener('change', () => {
        stageBackupFile(fileInput().files && fileInput().files[0]);
      });
    }

    const dz = document.getElementById('ig-backup-dropzone');
    if (dz) {
      dz.addEventListener('click', () => { if (fileInput()) fileInput().click(); });
      ['dragover', 'dragenter'].forEach((evName) => {
        dz.addEventListener(evName, (e) => { e.preventDefault(); dz.classList.add('dragover'); });
      });
      ['dragleave', 'drop'].forEach((evName) => {
        dz.addEventListener(evName, (e) => { e.preventDefault(); dz.classList.remove('dragover'); });
      });
      dz.addEventListener('drop', (e) => {
        const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
        if (f) stageBackupFile(f);
      });
    }

    const rePreview = () => refreshBackupPreview();
    if (cbExclude()) cbExclude().addEventListener('change', rePreview);

    if (btnImport()) {
      btnImport().addEventListener('click', async () => {
        if (!window.__miStagedText) return;
        const btn = btnImport();
        const idleHtml = '<i class="fa-solid fa-upload"></i> <span id="ig-backup-import-label">Import accounts</span>';
        btn.disabled = true;
        btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Importing…';
        try {
          const r = await (await fetch('/api/meta-insta/import-full', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              csv_text: window.__miStagedText,
              exclude_damaged: Boolean(cbExclude() && cbExclude().checked),
              skip_existing: Boolean(cbSkip() && cbSkip().checked),
            }),
          })).json();
          if (r.status === 'SUCCESS') {
            const parts = [];
            if (r.imported) parts.push(`${r.imported} imported`);
            if (r.updated) parts.push(`${r.updated} updated`);
            if (r.skipped_existing) parts.push(`${r.skipped_existing} already in list`);
            if (r.skipped_damaged) parts.push(`${r.skipped_damaged} damaged skipped`);
            showToast(`Import done — ${parts.join(' · ') || 'nothing to import'}.`, 'success');
            miBackupSay(`[import] ${miKindLabel()}: ${parts.join(', ') || 'no changes'}.`);
            closeModal(modal());
          } else {
            showToast(r.error || 'Import failed.', 'error');
          }
        } catch (e) {
          showToast('Import failed: ' + e.message, 'error');
        } finally {
          btn.innerHTML = idleHtml;
          btn.disabled = !window.__miStagedText;
        }
        await shared.refreshShared();
      });
    }
  }

  if (els.btnClear) {
    els.btnClear.addEventListener('click', async () => {
      const kindName = def.kind === 'meta' ? 'Meta' : 'Instagram';
      const count = myAccounts().length;
      const confirmed = await MiModals.confirmDelete({
        title: `Clear ${kindName} Accounts`,
        message: `Are you sure you want to clear ${count} ${kindName} account(s)?`,
        subtext: 'Only this workspace\u2019s list will be deleted. A snapshot is saved in backups/ first.',
        targetHtml: (count > 0
          ? `<div style="margin-bottom: 0.6rem;"><strong style="color: #f87171;">Warning:</strong> You are about to clear <strong style="color:#fff;">${count}</strong> ${kindName} account(s).</div>`
          : '') +
          `<label style="display: flex; gap: 0.5rem; align-items: center; font-size: 0.82rem; cursor: pointer; color: var(--text-main);">
            <input type="checkbox" id="mi-clear-also-all" style="accent-color: #dc2626;">
            Also wipe the other workspace (delete EVERYTHING)
          </label>`,
        confirmText: `Clear ${kindName} Accounts`,
      });
      if (!confirmed) return;
      const wipeAll = Boolean(document.getElementById('mi-clear-also-all') && document.getElementById('mi-clear-also-all').checked);
      if (wipeAll) {
        await fetch('/api/meta-insta/reset', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ confirm: 'CLEAR' }),
        });
        showToast('All accounts cleared', 'info');
        logger.append('[tracking] All accounts cleared (both workspaces).');
      } else {
        const r = await (await fetch('/api/meta-insta/clear-kind', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: def.kind, confirm: 'CLEAR' }),
        })).json();
        if (r.status === 'SUCCESS') {
          showToast(`Cleared ${r.deleted} ${kindName} account(s)`, 'info');
          logger.append(`[tracking] Cleared ${r.deleted} ${kindName} account(s).`);
        } else {
          showToast(r.error || 'Clear failed.', 'error');
          logger.append('[tracking] Clear failed: ' + (r.error || 'unknown error'));
        }
      }
      page = 1;
      await shared.refreshShared();
    });
  }

  if (els.btnCopyLines) {
    els.btnCopyLines.addEventListener('click', () => {
      const lines = myAccounts()
        .map((a) => ({ u: a.instagram_username || a.username || '', p: a.password || '', c: String(a.cookies || a.cookie || '').replace(/\s+/g, ' ').trim() }))
        .filter((r) => r.u && r.c)
        .map((r) => `${r.u}|${r.p}|${r.c}`);
      if (!lines.length) return showToast('No accounts with cookies to copy.', 'warning');
      navigator.clipboard.writeText(lines.join('\n')).then(() => showToast(`${lines.length} line(s) copied (username|password|cookies)`, 'success'));
    });
  }

  if (els.btnCheckHealth) {
    let checking = false;
    els.btnCheckHealth.addEventListener('click', async () => {
      if (checking) return;
      const rows = myAccounts().filter((a) => String(a.instagram_username || a.username || '').trim());
      if (!rows.length) {
        showToast('No Instagram accounts to check.', 'info');
        return;
      }
      const names = [...new Set(rows.map((a) => String(a.instagram_username || a.username).trim().replace(/^@+/, '').toLowerCase()))];
      const go = await MiModals.confirmDelete({
        title: 'Check Account Health',
        message: `Live-check ${names.length} Instagram account(s) now?`,
        subtext: 'Public profile lookup, no login — safe while the engine runs. Dead ones are flagged Damaged (pool skips them) after your OK. Roughly 1 min per 70 accounts; progress shows in the log.',
        confirmText: 'Check now',
      });
      if (!go) return;
      checking = true;
      els.btnCheckHealth.disabled = true;
      // Progress shown right under the toolbar (the log alone was easy to miss).
      let prog = document.getElementById('mi-health-progress');
      if (!prog) {
        prog = document.createElement('div');
        prog.id = 'mi-health-progress';
        prog.style.cssText = 'margin:.75rem 0;padding:.75rem 1rem;border:1px solid var(--border-color);border-radius:10px;background:var(--bg-card);';
        const grid = els.btnCheckHealth.closest('.page-title-box');
        (grid && grid.parentNode ? grid.parentNode : document.body).insertBefore(prog, grid ? grid.nextSibling : null);
      }
      const paint = (n, total, deadN, note) => {
        const pct = total ? Math.round((n / total) * 100) : 0;
        prog.style.display = 'block';
        prog.innerHTML = `<div style="display:flex;justify-content:space-between;font-size:.82rem;margin-bottom:.4rem;">
          <span><i class="fa-solid fa-heart-pulse" style="color:#f472b6;"></i> ${note || 'Checking accounts…'}</span>
          <span style="font-family:var(--font-mono);">${n}/${total} · ${deadN} dead · ${pct}%</span></div>
          <div style="height:6px;border-radius:99px;background:rgba(148,163,184,.18);overflow:hidden;">
          <div style="height:100%;width:${pct}%;background:linear-gradient(90deg,#f472b6,#a78bfa);transition:width .3s;"></div></div>`;
      };
      paint(0, names.length, 0, 'Starting the check…');
      showToast(`Checking ${names.length} account(s)…`, 'info');
      const dead = [];
      let blocked = 0, errors = 0, done = 0;
      try {
        // Live per-account stream (same feed the IG Checker page uses): the bar moves with every account
        // instead of waiting for a whole batch of 50 to come back.
        for (let i = 0; i < names.length; i += 100) {
          const batch = names.slice(i, i + 100);
          let got = 0;
          try {
            const resp = await fetch('/api/ig-check-stream', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ usernames: batch, delay_ms: 600, workers: 6 }),
            });
            if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
            const reader = resp.body.getReader();
            const decoder = new TextDecoder('utf-8');
            let buf = '';
            for (;;) {
              const { done: end, value } = await reader.read();
              if (end) break;
              buf += decoder.decode(value, { stream: true });
              const lines = buf.split('\n');
              buf = lines.pop();
              for (const line of lines) {
                if (!line.trim()) continue;
                let msg = null;
                try { msg = JSON.parse(line); } catch (e) { continue; }
                if (msg.type !== 'result' || !msg.result) continue;
                got++;
                done++;
                const res = msg.result;
                if (res.status === 'not_found') dead.push(res.username);
                else if (res.status === 'blocked') blocked++;
                else if (res.status !== 'active') errors++;
                paint(done, names.length, dead.length, `Checking @${res.username}`);
              }
            }
          } catch (e) { /* the rest of this chunk counts as errors below */ }
          if (got < batch.length) { errors += batch.length - got; done += batch.length - got; }
          paint(done, names.length, dead.length);
        }
      } finally {
        checking = false;
        els.btnCheckHealth.disabled = false;
      }
      logger.append(`[health] Done: ${done} checked, ${dead.length} dead, ${blocked} rate-limited, ${errors} errors.`);
      paint(done, names.length, dead.length, `Done — ${blocked} rate-limited, ${errors} errors`);
      if (blocked && !dead.length && !errors) {
        showToast('Instagram rate-limited the check — wait a few minutes and retry.', 'error');
        return;
      }
      if (!dead.length) {
        showToast(done ? `All ${done} checked accounts are alive${blocked || errors ? ` (${blocked} limited, ${errors} errors)` : ''}.` : 'Check finished with no results.', done ? 'success' : 'info');
        return;
      }
      const sample = dead.slice(0, 8).map((u) => `@${u}`).join(', ') + (dead.length > 8 ? `, +${dead.length - 8} more` : '');
      const flag = await MiModals.confirmDelete({
        title: 'Flag Dead Accounts',
        message: `Flag ${dead.length} dead account(s) as Damaged?`,
        subtext: 'Pool drains skip them and backups can exclude them. A snapshot is saved in backups/ first.',
        targetHtml: `<div style="font-size: 0.8rem; color: var(--text-dim); word-break: break-all;">${escapeHtml(sample)}</div>`,
        confirmText: 'Flag damaged',
      });
      if (!flag) return;
      const m = await (await fetch('/api/ig-mark-dead', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ usernames: dead }),
      })).json();
      if (m.status === 'SUCCESS') {
        showToast(`Flagged ${(m.marked || []).length} dead account(s)`, 'success');
        logger.append(`[health] Flagged ${(m.marked || []).length} dead account(s).`);
      } else {
        showToast(m.error || 'Flag failed.', 'error');
        logger.append('[health] Flag failed: ' + (m.error || 'unknown error'));
      }
      page = 1;
      await shared.refreshShared();
    });
  }

  if (els.btnPurge) {
    els.btnPurge.addEventListener('click', async () => {
      const bad = myAccounts().filter((a) => miIsDamaged(a));
      if (!bad.length) {
        showToast('No damaged accounts — this list is already clean.', 'success');
        return;
      }
      const names = bad.slice(0, 8).map((a) => `@${a.instagram_username || a.username || '?'}`).join(', ') +
        (bad.length > 8 ? `, +${bad.length - 8} more` : '');
      const confirmed = await MiModals.confirmDelete({
        title: 'Remove Damaged Accounts',
        message: `Delete ${bad.length} damaged Instagram account(s)?`,
        subtext: 'Only rows marked Damaged in the Health column (Failed / Banned / dead session / 3+ failed submits). Healthy accounts stay. A snapshot is saved in backups/ first.',
        targetHtml: `<div style="font-size: 0.8rem; color: var(--text-dim); word-break: break-all;">${escapeHtml(names)}</div>`,
        confirmText: 'Remove Damaged',
      });
      if (!confirmed) return;
      const r = await (await fetch('/api/meta-insta/purge-damaged', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: 'ig', confirm: 'CLEAR' }),
      })).json();
      if (r.status === 'SUCCESS') {
        showToast(r.removed ? `Removed ${r.removed} damaged account(s)` : 'Nothing to remove — list is clean', r.removed ? 'success' : 'info');
        logger.append(`[tracking] Removed ${r.removed || 0} damaged account(s).`);
      } else {
        showToast(r.error || 'Remove failed.', 'error');
        logger.append('[tracking] Remove damaged failed: ' + (r.error || 'unknown error'));
      }
      page = 1;
      await shared.refreshShared();
    });
  }

  if (els.btnPurgeNum) {
    els.btnPurgeNum.addEventListener('click', async () => {
      const withNum = myAccounts().filter((a) => a.phone_connected);
      if (!withNum.length) { showToast('No accounts with a number.', 'info'); return; }
      const names = withNum.slice(0, 8).map((a) => a.email || a.id).join(', ') + (withNum.length > 8 ? `, +${withNum.length - 8} more` : '');
      const confirmed = await MiModals.confirmDelete({
        title: 'Delete Accounts With Number',
        message: `Delete ${withNum.length} account(s) that have a number connected?`,
        subtext: 'Accounts without a number stay. A snapshot is saved in backups/ first.',
        targetHtml: `<div style="font-size: 0.8rem; color: var(--text-dim); word-break: break-all;">${escapeHtml(names)}</div>`,
        confirmText: 'Delete With Number',
      });
      if (!confirmed) return;
      const r = await (await fetch('/api/meta-insta/purge-numbered', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: 'CLEAR' }),
      })).json();
      if (r.status === 'SUCCESS') showToast(`Removed ${r.removed || 0} account(s) with a number`, 'success');
      else showToast(r.error || 'Delete failed.', 'error');
      page = 1;
      await shared.refreshShared();
    });
  }

  if (els.btnClearLog) els.btnClearLog.addEventListener('click', () => logger.clear());
  if (els.btnCopyLog && els.log) {
    els.btnCopyLog.addEventListener('click', () => {
      const text = Array.from(els.log.children).map((c) => c.textContent).join('\n');
      navigator.clipboard.writeText(text).then(() => showToast('Log copied!', 'success'));
    });
  }

  if (els.btnDeepClean) {
    els.btnDeepClean.addEventListener('click', async () => {
      if (state.meta_running || state.ig_running) {
        showToast('Stop the engine before deep cleaning.', 'warning');
        return;
      }
      const confirmed = await MiModals.confirmDelete({
        title: 'Clean files',
        message: 'Remove orphaned sessions, cookies and dead creator profiles from disk?',
        subtext: 'Your saved account list is NOT touched. Nova browser profiles are never touched.',
        targetHtml: '',
        confirmText: 'Clean files',
      });
      if (!confirmed) return;
      try {
        const r = await (await fetch('/api/meta-insta/cleanup', { method: 'POST' })).json();
        if (r.status === 'SUCCESS') {
          const rem = r.removed || {};
          const summary = `sessions=${rem.sessions || 0}, cookies=${rem.cookies || 0}, profiles=${rem.profiles || 0}`;
          showToast(`Deep clean done (${summary}).`, 'success');
          logger.append(`[cleanup] Removed: ${summary}.`);
        } else {
          showToast(r.error || 'Deep clean failed.', 'error');
        }
      } catch (e) {
        showToast(e.message, 'error');
      }
      await shared.refreshShared();
    });
  }

  if (els.search) els.search.addEventListener('input', debounce(() => { page = 1; renderResults(); }, 200));
  // Chrome autofill can drop a saved value (e.g. a number) into the filter and hide every row.
  if (els.search) { els.search.value = ''; setTimeout(() => { if (els.search.value && document.activeElement !== els.search) { els.search.value = ''; renderResults(); } }, 400); }
  if (els.perPage) els.perPage.addEventListener('change', () => { page = 1; renderResults(); });
  if (els.sort) els.sort.addEventListener('change', () => { currentSort = els.sort.value; page = 1; renderResults(); });

  root.querySelectorAll('[data-role="th"]').forEach((th) => {
    th.addEventListener('click', () => {
      const base = th.getAttribute('data-sort');
      if (base === 'newest') currentSort = currentSort === 'newest' ? 'oldest' : 'newest';
      else if (base === 'uname_asc') currentSort = currentSort === 'uname_asc' ? 'uname_desc' : 'uname_asc';
      else currentSort = currentSort === base ? 'newest' : base;
      if (els.sort) els.sort.value = currentSort;
      page = 1;
      renderResults();
    });
  });

  if (els.combo) {
    els.combo.addEventListener('click', () => {
      const link = document.createElement('a');
      link.href = `/api/meta-insta/export-combo?kind=${def.kind}`;
      link.download = `${def.kind}_combo.txt`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      showToast(`Exporting ${def.kind === 'ig' ? 'Instagram' : 'Meta'} combos…`, 'success');
    });
  }

  // Column visibility dropdown
  if (els.btnColToggle && els.colMenu) {
    els.btnColToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = els.colMenu.style.display === 'flex';
      els.colMenu.style.display = open ? 'none' : 'flex';
    });
    document.addEventListener('click', (e) => {
      if (els.colMenu && !els.colMenu.contains(e.target) && e.target !== els.btnColToggle && !els.btnColToggle.contains(e.target)) {
        els.colMenu.style.display = 'none';
      }
    });
    root.querySelectorAll('.metainsta-col-cb').forEach((cb) => {
      cb.addEventListener('change', () => {
        const checked = Array.from(root.querySelectorAll('.metainsta-col-cb:checked'));
        if (checked.length === 0) {
          cb.checked = true;
          showToast('At least one column must remain visible', 'warning');
          return;
        }
        localStorage.setItem(STORAGE_KEY_COLS, JSON.stringify(checked.map((c) => c.getAttribute('data-col'))));
        applyColumnVisibility();
        const emptyTd = els.resultsList.querySelector('.insta-empty-state')?.closest('td');
        if (emptyTd) emptyTd.setAttribute('colspan', String(getVisibleCols().length || 1));
      });
    });
    if (els.btnColsReset) {
      els.btnColsReset.addEventListener('click', (e) => {
        e.stopPropagation();
        localStorage.setItem(STORAGE_KEY_COLS, JSON.stringify(MI_ALL_COLS));
        applyColumnVisibility();
        const emptyTd = els.resultsList.querySelector('.insta-empty-state')?.closest('td');
        if (emptyTd) emptyTd.setAttribute('colspan', String(getVisibleCols().length || 1));
      });
    }
  }

  // Reactive updates
  let dirty = false;
  let paintRaf = null;
  function isVisible() {
    const panel = root.closest('.view-panel');
    return !panel || panel.classList.contains('active');
  }
  function schedulePaint() {
    if (paintRaf) return;
    paintRaf = requestAnimationFrame(() => {
      paintRaf = null;
      updateStats();
      if (isVisible()) { renderResults(); dirty = false; }
      else dirty = true;
    });
  }

  shared.subscribe(schedulePaint);

  // On activation: paint what we have, then fetch fresh data and paint again when it lands.
  // (Painting only before the fetch left the list showing the old snapshot until a reload.)
  function handleActivation() {
    if (!isVisible()) { dirty = true; return; }
    updateStats();
    renderResults();
    shared.refreshShared().then(() => {
      if (isVisible()) { updateStats(); renderResults(); dirty = false; }
    });
  }

  window.addEventListener('nova:view-changed', handleActivation);
  window.addEventListener('hashchange', () => requestAnimationFrame(handleActivation));

  const panelEl = root.closest('.view-panel');
  if (panelEl && typeof MutationObserver !== 'undefined') {
    const observer = new MutationObserver((mutations) => {
      for (const m of mutations) {
        if (m.attributeName === 'class' && panelEl.classList.contains('active')) handleActivation();
      }
    });
    observer.observe(panelEl, { attributes: true, attributeFilter: ['class'] });
  }

  document.querySelectorAll('.nav-item[data-view]').forEach((btn) => {
    btn.addEventListener('click', () => setTimeout(handleActivation, 30));
  });

  // Initial render
  updateStats();
  renderResults();

  return {
    def,
    root,
    appendLog: (line) => logger.append(line),
    setProgress: (d) => {
      if (els.progressLabel && d.detail) els.progressLabel.textContent = `Slot #${d.slot_id} — ${d.status}: ${d.detail}`;
    },
    logHasContent: () => logger.hasContent(),
  };
}

// =============================================================================
// 7. MAIN COORDINATOR & SSE (Entry: initMetaInsta)
// =============================================================================

function initMetaInsta() {
  const mounts = document.querySelectorAll('.creator-mount');
  if (!mounts.length) return;

  const state = {
    accounts: [],
    meta_running: false,
    ig_running: false,
    running: false,
    activeMode: null,
    engineOk: true,
    listeners: new Set(),
  };

  function isIgAccount(a) {
    if (!a || (a.target || '') === 'telegram') return false;
    const st = String(a.status || '');
    if (st === 'MetaCreated') return false;
    // v3 rows live on the IG Creator v3 page only — never the IG list.
    try {
      let ex = a.extra;
      if (typeof ex === 'string') ex = JSON.parse(ex);
      if (ex && (ex.igv3_banked || ex.igv3_direct)) return false;
    } catch (e) {}
    // parked by the IG v2 creator (hidden until IG finishes its review): not an IG-list account until it has cookies
    if (st === 'Needs_Rest' && !String(a.cookies || a.cookie || '').trim()) return false;
    return true;
  }

  function notify() {
    state.listeners.forEach((fn) => { try { fn(); } catch (e) {} });
  }

  let refreshInFlight = null;
  function refreshShared() {
    if (refreshInFlight) return refreshInFlight;
    refreshInFlight = (async () => {
      try {
        const [s, acc] = await Promise.all([
          fetch('/api/meta-insta/status').then((r) => r.json()),
          fetch('/api/meta-insta/accounts').then((r) => r.json()),
        ]);
        state.meta_running = Boolean(s.meta_running !== undefined ? s.meta_running : (s.running && s.mode === 'meta'));
        state.ig_running = Boolean(s.ig_running !== undefined ? s.ig_running : (s.running && s.mode === 'meta-ig'));
        state.running = state.meta_running || state.ig_running;
        state.engineOk = s.engineOk !== false;
        if (s.mode === 'meta' || s.mode === 'meta-ig') state.activeMode = s.mode;
        // Keep the last good list when a poll fails/returns junk (busy server
        // mid-run) — wiping it made the list vanish until a manual reload.
        if (acc && Array.isArray(acc.accounts) && !acc.error) {
          const next = acc.accounts
            .filter((a) => String((a && a.target) || '') !== 'telegram');
          // The account file is briefly empty while the store re-syncs: accept
          // an empty list only on the 2nd consecutive empty poll.
          if (next.length === 0 && state.accounts.length > 0 && !state._emptyOnce) {
            state._emptyOnce = true;
            setTimeout(refreshShared, 1500);
          } else {
            state._emptyOnce = false;
            state.accounts = next;
          }
        }
      } catch (e) {
        state.running = false;
        state.meta_running = false;
        state.ig_running = false;
      } finally {
        refreshInFlight = null;
      }
      notify();
    })();
    return refreshInFlight;
  }

  // Initialize shared modals
  MiModals.initDeleteConfirm();
  const editModal = MiModals.initEditAccount(refreshShared);
  MiModals.initGlobalPassword();

  // Mount workspaces
  const workspaces = [];
  mounts.forEach((mount) => {
    const kind = mount.getAttribute('data-kind') || 'meta';
    if (!MI_WORKSPACE_DEFS[kind]) return;
    mount.innerHTML = miCreatorPanelHtml(MI_WORKSPACE_DEFS[kind]);
    workspaces.push(createCreatorWorkspace(mount, MI_WORKSPACE_DEFS[kind], state, {
      isIgAccount,
      refreshShared,
      editModal,
      subscribe: (fn) => { state.listeners.add(fn); return () => state.listeners.delete(fn); },
    }));
  });

  if (window.NovaDiag) {
    NovaDiag.refreshReasons();
    NovaDiag.refreshLogs();
  }

  function activeWorkspace() {
    let ws = workspaces.find((w) => w.def.mode === state.activeMode);
    if (!ws) {
      const visible = workspaces.find((w) => w.root.closest('.view-panel')?.classList.contains('active'));
      ws = visible || workspaces[0];
    }
    return ws;
  }

  // SSE Event Stream
  let es = null;
  function handleSseEvent(d) {
    if (d && (d.pipeline === 'telegram' || d.engine === 'tg')) return;

    const targetWs = (d.engine === 'ig' || d.mode === 'meta-ig')
      ? workspaces.find((w) => w.def.kind === 'ig')
      : (d.engine === 'meta' || d.mode === 'meta' || d.mode === 'meta-only')
        ? workspaces.find((w) => w.def.kind === 'meta')
        : activeWorkspace();

    if (d.type === 'log') {
      if (targetWs) targetWs.appendLog(d.message || '');
    } else if (d.type === 'loop_started') {
      const mode = d.mode === 'meta-ig' ? 'meta-ig' : 'meta';
      if (mode === 'meta-ig') state.ig_running = true;
      else state.meta_running = true;
      state.running = state.meta_running || state.ig_running;
      if (targetWs) targetWs.appendLog(`[engine] Started ${d.concurrency || ''} session(s).`);
      notify();
    } else if (d.type === 'loop_stopped') {
      if (d.engine === 'ig' || d.mode === 'meta-ig') state.ig_running = false;
      else if (d.engine === 'meta' || d.mode === 'meta' || d.mode === 'meta-only') state.meta_running = false;
      else {
        state.meta_running = false;
        state.ig_running = false;
      }
      state.running = state.meta_running || state.ig_running;
      if (targetWs) targetWs.appendLog('[engine] Stopped.');
      refreshShared();
    } else if (d.type === 'status') {
      if (d.engine === 'ig' || d.mode === 'meta-ig') {
        state.ig_running = Boolean(d.running);
      } else if (d.engine === 'meta' || d.mode === 'meta' || d.mode === 'meta-only') {
        state.meta_running = Boolean(d.running);
      } else if (d.meta_running !== undefined || d.ig_running !== undefined) {
        if (d.meta_running !== undefined) state.meta_running = Boolean(d.meta_running);
        if (d.ig_running !== undefined) state.ig_running = Boolean(d.ig_running);
      } else {
        state.running = Boolean(d.running);
      }
      state.running = state.meta_running || state.ig_running;
      notify();
    } else if (d.type === 'slot_event') {
      if (targetWs) {
        targetWs.appendLog(`[Slot #${d.slot_id}] ${d.status}: ${d.detail || ''}`);
        targetWs.setProgress(d);
      }
      if (d.status === 'closed' || d.status === 'error') refreshShared();
    } else if (d.type === 'account_created') {
      if (targetWs) targetWs.appendLog(`[✔] Created: ${d.account?.username || d.account?.email || d.email || ''}`);
      refreshShared();
    } else if (d.type === 'license_invalid') {
      state.running = false;
      state.meta_running = false;
      state.ig_running = false;
      if (targetWs) targetWs.appendLog(`[License Error] ${d.message || 'Active license required.'}`);
      showToast(d.message || 'Active license required.', 'error');
      if (typeof requireLicense === 'function') requireLicense(d.message || 'Active license required to run the creator.');
      refreshShared();
    } else if (d.type === 'account_updated' || d.type === 'accounts_reset' || d.type === 'account_deleted') {
      refreshShared();
    }
  }

  function connectSse() {
    // Shared SSE hub (nova-core.js): one stream per page. Falls back to a
    // private stream only if the hub is unavailable (stale cached core).
    try {
      if (!window.__miEsShared && typeof window.__novaEsSubscribe === 'function') {
        window.__miEsShared = true;
        window.__novaEsSubscribe(handleSseEvent);
        return;
      }
      if (typeof window.__novaEsSubscribe !== 'function') {
        try { if (es) es.close(); } catch (e) {}
        es = new EventSource('/api/meta-insta/events');
        es.onmessage = (e) => {
          try {
            const d = JSON.parse(e.data);
            if (d && d.type === 'batch' && Array.isArray(d.items)) {
              for (const item of d.items) {
                try { handleSseEvent(item); } catch (err) {}
              }
              return;
            }
            handleSseEvent(d);
          } catch (err) {
            const ws = activeWorkspace();
            if (ws) ws.appendLog(e.data);
          }
        };
        es.onerror = () => {};
      }
    } catch (e) {}
  }

  refreshShared();
  connectSse();
  setInterval(() => { if (!document.hidden) refreshShared(); }, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshShared(); });

  if (workspaces[0] && !workspaces[0].logHasContent()) {
    workspaces[0].appendLog('[system] Creator engine ready. Pick a workspace, set Parallel + Target and click Start.');
  }
}
