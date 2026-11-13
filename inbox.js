/* Read-only private API mail viewer. Existing site header and app authentication retained.
 * Email HTML is shown the way Mailpit shows it: the original decoded HTML part, with its own
 * styles and layout, inside a sandboxed opaque-origin iframe (scripts and same-origin access are
 * never granted) plus a deny-by-default CSP. Message HTML is never inserted into this page. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); }, cfg = {};
  try { cfg = JSON.parse($('mc-config').textContent); } catch (_) {}

  var inboxKey = cfg.key || '', current = '', timer = 0, busy = false, failures = 0, generation = 0;
  var listed = new Map(), firstSignature = '', nextPage = null;
  var selectedId = '', shown = null, view = 'html', renderedKey = '';
  var remoteImages = true;
  try { remoteImages = localStorage.getItem('mc_images') !== 'off'; } catch (_) {}

  function resetList() { listed.clear(); firstSignature = ''; nextPage = null; $('message-list').textContent = ''; $('message-count').textContent = ''; $('btn-load-more').hidden = true; }
  function el(tag, cls, text) { var n = document.createElement(tag); n.className = cls || ''; if(text!==undefined)n.textContent=text; return n; }
  function validCode(code) { return typeof code === 'string' && /^[A-Za-z0-9]{1,32}$/.test(code) ? code : ''; }
  function digits(node, code) {
    node.textContent = ''; Array.from(validCode(code)).forEach(function(char) { node.appendChild(el('span','code-tile',char)); });
  }
  function latestCode(code) {
    code = validCode(code); $('latest-code-value').textContent = code; digits($('latest-code-tiles'), code);
    $('latest-code-display').hidden = !code; $('latest-code-copy').disabled = !code; $('no-code-label').hidden = !!code;
  }
  // Latest Code = the most recently received message that has a detected code (not just the newest email).
  function lastDetected(r) {
    if (validCode(r.code)) return r.code;
    var best = null;
    listed.forEach(function (m) {
      if (validCode(m.code) && (!best || Date.parse(m.received_at) > Date.parse(best.received_at))) best = m;
    });
    return best ? best.code : '';
  }
  function dateLabel(raw) {
    var date = new Date(raw); if(isNaN(date.getTime()))return 'Time unavailable · Dhaka';
    return new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Dhaka',month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'}).format(date) + ' · Dhaka';
  }
  function live(ok, text) { $('live-pill').className = ok ? 'pill pill-live' : 'pill pill-live down'; $('live-text').textContent = text; }
  function selectMessage(m) {
    selectedId = m.id; view = 'html'; showMessage(m); lockScroll(true);
    $('message-preview').focus();
  }
  function renderList(r, append) {
    var rows = Array.isArray(r.messages) ? r.messages : [];
    var signature = rows.map(function(m) { return m.id; }).join('|');
    if (!append && signature !== firstSignature) { listed.clear(); nextPage = r.next_page; }
    if (!append) firstSignature = signature;
    if (append || listed.size <= rows.length) nextPage = r.next_page;
    rows.forEach(function(m) { listed.set(m.id, m); });
    var list = $('message-list'); list.textContent = '';
    var sorted=Array.from(listed.values()).sort(function(a,b) { return Date.parse(b.received_at)-Date.parse(a.received_at); });
    sorted.forEach(function(m,index) {
      var code=validCode(m.code);
      var item = el('article','mail-card' + (code ? ' has-code' : '') + (m.id === selectedId ? ' is-open' : ''));
      if(code)item.appendChild(el('span','code-badge','OTP'));
      var top = el('div','mail-index'); top.appendChild(el('i','fa-regular fa-envelope')); top.appendChild(el('span','','Message #' + (index+1))); item.appendChild(top);
      var sender=String(m.from||'Unknown sender'), match=sender.match(/([^\s<>]+@[^\s<>]+)>?$/), address=match?match[1]:'', name=address?sender.slice(0,sender.lastIndexOf(address)).replace(/[<>"]/g,'').trim():sender;
      if(m.from_name)name=String(m.from_name); if(m.from_address)address=String(m.from_address);
      if(!name)name=address;
      var who=el('div','mail-header'), avatar=el('span','mail-avatar',name.charAt(0).toUpperCase()||'?'); avatar.setAttribute('aria-hidden','true');who.appendChild(avatar);
      var identity=el('div','mail-sender-info');identity.appendChild(el('div','mail-sender',name));identity.appendChild(el('div','mail-sender-sub',address));who.appendChild(identity);item.appendChild(who);
      if(code) {
        var strip=el('div','mail-code-box'), tiles=el('div','code-tiles');tiles.setAttribute('aria-label','Code '+code);digits(tiles,code);strip.appendChild(tiles);
        var cp=el('button','mail-copy');cp.appendChild(el('i','fa-solid fa-copy'));cp.type='button';cp.setAttribute('aria-label','Copy code for message '+(index+1));cp.title='Copy this code';cp.addEventListener('click',function(){copy(code);});strip.appendChild(cp);item.appendChild(strip);
      } else item.appendChild(el('p','mail-no-code','No code detected'));
      var content=el('div','mail-content');content.appendChild(el('h3','mail-subject',m.subject||'(No subject)'));
      content.appendChild(el('p','mail-snippet',m.text||'No plain-text preview. Open the full email to read it.'));item.appendChild(content);
      var foot=el('div','mail-footer');foot.appendChild(el('span','mail-time',dateLabel(m.received_at)));
      var open=el('button','mail-view');open.appendChild(el('i','fa-solid fa-expand'));open.appendChild(el('span','','View Full'));open.type='button';open.setAttribute('aria-label','View full message '+(index+1));open.addEventListener('click',function(e){if(e&&e.stopPropagation)e.stopPropagation();selectMessage(m);});foot.appendChild(open);item.appendChild(foot);
      item.addEventListener('click',function(){selectMessage(m);});list.appendChild(item);
    });
    if(!sorted.length){var empty=el('div','mail-card empty-inbox');empty.appendChild(el('i','fa-solid fa-inbox empty-inbox-icon'));empty.appendChild(el('p','','No messages yet. New mail appears here automatically.'));list.appendChild(empty);}
    $('message-count').textContent = 'Showing ' + listed.size + (r.total === null || r.total === undefined ? ' messages' : ' of ' + r.total + ' messages');
    $('btn-load-more').hidden = nextPage === null || nextPage === undefined;
  }

  /* ---- Full message preview (Mailpit-style HTML / Text / Source) ---- */
  function htmlSource(m) {
    // Prefer the original Mailpit HTML part; when it was cut at the 200,000-character bound,
    // fall back to the sanitized, complete-but-unstyled html preview.
    var exact = m.html_raw || m.html || '';
    if (exact && !m.truncated) return exact;
    return m.html_safe || exact;
  }
  function frameCsp(remote) {
    return "default-src 'none'; script-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; connect-src 'none'; media-src 'none'; form-action 'none'; base-uri 'none'; " +
      (remote ? "img-src data: https: http:; style-src 'unsafe-inline' https:; font-src data: https:" : "img-src data:; style-src 'unsafe-inline'; font-src data:");
  }
  var URL_ATTRS = { href: 1, src: 1, action: 1, formaction: 1, background: 1, poster: 1, data: 1, 'xlink:href': 1, srcset: 1, lowsrc: 1, dynsrc: 1, ping: 1 };
  function cleanDocument(source, remote) {
    var doc = new DOMParser().parseFromString(source, 'text/html');
    // Defence in depth: the sandbox already blocks scripts, forms and top navigation.
    Array.prototype.forEach.call(doc.querySelectorAll('script,noscript,iframe,frame,frameset,object,embed,applet,portal,base,meta'), function (n) { n.parentNode.removeChild(n); });
    Array.prototype.forEach.call(doc.querySelectorAll('link'), function (n) {
      var rel = String(n.getAttribute('rel') || '').toLowerCase(), href = String(n.getAttribute('href') || '').trim();
      if (rel.split(/\s+/).indexOf('stylesheet') < 0 || !/^https:\/\//i.test(href)) n.parentNode.removeChild(n);
    });
    Array.prototype.forEach.call(doc.querySelectorAll('*'), function (n) {
      Array.prototype.slice.call(n.attributes).forEach(function (a) {
        var name = a.name.toLowerCase(), v = a.value.replace(/[\u0000- ]+/g, '').toLowerCase();
        if (name.indexOf('on') === 0 || name === 'srcdoc' || name === 'formaction' || name === 'ping' ||
            (URL_ATTRS[name] && /^(javascript|vbscript|livescript|data:(?!image\/(png|gif|jpe?g|webp|bmp|avif);))/.test(v))) n.removeAttribute(a.name);
      });
    });
    Array.prototype.forEach.call(doc.querySelectorAll('a[href],area[href]'), function (a) { a.setAttribute('target', '_blank'); a.setAttribute('rel', 'noopener noreferrer'); });
    var head = doc.head || doc.documentElement.insertBefore(doc.createElement('head'), doc.body);
    var metas = [['charset', 'utf-8'], ['http-equiv', 'Content-Security-Policy', frameCsp(remote)], ['name', 'referrer', 'no-referrer'], ['name', 'viewport', 'width=device-width, initial-scale=1']];
    for (var i = metas.length - 1; i >= 0; i--) {
      var meta = doc.createElement('meta'); meta.setAttribute(metas[i][0], metas[i][1]);
      if (metas[i][2]) meta.setAttribute('content', metas[i][2]);
      head.insertBefore(meta, head.firstChild);
    }
    // Keep the email's own doctype (or its absence) so standards/quirks layout matches Mailpit.
    var doctype = doc.doctype ? new XMLSerializer().serializeToString(doc.doctype) : '';
    return doctype + doc.documentElement.outerHTML;
  }
  function setTab(name) {
    ['html', 'text', 'source'].forEach(function (t) {
      var tab = $('tab-' + t); tab.setAttribute('aria-selected', t === name ? 'true' : 'false'); tab.className = 'preview-tab' + (t === name ? ' is-active' : '');
    });
  }
  function clearMessage() {
    shown = null; renderedKey = '';
    $('message-preview').hidden = true; $('message-html').removeAttribute('srcdoc'); $('message-html').hidden = true;
    $('message-text').textContent = ''; $('message-source').textContent = ''; $('message-subject').textContent = ''; $('message-from').textContent = ''; $('message-note').textContent = '';
  }
  function showMessage(m) {
    if (!m) { clearMessage(); return; }
    var sameMessage = shown && shown.id === m.id;
    shown = m;
    $('message-preview').hidden = false;
    $('message-subject').textContent = m.subject || '(No subject)';
    $('message-from').textContent = (m.from || 'Unknown sender') + (m.received_at ? ' · ' + dateLabel(m.received_at) : '');
    var html = htmlSource(m), canHtml = !!html && typeof DOMParser === 'function';
    if (view === 'html' && !canHtml) view = 'text';
    if (view === 'source' && !(m.html_raw || m.html)) view = 'text';
    $('tab-html').disabled = !canHtml; $('tab-source').disabled = !(m.html_raw || m.html);
    setTab(view);
    $('btn-images').hidden = view !== 'html';
    $('btn-images').setAttribute('aria-pressed', remoteImages ? 'true' : 'false');
    $('btn-images-text').textContent = remoteImages ? 'Images on' : 'Images off';
    $('message-note').textContent = m.truncated ? 'This email is larger than 200,000 characters, so a simplified preview is shown.' : '';
    var frame = $('message-html'), plain = $('message-text'), source = $('message-source');
    frame.hidden = view !== 'html'; plain.hidden = view !== 'text'; source.hidden = view !== 'source';
    if (view === 'html') {
      // Re-render only when something changed, so a 15-second sync does not reset the scroll.
      var key = m.id + '|' + remoteImages + '|' + html.length;
      if (!sameMessage || renderedKey !== key) {
        renderedKey = key;
        try { frame.srcdoc = cleanDocument(html, remoteImages); }
        catch (_) { renderedKey = ''; view = 'text'; frame.hidden = true; plain.hidden = false; setTab('text'); }
      }
    } else { renderedKey = ''; frame.removeAttribute('srcdoc'); }
    if (!plain.hidden) plain.textContent = m.text_raw || m.text || '(This email has no readable body.)';
    if (!source.hidden) source.textContent = m.html_raw || m.html || '';
  }
  function lockScroll(on) { try { document.documentElement.style.overflow = on ? 'hidden' : ''; } catch (_) {} }
  function closePreview() { selectedId = ''; lockScroll(false); clearMessage(); }

  function status(t) { $('refresh-status').textContent = t; }
  function toast(t) {
    var n = $('toast'); if (!n) return; $('toast-text').textContent = t; n.className = 'toast-msg show';
    clearTimeout(toast.t); toast.t = setTimeout(function () { n.className = 'toast-msg'; }, 1800);
  }
  function copyText(v, done) {
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(v).then(function () { toast(done); }, function () { status('Copy unavailable; select the text and copy it.'); });
    else status('Select the text and copy it.');
  }
  function copy(v) {
    if (!v) return;
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(v).then(function () { toast('Copied ' + v); }, function () { status('Copy unavailable; select and copy the field.'); });
    else status('Select and copy the field.');
  }
  function request(url, opts) {
    var ctl = new AbortController(), timeout = setTimeout(function () { ctl.abort(); }, 10000);
    return fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'no-referrer', signal: ctl.signal }, opts || {})).then(function (r) {
      var next = r.headers.get('X-Inbox-Next'); if (next) inboxKey = next;
      return r.json().then(function (data) { if (!r.ok) { var e = new Error(data.message || ('HTTP ' + r.status)); e.status = r.status; throw e; } return data; });
    }).finally(function () { clearTimeout(timeout); });
  }
  function normalize(raw) {
    var url = new URL(String(raw).trim(), location.origin);
    // A copied ?page=N or #fragment is harmless; anything else is not a private API URL.
    if (url.origin !== location.origin || !/^\/getcode\/[a-f0-9]{64}$/.test(url.pathname) || (url.search && !/^\?page=\d{1,6}$/.test(url.search)) || url.username || url.password) throw new Error('Paste a valid private API URL from this site.');
    return url.origin + url.pathname;
  }
  function controls(on) { $('btn-open-link').disabled = on; }
  function schedule() {
    clearTimeout(timer);
    if (current && !document.hidden) timer = setTimeout(poll, failures ? Math.min(120000, 15000 * Math.pow(2, failures)) : 15000);
  }
  function poll() {
    if (!current || busy || document.hidden) return;
    busy = true; var url = current, seq = generation;
    request(url).then(function (r) {
      if (seq !== generation) return;
      renderList(r, false);
      if(selectedId && listed.has(selectedId))showMessage(listed.get(selectedId)); else clearMessage();
      failures = 0; live(true, 'Live'); $('api-email').value = r.email; $('api-account').textContent = r.email; var last = lastDetected(r); latestCode(last);
      $('reader-guide').hidden = true; $('results-section').hidden = false;
      status(validCode(r.code) ? 'Latest code received. Refreshes every 15 seconds.' : (last ? 'Showing the last detected code. The newest email has no code.' : (r.message ? 'Email received. No code detected.' : 'Waiting for mail.')));
    }).catch(function (e) {
      if (seq !== generation) return;
      resetList(); clearMessage(); failures++; latestCode(null);
      live(false, e.status === 404 ? 'Expired' : 'Offline');
      status(e.status === 404 ? 'Link revoked, expired or not found.' : (e.status === 429 ? 'Too many requests. Retrying shortly.' : 'Code server unavailable. Retrying with backoff.'));
      if (e.status === 404) { current = '';  }
    }).finally(function () { busy = false; schedule(); });
  }
  function open(url, email) {
    resetList(); clearMessage(); selectedId = ''; current = normalize(url); generation++; failures = 0;
    $('api-url').value = current; $('api-link-input').value = ''; $('api-email').value = email || '';
    latestCode(null); controls(false); clearTimeout(timer); status('Checking code…'); poll();
  }
  $('btn-load-more').addEventListener('click', function() {
    if (busy || !current || nextPage === null) return;
    busy = true; clearTimeout(timer); var seq = generation;
    request(current + '?page=' + nextPage).then(function(r) { if(seq===generation) renderList(r, true); })
      .catch(function(e) { status(e.message); }).finally(function() { busy = false; schedule(); });
  });
  $('btn-open-link').addEventListener('click', function () { if (busy) return; try { open($('api-link-input').value); } catch(e) { status(e.message); } });
  $('btn-refresh').addEventListener('click', function () { clearTimeout(timer); poll(); });
  $('btn-clear').addEventListener('click', function () {
    generation++; current = ''; clearTimeout(timer); selectedId = ''; failures=0;
    resetList(); closePreview(); latestCode(null); live(true, 'Live'); $('results-section').hidden = true;
    $('api-link-input').value=''; $('api-email').value=''; $('api-url').value=''; $('api-account').textContent='No mailbox loaded';
    $('reader-guide').hidden = false;
    status('Cleared locally. No mail or API link was deleted.'); $('api-link-input').focus();
  });
  $('api-open-form').addEventListener('submit', function(e) { e.preventDefault(); $('btn-open-link').click(); });
  $('latest-code-copy').addEventListener('click', function () { copy($('latest-code-value').textContent); });
  ['html', 'text', 'source'].forEach(function (t) {
    $('tab-' + t).addEventListener('click', function () { if (!shown) return; view = t; showMessage(shown); });
  });
  $('btn-images').addEventListener('click', function () {
    remoteImages = !remoteImages; try { localStorage.setItem('mc_images', remoteImages ? 'on' : 'off'); } catch (_) {}
    if (shown) showMessage(shown);
  });
  $('btn-close-preview').addEventListener('click', closePreview);
  $('message-preview').addEventListener('click', function (e) { if (e && e.target === $('message-preview')) closePreview(); });
  $('btn-theme').addEventListener('click', function () {
    var t = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark'; document.documentElement.setAttribute('data-theme', t); themeIcon();
    try { localStorage.setItem('yamin_theme', t); } catch (_) {}
  });
  // Header retained; no old mailbox-history storage or full inbox UI is used.
  $('btn-history').addEventListener('click', function () { $('api-link-input').focus(); status('Paste a previously saved API link to reopen it.'); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !$('message-preview').hidden) closePreview(); });
  function themeIcon() { $('theme-icon').className = document.documentElement.getAttribute('data-theme') === 'dark' ? 'fa-solid fa-sun' : 'fa-solid fa-moon'; }
  themeIcon();
  document.addEventListener('visibilitychange', function () { clearTimeout(timer); if (!document.hidden) poll(); });
})();
