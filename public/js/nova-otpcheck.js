/* nova-otpcheck.js — "Mail OTP" panel (sidebar → TOOLS).
 *
 * Paste anything that contains email addresses (email, user|pass|email, whole
 * lines from a list…). Emails are pulled out with a regex, checked in parallel
 * (/api/otpcheck: mailcf → priyo → grabmail) and re-polled until a code lands.
 */
(function () {
  'use strict';

  var root = null, pollTimer = null, debounce = null;
  var esc = NovaPoolPanel.esc, toast = NovaPoolPanel.toast;
  var EMAIL_RE = /[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}/g;
  var MAX_POLLS = 20, POLL_MS = 6000;
  var S = { emails: [], rows: {}, polls: 0, busy: false };

  function $(id) { return document.getElementById(id); }

  function parse(text) {
    var seen = {}, out = [];
    (String(text || '').match(EMAIL_RE) || []).forEach(function (e) {
      e = e.toLowerCase();
      if (!seen[e]) { seen[e] = 1; out.push(e); }
    });
    return out.slice(0, 30);
  }

  function shell() {
    root.innerHTML =
      '<div class="page-title-box" style="margin-bottom:1rem;">' +
        '<h2 style="margin:0;display:flex;align-items:center;gap:.5rem;"><i class="fa-solid fa-envelope-circle-check" style="color:#34d399;"></i> Mail OTP</h2>' +
        '<p style="margin:.35rem 0 0;">Paste emails in <strong>any format</strong> (<span class="mono">email</span>, <span class="mono">user|pass|email</span>, whole lines) — ' +
        'the latest Instagram / Meta code is fetched and re-checked until it arrives.</p>' +
      '</div>' +
      '<div class="card-panel">' +
        '<textarea id="otpc-input" class="form-control" rows="5" spellcheck="false" autocomplete="off" ' +
          'placeholder="paste here — e.g.&#10;hx5fg519np@dpl.ovh&#10;layla8861boa|Pass123|hx5fg519np@dpl.ovh" style="font-family:var(--font-mono);font-size:.82rem;"></textarea>' +
        '<div style="display:flex;gap:.6rem;align-items:center;margin-top:.7rem;flex-wrap:wrap;">' +
          '<button id="otpc-go" type="button" class="btn btn-primary"><i class="fa-solid fa-magnifying-glass"></i> Check</button>' +
          '<label style="display:flex;align-items:center;gap:.4rem;font-size:.8rem;color:var(--text-dim);"><input type="checkbox" id="otpc-auto" checked> auto-check on paste &amp; keep polling</label>' +
          '<span class="muted" id="otpc-found" style="margin-left:auto;"></span>' +
          '<button id="otpc-copy" type="button" class="btn btn-secondary btn-sm" title="Copy email|code for every found code"><i class="fa-solid fa-copy"></i> Copy codes</button>' +
          '<button id="otpc-clear" type="button" class="btn btn-secondary btn-sm">Clear</button>' +
        '</div>' +
      '</div>' +
      '<div class="card-panel" style="margin-top:1rem;">' +
        '<div class="table-wrap"><table class="metainsta-table"><thead><tr>' +
          '<th>#</th><th>Email</th><th>Code</th><th>Provider</th><th>Subject</th><th>Status</th>' +
        '</tr></thead><tbody id="otpc-rows"></tbody></table></div>' +
      '</div>';
    wire();
    draw();
  }

  function draw() {
    var body = $('otpc-rows'); if (!body) return;
    if (!S.emails.length) {
      body.innerHTML = '<tr><td colspan="6"><div class="insta-empty-state"><i class="fa-solid fa-envelope-open-text" style="font-size:2rem;color:var(--text-muted);opacity:.5;margin-bottom:.5rem;"></i>' +
        '<p>Paste one or more emails above.</p></div></td></tr>';
      $('otpc-found').textContent = '';
      return;
    }
    var found = 0;
    body.innerHTML = S.emails.map(function (e, i) {
      var r = S.rows[e] || {};
      if (r.code) found++;
      var status = r.code ? '<span class="badge-pill bg-emerald">Found</span>'
        : r.pending ? '<span class="badge-pill bg-muted">Checking…</span>'
        : r.error ? '<span class="badge-pill bg-rose" title="' + esc(r.error) + '">Error</span>'
        : r.messages ? '<span class="badge-pill" style="background:rgba(245,158,11,.15);color:#fbbf24;" title="Mail exists but no Instagram/Meta code yet">No code (' + r.messages + ')</span>'
        : r.checked ? '<span class="badge-pill bg-muted">Empty inbox</span>' : '';
      var code = r.code
        ? '<span class="mono" data-copy="' + esc(r.code) + '" title="click to copy" style="cursor:pointer;font-size:1.05rem;font-weight:700;letter-spacing:.12em;color:#34d399;">' + esc(r.code) + '</span>'
        : '<span class="muted">—</span>';
      return '<tr><td style="color:var(--text-muted);">' + (i + 1) + '</td>' +
        '<td class="mono"><span>' + esc(e) + '</span> <button type="button" class="btn btn-secondary btn-sm" data-copy="' + esc(e) + '" title="Copy email" style="padding:.15rem .45rem;"><i class="fa-solid fa-copy"></i></button></td>' +
        '<td>' + code + '</td>' +
        '<td class="muted">' + esc(r.provider || '—') + '</td>' +
        '<td class="muted" style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + esc(r.subject || '') + '">' + esc(r.subject || '—') + '</td>' +
        '<td>' + status + '</td></tr>';
    }).join('');
    $('otpc-found').textContent = found + ' / ' + S.emails.length + ' codes';
  }

  function stopPoll() { if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; } }

  function run(auto) {
    stopPoll();
    // Only emails still without a code are (re)checked.
    var todo = S.emails.filter(function (e) { return !(S.rows[e] && S.rows[e].code); });
    if (!todo.length) { S.busy = false; draw(); return; }
    S.busy = true;
    todo.forEach(function (e) { S.rows[e] = Object.assign(S.rows[e] || {}, { pending: true }); });
    draw();
    fetch('/api/otpcheck', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ emails: todo }) })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j.ok) throw new Error(j.error || 'check failed');
        (j.results || []).forEach(function (r) { S.rows[r.email] = Object.assign(r, { checked: true }); });
        var fresh = (j.results || []).filter(function (r) { return r.code; }).length;
        if (fresh) toast(fresh + ' code' + (fresh > 1 ? 's' : '') + ' found', 'success', 2500);
      })
      .catch(function (e) {
        todo.forEach(function (x) { S.rows[x] = { error: String(e.message || e), checked: true }; });
      })
      .then(function () {
        S.busy = false;
        draw();
        var left = S.emails.some(function (e) { return !(S.rows[e] && S.rows[e].code); });
        if ($('otpc-auto') && $('otpc-auto').checked && left && S.polls < MAX_POLLS) {
          S.polls++;
          pollTimer = setTimeout(function () { run(true); }, POLL_MS);
        }
      });
  }

  function onInput(force) {
    var emails = parse($('otpc-input').value);
    var same = emails.length === S.emails.length && emails.every(function (e, i) { return e === S.emails[i]; });
    S.emails = emails;
    if (!same) { S.polls = 0; draw(); }
    if (!emails.length) { stopPoll(); return; }
    if (force || (!same && $('otpc-auto').checked)) { S.polls = 0; run(); }
  }

  function wire() {
    $('otpc-input').addEventListener('input', function () {
      clearTimeout(debounce);
      debounce = setTimeout(function () { onInput(false); }, 450);
    });
    $('otpc-go').addEventListener('click', function () {
      // Manual check re-queries everything, even rows that already have a code.
      S.emails = parse($('otpc-input').value);
      S.emails.forEach(function (e) { delete S.rows[e]; });
      S.polls = 0; run();
    });
    $('otpc-clear').addEventListener('click', function () {
      stopPoll(); $('otpc-input').value = ''; S.emails = []; S.rows = {}; draw();
    });
    $('otpc-copy').addEventListener('click', function () {
      var lines = S.emails.filter(function (e) { return S.rows[e] && S.rows[e].code; })
        .map(function (e) { return e + '|' + S.rows[e].code; });
      if (!lines.length) { toast('No codes yet', 'warn', 2000); return; }
      try { navigator.clipboard.writeText(lines.join('\n')); toast('Copied ' + lines.length, 'success', 1500); } catch (e) {}
    });
    root.addEventListener('click', function (ev) {
      var c = ev.target.closest ? ev.target.closest('[data-copy]') : null;
      if (!c) return;
      try { navigator.clipboard.writeText(c.getAttribute('data-copy')); toast('Copied', 'success', 1200); } catch (e) {}
    });
  }

  function boot() {
    root = $('otpcheck-root');
    if (root) shell();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
