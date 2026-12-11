/* Lead inbox widget.
 *
 * One file, no framework, no build step. It renders a single query and is
 * incapable of doing anything else: the key it carries is READ-scoped and
 * pasted into a page we do not control.
 *
 * Install is one tag, and the widget appears where that tag sits:
 *
 *   <script src="https://crm.example.ae/static/widget.js"
 *           data-key="..." data-api="https://crm.example.ae"
 *           data-limit="6"></script>
 */
(function () {
  'use strict';

  // Captured now, while the script is executing. Reading it later returns null.
  var SELF = document.currentScript;
  if (!SELF) { return; }

  var KEY = SELF.dataset.key || '';
  // The widget was loaded from the CRM, so the CRM's address is already known.
  // data-api overrides it for the case where the file is served from elsewhere.
  var API = (SELF.dataset.api || new URL(SELF.src, location.href).origin).replace(/\/+$/, '');
  var LIMIT = parseInt(SELF.dataset.limit, 10) || 6;
  var MOUNT = SELF.dataset.mount || '';

  var POLL_MS = 15000;

  // The host's stylesheet cannot reach into a shadow root, but it can still
  // style the container the root hangs off, and inheritance crosses the
  // boundary either way. So :host resets the container and .lw resets inside
  // it. The !important matters: between a page and a shadow root, the inner
  // important declaration is the one that wins.
  var CSS = `:host{all:initial!important;display:block!important;max-width:480px!important}
.lw{all:initial;display:block;font-family:"Instrument Sans",ui-sans-serif,system-ui,sans-serif;font-size:13px;line-height:1.45;color:#16191d;text-align:left;-webkit-font-smoothing:antialiased}
.lw *{box-sizing:border-box;margin:0;padding:0;font:inherit;color:inherit}
.lw-card{background:#fff;border:1px solid #dcdfe4;border-radius:6px;overflow:hidden}
.lw-head{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:9px 11px;border-bottom:1px solid #dcdfe4;background:#fafbfc}
.lw-title{font-weight:600;font-size:12px;letter-spacing:-.01em}
.lw-tick{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:10px;color:#656d78;font-variant-numeric:tabular-nums;display:flex;align-items:center;gap:5px}
.lw-dot{width:5px;height:5px;border-radius:50%;background:#0f6b5c;display:inline-block}
.lw-list{list-style:none}
.lw-row{display:grid;grid-template-columns:1fr auto;gap:2px 10px;padding:9px 11px;border-bottom:1px solid #eceef1}
.lw-row:last-child{border-bottom:0}
.lw-name{grid-column:1;font-weight:600;font-size:13px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lw-meta{grid-column:1;font-size:11px;color:#656d78;font-family:"IBM Plex Mono",ui-monospace,monospace;font-variant-numeric:tabular-nums;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lw-right{grid-row:1/3;grid-column:2;align-self:center;display:flex;flex-direction:column;align-items:flex-end;gap:4px}
.lw-badge{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:9px;letter-spacing:.09em;background:#fbead6;color:#9a5208;border:1px solid #efc89a;border-radius:3px;padding:1px 5px;white-space:nowrap}
.lw-age{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:10.5px;color:#656d78;font-variant-numeric:tabular-nums;white-space:nowrap}
.lw-src{display:inline-block;font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:9.5px;letter-spacing:.06em;color:#0f6b5c;background:#e3f1ee;border-radius:3px;padding:0 4px;margin-right:6px}
.lw-msg{padding:16px 11px;text-align:center;font-size:12px;color:#656d78}
.lw-msg b{display:block;color:#16191d;font-weight:600;font-size:12.5px;margin-bottom:3px}
.lw-skel{height:9px;border-radius:3px;background:#eceef1;animation:lwpulse 1.1s ease-in-out infinite}
.lw-skel.s2{width:55%}.lw-skel.s3{width:34%;margin-top:6px}
@keyframes lwpulse{0%,100%{opacity:1}50%{opacity:.45}}
@media(prefers-reduced-motion:reduce){.lw-skel{animation:none}}
.lw-foot{padding:6px 11px;border-top:1px solid #eceef1;font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:9.5px;color:#9aa3ae;background:#fafbfc;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}`;

  var state = 'loading';   // loading | live | empty | error | rejected
  var leads = [];
  var nextAt = Date.now() + POLL_MS;
  var busy = false;
  var root = null;

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function age(iso) {
    var then = Date.parse(iso);
    if (isNaN(then)) { return ''; }
    var mins = Math.max(0, Math.round((Date.now() - then) / 60000));
    if (mins < 1) { return 'just now'; }
    if (mins < 60) { return mins + 'm ago'; }
    return Math.floor(mins / 60) + 'h ' + (mins % 60) + 'm ago';
  }

  function rows() {
    return '<ul class="lw-list">' + leads.map(function (lead) {
      // A lead created directly rather than through an adapter has no source.
      // That is correct, not missing data, so it gets no chip at all.
      var chip = lead.source
        ? '<span class="lw-src">' + esc(lead.source) + '</span>'
        : '';
      return '<li class="lw-row">' +
        '<div class="lw-name">' + (esc(lead.name) || 'Unnamed lead') + '</div>' +
        '<div class="lw-meta">' + chip + esc(lead.phone) + '</div>' +
        '<div class="lw-right"><span class="lw-badge">UNCONTACTED</span>' +
        '<span class="lw-age">' + esc(age(lead.created_at)) + '</span></div></li>';
    }).join('') + '</ul>';
  }

  function body() {
    if (state === 'loading') {
      var skeleton = '<li class="lw-row"><div style="min-width:0">' +
        '<div class="lw-skel s2"></div><div class="lw-skel s3"></div></div></li>';
      return '<ul class="lw-list">' + skeleton + skeleton + skeleton + skeleton + '</ul>';
    }
    if (state === 'empty') {
      return '<div class="lw-msg"><b>Nothing waiting</b>Every lead has been contacted.</div>';
    }
    if (state === 'rejected') {
      return '<div class="lw-msg"><b>Key rejected</b>The CRM refused this widget&rsquo;s key. ' +
        'Check <code>data-key</code> on the script tag.</div>';
    }
    if (state === 'error') {
      return '<div class="lw-msg"><b>Can&rsquo;t reach the CRM</b>' +
        'Showing nothing rather than something stale. Retrying.</div>';
    }
    return rows();
  }

  function render() {
    if (!root) { return; }
    var left = Math.max(0, Math.ceil((nextAt - Date.now()) / 1000));
    // A rejected key never fixes itself, so no countdown is offered for it.
    var tick = state === 'rejected'
      ? 'stopped'
      : (state === 'error' ? 'retrying ' + left + 's' : 'next refresh ' + left + 's');
    var count = state === 'live' ? ' · ' + leads.length : '';
    root.innerHTML = '<div class="lw-card">' +
      '<div class="lw-head"><span class="lw-title">Uncontacted leads' + count + '</span>' +
      '<span class="lw-tick"><span class="lw-dot"></span>' + tick + '</span></div>' +
      body() +
      '<div class="lw-foot">GET /v1/clients?uncontacted=true · read-only key</div></div>';
  }

  function load() {
    if (busy || state === 'rejected') { return; }
    busy = true;
    fetch(API + '/v1/clients?uncontacted=true&limit=' + LIMIT, {
      headers: { Authorization: 'Bearer ' + KEY, Accept: 'application/json' }
    }).then(function (response) {
      // A refused key is a permanent condition: stop asking rather than
      // filling someone else's logs every fifteen seconds forever.
      if (response.status === 401 || response.status === 403) {
        state = 'rejected';
        return null;
      }
      if (!response.ok) { throw new Error('HTTP ' + response.status); }
      return response.json();
    }).then(function (data) {
      if (!data) { return; }
      // Cursor pagination wraps the rows; the widget only ever wants page one.
      leads = (data.results || []).slice(0, LIMIT);
      state = leads.length ? 'live' : 'empty';
    }).catch(function () {
      // Unreachable, or an answer we could not read. Keep the last good list
      // off the screen rather than presenting stale rows as current.
      leads = [];
      state = 'error';
    }).then(function () {
      busy = false;
      nextAt = Date.now() + POLL_MS;
      render();
    });
  }

  function mount() {
    var host = document.createElement('div');
    if (MOUNT) {
      var target = document.querySelector(MOUNT);
      if (!target) { return false; }
      target.appendChild(host);
    } else {
      // Where the tag sits is where the agency wanted the widget.
      SELF.parentNode.insertBefore(host, SELF.nextSibling);
    }
    var shadow = host.attachShadow({ mode: 'open' });
    var style = document.createElement('style');
    style.textContent = CSS;
    shadow.appendChild(style);
    root = document.createElement('div');
    root.className = 'lw';
    shadow.appendChild(root);
    return true;
  }

  try {
    if (!KEY) {
      console.warn('[crm-widget] no data-key on the script tag; not starting.');
      return;
    }
    if (!mount()) {
      console.warn('[crm-widget] data-mount "' + MOUNT + '" matched nothing; not starting.');
      return;
    }
    render();
    load();

    // One tick drives both the countdown and the ages, and starts the next
    // fetch only once the previous one has finished — a slow response delays
    // the next request rather than stacking another on top of it.
    setInterval(function () {
      try {
        if (!document.hidden && Date.now() >= nextAt) { load(); }
        render();
      } catch (err) { /* never throw into the host page */ }
    }, 1000);

    // A tab left open all day should not poll all day. Coming back to it
    // refreshes at once, so the list on screen is never knowingly stale.
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { nextAt = Date.now(); }
    });
  } catch (err) {
    // Breaking someone else's intranet is how you get removed from it.
    console.warn('[crm-widget] stopped:', err && err.message);
  }
})();
