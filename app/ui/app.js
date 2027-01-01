/* Mod Manager Remastered - the window. Talks to the manager over http://127.0.0.1 only. */
(function () {
  'use strict';

  var TOKEN = document.body.getAttribute('data-token');
  var S = {
    data: null, tab: 'mods', filter: 'all', query: '', sel: null, extra: {}, orderDraft: null,
    scanning: false, showHidden: false, progress: '', lastToastIds: {}
  };

  // ------------------------------------------------------------------ small tools
  function $(sel, root) { return (root || document).querySelector(sel); }
  function h(tag, attrs) {
    var el = document.createElement(tag), i, key, child;
    if (attrs) {
      for (key in attrs) {
        if (!Object.prototype.hasOwnProperty.call(attrs, key) || attrs[key] == null || attrs[key] === false) continue;
        if (key === 'class') el.className = attrs[key];
        else if (key === 'text') el.textContent = attrs[key];
        else if (key.slice(0, 2) === 'on') el.addEventListener(key.slice(2), attrs[key]);
        else if (key === 'dataset') { for (var d in attrs.dataset) el.dataset[d] = attrs.dataset[d]; }
        else el.setAttribute(key, attrs[key] === true ? '' : attrs[key]);
      }
    }
    for (i = 2; i < arguments.length; i++) {
      child = arguments[i];
      if (child == null || child === false) continue;
      if (Array.isArray(child)) child.forEach(function (c) { if (c != null && c !== false) el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
      else el.appendChild(typeof child === 'string' || typeof child === 'number' ? document.createTextNode(String(child)) : child);
    }
    return el;
  }
  function icon(name, cls) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#' + name);
    svg.appendChild(use);
    if (cls) svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    return svg;
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
  function fmtSize(n) {
    if (!n) return '0 KB';
    if (n < 1048576) return Math.max(1, Math.round(n / 1024)) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
    return (n / 1073741824).toFixed(2) + ' GB';
  }
  function when(sec) {            // a date inside a sentence: 'today', 'yesterday', '3 days ago', 'Nov 10, 2026'
    var text = fmtDate(sec);
    return /^\d|ago$|day$/.test(text) && !/,/.test(text) ? text.charAt(0).toLowerCase() + text.slice(1) : text;
  }
  function fmtDate(sec) {
    if (!sec) return '';
    var d = new Date(sec * 1000), now = new Date();
    var days = Math.floor((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
    if (days === 0) return 'Today';
    if (days === 1) return 'Yesterday';
    if (days > 1 && days < 7) return days + ' days ago';
    return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }
  function ordinal(n) {
    var s = ['th', 'st', 'nd', 'rd'], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : (many || one + 's')); }
  function plainText(html) {
    return String(html || '').replace(/<br\s*\/?>/gi, '\n').replace(/<[^>]+>/g, '')
      .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#0?39;/g, "'").replace(/&nbsp;/g, ' ').trim();
  }
  function itemById(id) {
    var items = (S.data && S.data.items) || [];
    for (var i = 0; i < items.length; i++) if (items[i].id === id) return items[i];
    return null;
  }

  // -------------------------------------------------------------------- talking
  function api(path, body, raw) {
    var opts = { method: 'POST', headers: { 'X-MMR-Token': TOKEN } };
    if (raw) opts.body = raw;
    else { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body || {}); }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) throw new Error(data.error || 'The manager did not answer (' + r.status + ').');
        return data;
      });
    }, function () { throw new Error('The manager is not running any more. Close this window and start it again.'); });
  }
  function get(path) {
    return fetch(path, { headers: { 'X-MMR-Token': TOKEN } }).then(function (r) {
      return r.json().then(function (data) { if (!r.ok) throw new Error(data.error || 'Request failed'); return data; });
    });
  }
  var refreshSeq = 0;
  function refresh() {
    var mine = ++refreshSeq;
    return get('/api/state').then(function (data) {
      if (mine !== refreshSeq) return data;      // a newer answer is on its way: do not draw an older one over it
      S.data = data;
      if (S.sel && !itemById(S.sel)) { S.sel = null; }
      render();
      return data;
    });
  }
  function run(promise, okText) {
    return promise.then(function (result) {
      if (okText) toast(typeof okText === 'function' ? okText(result) : okText, 'good');
      return refresh().then(function () { return result; });
    }).catch(function (err) { toast(err.message, 'error'); refresh(); throw err; });
  }
  var metaTimer = null;
  function connect() {
    var es = new EventSource('/api/events?t=' + encodeURIComponent(TOKEN));
    es.onmessage = function (e) {
      var ev;
      try { ev = JSON.parse(e.data); } catch (x) { return; }
      if (ev.type === 'state') {
        S.extra = {};
        refresh();
        if (ev.reason === 'auto') {
          if (ev.added && ev.added.length) toast('New mod found: ' + ev.added.slice(0, 3).join(', ') + (ev.added.length > 3 ? ' and ' + (ev.added.length - 3) + ' more' : ''), 'good');
          if (ev.removed && ev.removed.length) toast('No longer installed: ' + ev.removed.slice(0, 3).join(', ') + (ev.removed.length > 3 ? ' and ' + (ev.removed.length - 3) + ' more' : ''));
        }
      } else if (ev.type === 'updates') {
        updatesChecked(ev);
      } else if (ev.type === 'meta') {
        clearTimeout(metaTimer);
        metaTimer = setTimeout(refresh, 250);
      } else if (ev.type === 'progress') {
        S.progress = ev.text || '';
        var p = $('#progress-text');
        if (p && S.progress) p.textContent = S.progress;
      }
    };
    es.onerror = function () { /* the browser reconnects by itself */ };
    es.onopen = function () { if (S.data) refresh(); };
  }

  // ---------------------------------------------------------------------- toasts
  function toast(text, kind, action) {
    var box = h('div', { class: 'toast ' + (kind || '') }, h('p', { text: text }));
    if (action) box.appendChild(h('button', { class: 'btn small', text: action.label, onclick: function () { box.remove(); action.run(); } }));
    box.appendChild(h('button', { class: 'icon-btn', 'aria-label': 'Close', onclick: function () { box.remove(); } }, icon('i-x')));
    $('#toasts').appendChild(box);
    setTimeout(function () { box.remove(); }, kind === 'error' ? 12000 : 6000);
    while ($('#toasts').children.length > 4) $('#toasts').firstChild.remove();
  }

  // --------------------------------------------------------------------- dialogs
  function dialog(opts) {
    var root = $('#modal-root');
    var veil = h('div', { class: 'veil' });
    var box = h('div', { class: 'dialog' + (opts.wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true' });
    var api_ = {
      el: box,
      close: function (value) {
        veil.remove();
        document.removeEventListener('keydown', onKey, true);
        if (opts.onclose) opts.onclose(value);
      }
    };
    function onKey(e) {
      if (e.key === 'Escape' && !opts.locked) { e.stopPropagation(); api_.close(); }
    }
    veil.addEventListener('mousedown', function (e) { if (e.target === veil && !opts.locked) api_.close(); });
    document.addEventListener('keydown', onKey, true);
    veil.appendChild(box);
    root.appendChild(veil);
    opts.build(box, api_);
    var first = box.querySelector('[autofocus], input, .btn.gold, .btn');
    if (first) first.focus();
    return api_;
  }
  function confirmBox(title, text, okLabel, danger) {
    return new Promise(function (resolve) {
      var done = false;
      dialog({
        onclose: function (v) { if (!done) resolve(!!v); },
        build: function (box, d) {
          box.appendChild(h('header', null, h('h2', { text: title })));
          box.appendChild(h('div', { class: 'd-body' }, h('p', { text: text, style: 'margin:0;white-space:pre-line' })));
          box.appendChild(h('footer', null,
            h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(false); } }),
            h('button', { class: 'btn ' + (danger ? 'danger' : 'gold'), text: okLabel, autofocus: true, onclick: function () { done = true; resolve(true); d.close(true); } })));
        }
      });
    });
  }
  function promptBox(title, text, value, okLabel) {
    return new Promise(function (resolve) {
      var done = false;
      dialog({
        onclose: function () { if (!done) resolve(null); },
        build: function (box, d) {
          var input = h('input', { type: 'text', value: value || '', autofocus: true, spellcheck: 'false' });
          function ok() { done = true; resolve(input.value); d.close(); }
          input.addEventListener('keydown', function (e) { if (e.key === 'Enter') ok(); });
          box.appendChild(h('header', null, h('h2', { text: title }), text ? h('p', { text: text }) : null));
          box.appendChild(h('div', { class: 'd-body' }, h('div', { class: 'field' }, h('div', { class: 'path' }, input))));
          box.appendChild(h('footer', null,
            h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(); } }),
            h('button', { class: 'btn gold', text: okLabel || 'Save', onclick: ok })));
          setTimeout(function () { input.select(); }, 0);
        }
      });
    });
  }

  // ------------------------------------------------------------------- pictures
  function coverNode(item) {
    if (item.cover) {
      var img = h('img', { src: '/cover/' + item.cover + '&t=' + encodeURIComponent(TOKEN), alt: '', draggable: 'false', loading: 'lazy' });
      img.addEventListener('error', function () { if (img.parentNode) img.parentNode.replaceChild(Cards.titleCard(item), img); });
      return img;
    }
    return Cards.titleCard(item);
  }
  function toggleBox(item, onchange) {
    var locked = item.kind === 'modio';
    var cls = 'tog' + (item.enabled === true ? ' on' : item.enabled === 'partial' ? ' partial' : '') + (locked ? ' locked' : '');
    var label = locked ? 'Switched ' + (item.enabled ? 'on' : 'off') + " in the game's Mods menu" : item.enabled === true ? 'Disable' : 'Enable';
    var b = h('button', { class: cls, title: label, 'aria-label': label + ' ' + item.name, 'aria-pressed': item.enabled === true ? 'true' : 'false' },
      item.enabled === 'partial' ? null : icon('i-check'));
    b.addEventListener('click', function (e) {
      e.stopPropagation();
      if (locked) { toast("This mod came from the game's own Mods menu. Switch it on or off there."); return; }
      (onchange || setEnabled)(item, item.enabled !== true);
    });
    b.addEventListener('dblclick', function (e) { e.stopPropagation(); });
    return b;
  }
  function bare(version) { return String(version || '').replace(/^v(?=\d)/i, ''); }
  function versionNode(item, cls) {      // '5.01', or '5.01 \u2192 5.02' when there is a newer one
    var up = item.update, has = bare(item.version);
    if (up.state !== 'update') return h('span', { class: cls || '', text: has, title: has });
    var next = bare(up.version);
    if (!next || next === has) next = 'new upload';
    return h('span', { class: (cls ? cls + ' ' : '') + 'ver', title: 'Installed: ' + (has || 'not known') + '\nOn the mod page: ' + next }, (has || '?') + ' \u2192 ', h('b', { text: next }));
  }
  function flagsFor(item) {
    var out = [];
    if (item.new) out.push(h('span', { class: 'flag new', text: 'New' }));
    if (item.update.state === 'update') out.push(h('span', { class: 'flag update', title: item.update.version ? 'Version ' + item.update.version.replace(/^v/i, '') + ' is on the mod page' : 'A newer file is on the mod page', text: 'Update' }));
    if (item.kind === 'modio') out.push(h('span', { class: 'flag', title: "Installed from the game's Mods menu" }, icon('i-lock'), 'In-game'));
    if (item.issues.error) out.push(h('span', { class: 'flag err', title: plural(item.issues.error, 'problem') }, icon('i-error'), String(item.issues.error)));
    else if (item.issues.warning) out.push(h('span', { class: 'flag warn', title: plural(item.issues.warning, 'warning') }, icon('i-warn'), String(item.issues.warning)));
    return out;
  }

  // ---------------------------------------------------------------------- actions
  function setEnabled(item, on) {
    return run(api('/api/toggle', { items: [item.id], on: on })).then(function (r) {
      if (r.soft && r.soft.length) toast(item.name + " was switched off in mods.settings, because its folder is in use and could not be renamed.");
    }).catch(function () {});
  }
  function removeItem(item) {
    if (item.kind === 'modio') { toast("This mod came from the game's own Mods menu. Unsubscribe there to remove it."); return; }
    var parts = item.folders.length + item.dlcs.length + item.menus.length + item.bin.length;
    confirmBox('Remove ' + item.name + '?', 'Its ' + plural(parts, 'part') + ' (' + fmtSize(item.stats.size) + ') will be moved to the manager\'s trash. You can put it back from Settings until you empty the trash.', 'Remove', true)
      .then(function (yes) {
        if (!yes) return;
        S.sel = null;
        run(api('/api/uninstall', { items: [item.id] })).then(function () {
          toast(item.name + ' was removed.', '', { label: 'Undo', run: function () {
            var t = S.data.trash[0];
            if (t) run(api('/api/trash/restore', { id: t.id }), 'Put back.');
          } });
        }).catch(function () {});
      });
  }
  function scan() {
    if (S.scanning) return;
    S.scanning = true; renderStatus();
    S.extra = {};
    api('/api/scan').then(function (r) {
      S.scanning = false;
      refresh().then(function () {
        var n = S.data.summary.total;
        toast(r.added.length ? 'Found ' + plural(r.added.length, 'new mod') + ': ' + r.added.slice(0, 4).join(', ') : 'Scan finished: ' + plural(n, 'mod') + ', nothing new.', r.added.length ? 'good' : '');
      });
    }).catch(function (err) { S.scanning = false; toast(err.message, 'error'); renderStatus(); });
  }
  function checkUpdates() {
    if (S.data.online.checking) return;
    S.data.online.checking = true; render();
    api('/api/updates/check').catch(function (err) { toast(err.message, 'error'); refresh(); });
  }
  function updatesChecked(ev) {          // the manager has Nexus Mods' answer
    refresh().then(function () {
      if (!ev.manual) return;
      if (ev.error) { toast('Updates could not be checked: ' + ev.error, 'error'); return; }
      var s = S.data.summary;
      toast((s.updates ? plural(s.updates, 'mod has', 'mods have') + ' a newer version.' : 'No newer versions found.') +
        (s.unchecked ? ' ' + plural(s.unchecked, 'mod') + ' could not be compared: no mod page is linked, or the installed version is not known.' : ''), s.updates ? 'good' : '');
    });
  }
  function open(what, extra) {
    api('/api/open', Object.assign({ what: what }, extra || {})).catch(function (err) { toast(err.message, 'error'); });
  }
  function gameName() {
    var g = S.data.game;
    return ({ remastered: 'Remastered', nextgen: 'Next-Gen', classic: 'Classic', unknown: 'The Witcher 3' }[g.edition] || 'The Witcher 3') + (g.label ? ' ' + g.label : '');
  }
  // Starting the game looks at the mods first. Problems that would stop it come back instead of a start.
  function launch(force) {
    api('/api/launch', { force: !!force }).then(function (r) {
      if (r.blocked) { refresh().then(function () { launchBlocked(r.findings); }); return; }
      toast(r.how === 'Steam' ? 'Starting the game through Steam.' : 'Starting the game.', 'good');
    }).catch(function (err) { toast(err.message, 'error'); });
  }
  function canSolve(f) { return !f.dismissed && f.fix && f.fix.kind !== 'guide' && f.key !== 'not_writable'; }
  function launchBlocked(found) {
    dialog({ wide: true, build: function (box, d) {
      var can = found.filter(canSolve);
      box.appendChild(h('header', null, h('h2', { text: plural(found.length, 'problem') + ' found before starting' }),
        h('p', { text: 'The manager checked your mods against ' + gameName() + ' first. Left like this, the game may not start, or it starts with some mods switched off.' })));
      var ul = h('ul', { class: 'plan' });
      found.forEach(function (f) {
        ul.appendChild(h('li', null, h('b', { text: f.title }), h('span', { text: (f.fix.kind === 'guide' ? 'Needs you: ' : 'Solution: ') + (f.fix.explain || f.fix.label) })));
      });
      box.appendChild(h('div', { class: 'd-body' }, ul));
      box.appendChild(h('footer', null,
        h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(); } }),
        h('button', { class: 'btn plain', text: 'Show in Health', onclick: function () { d.close(); setTab('health'); } }),
        h('button', { class: 'btn', text: 'Start anyway', onclick: function () { d.close(); launch(true); } }),
        can.length ? h('button', { class: 'btn gold', autofocus: true, onclick: function () {
          d.close();
          api('/api/solve_all', { errors: true }).then(function (r) {
            S.extra = {};
            return refresh().then(function () { if (r.done.length) toast(plural(r.done.length, 'problem') + ' solved.', 'good'); launch(false); });
          }).catch(function (err) { toast(err.message, 'error'); refresh(); });
        } }, icon('i-check'), 'Solve and start') : null));
    } });
  }
  function doFix(finding, alt) {
    api('/api/fix', { key: finding.key, alt: !!alt }).then(function (r) {
      if (r.install) { openInstall(r.install.path || undefined, r.install.then_remove); return; }
      if (r.missing) { locateMerger(); return; }
      if (r.message) toast(r.message, 'good');
      S.extra = {};
      refresh();
    }).catch(function (err) { toast(err.message, 'error'); refresh(); });
  }
  function solveAll() {
    var list = S.data.findings.filter(function (f) { return f.severity !== 'info' && canSolve(f); });
    var guided = S.data.findings.filter(function (f) { return !f.dismissed && f.severity !== 'info' && f.fix && !canSolve(f); });
    if (!list.length) { toast(guided.length ? 'What is left needs a choice from you: use its own Solve button.' : 'Nothing needs solving.'); return; }
    dialog({ wide: true, build: function (box, d) {
      box.appendChild(h('header', null, h('h2', { text: 'Solve ' + plural(list.length, 'problem') + '?' }),
        h('p', { text: 'Each one gets its recommended solution. Nothing is deleted: a mod that is switched off stays installed, and a file that is removed goes to the trash.' })));
      var ul = h('ul', { class: 'plan' });
      list.forEach(function (f) { ul.appendChild(h('li', null, h('b', { text: f.title }), h('span', { text: f.fix.explain || f.fix.label }))); });
      var body = h('div', { class: 'd-body' }, ul);
      if (guided.length) body.appendChild(h('p', { class: 'quiet', text: plural(guided.length, 'other') + ' need' + (guided.length === 1 ? 's' : '') + ' a choice from you and stay' + (guided.length === 1 ? 's' : '') + ' in the list.' }));
      box.appendChild(body);
      box.appendChild(h('footer', null, h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(); } }),
        h('button', { class: 'btn gold', autofocus: true, onclick: function () {
          d.close();
          api('/api/solve_all').then(function (r) {
            S.extra = {};
            refresh().then(function () {
              toast(r.done.length ? plural(r.done.length, 'problem') + ' solved' + (r.left.length ? ', ' + r.left.length + ' left for you.' : '.') : 'Nothing could be solved in one go.', r.done.length ? 'good' : '');
            });
          }).catch(function (err) { toast(err.message, 'error'); refresh(); });
        } }, icon('i-check'), 'Solve all')));
    } });
  }
  // --------------------------------------------------------------- Script Merger
  function openMerger() {
    api('/api/merger').then(function (r) {
      if (r.missing) locateMerger(); else toast('Script Merger started.', 'good');
    }).catch(function (err) { toast(err.message, 'error'); });
  }
  function locateMerger() {
    dialog({ build: function (box, d) {
      var input = h('input', { type: 'text', spellcheck: 'false', autofocus: true, 'aria-label': 'Path to Script Merger' });
      function save(path) {
        if (!path) { input.focus(); return; }
        api('/api/settings', { script_merger: path }).then(function () { return api('/api/merger'); }).then(function (r) {
          if (r.missing) { toast('There is no program at that path.', 'error'); return; }
          d.close(); toast('Script Merger started. The manager will remember where it is.', 'good'); refresh();
        }).catch(function (err) { toast(err.message, 'error'); });
      }
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') save(input.value.trim()); });
      box.appendChild(h('header', null, h('h2', { text: 'Where is Script Merger?' }),
        h('p', { text: 'The manager looked in and next to the game folder, in Documents, Downloads and on the Desktop and did not find it. Script Merger is a separate program from Nexus Mods; for this game take an edition made for Remastered (Script Merger - Remastered, or the Fresh and Automated Edition) and unpack it anywhere. Point to its .exe here once and the button opens it from then on.' })));
      box.appendChild(h('div', { class: 'd-body' }, h('div', { class: 'field' }, h('label', { text: 'The Script Merger program (.exe)' }), h('div', { class: 'path' }, input,
        h('button', { class: 'btn', text: 'Browse', onclick: function () {
          api('/api/pick', { kind: 'program', title: 'Script Merger' }).then(function (r) {
            if (!r.supported) { toast('Type or paste the path into the field instead.'); input.focus(); return; }
            if (r.paths.length) { input.value = r.paths[0]; save(r.paths[0]); }
          }).catch(function (err) { toast(err.message, 'error'); });
        } })))));
      box.appendChild(h('footer', null, h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(); } }),
        h('button', { class: 'btn gold', text: 'Open it', onclick: function () { save(input.value.trim()); } })));
    } });
  }
  // ------------------------------------------------------------ report for Claude
  function copyText(text) {
    function byHand() {
      var ta = h('textarea', { style: 'position:fixed;left:-999px;top:0' });
      ta.value = text; document.body.appendChild(ta); ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
      return ok ? Promise.resolve() : Promise.reject(new Error('copy'));
    }
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).catch(byHand);
    return byHand();
  }
  function makePackage() {
    toast('Collecting the files.');
    api('/api/crash/package').then(function (r) {
      toast('Saved ' + r.path.split(/[\\/]/).pop() + '. Its folder is open: attach the zip to your chat with Claude.', 'good');
    }).catch(function (err) { toast(err.message, 'error'); });
  }
  function reportForClaude() {
    api('/api/crash/report').then(function (r) {
      dialog({ wide: true, build: function (box, d) {
        var ta = h('textarea', { class: 'report', readonly: 'readonly', spellcheck: 'false', 'aria-label': 'The report' });
        ta.value = r.text;
        box.appendChild(h('header', null, h('h2', { text: 'Report for Claude' }),
          h('p', { text: 'Everything the manager knows, written as a request for help: the crash, what changed since the game last worked, every mod and add-on file, and the problems found. Copy it into a chat with Claude. The manager itself sends nothing anywhere.' })));
        box.appendChild(h('div', { class: 'd-body' }, ta,
          h('p', { class: 'quiet', text: 'The help package is a zip with this report plus the files Claude usually asks for next: the crash logs, your settings files, and every script your mods replace next to the game\'s own version.' })));
        box.appendChild(h('footer', null, h('button', { class: 'btn plain', text: 'Close', onclick: function () { d.close(); } }),
          h('button', { class: 'btn', onclick: makePackage }, icon('i-box'), 'Make a help package'),
          h('button', { class: 'btn gold', autofocus: true, onclick: function () {
            copyText(r.text).then(function () { toast('Copied. Paste it into a chat with Claude.', 'good'); },
              function () { ta.focus(); ta.select(); toast('Press Ctrl+C to copy the selected text.'); });
          } }, icon('i-copy'), 'Copy the report')));
      } });
    }).catch(function (err) { toast(err.message, 'error'); });
  }
  function select(id) {
    S.sel = id;
    var item = itemById(id);
    if (item && item.new) api('/api/item/seen', { items: [id] }).then(function () { item.new = false; });
    render();
    if (id && !S.extra[id]) {
      get('/api/item?id=' + encodeURIComponent(id)).then(function (d) { S.extra[id] = d; if (S.sel === id) renderDetails(); }).catch(function () {});
    }
  }

  // ------------------------------------------------------------------------ frame
  // The filters scroll sideways when they are wider than their place, which would cut one off at the edge:
  // give them a row of their own instead.
  function fitBar() {
    var bar = $('.bar'), filters = bar && $('.filters', bar);
    if (!filters) return;
    bar.classList.remove('wrapped');
    if (filters.scrollWidth > filters.clientWidth + 1) bar.classList.add('wrapped');
  }
  window.addEventListener('resize', fitBar);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitBar);   // widths change when the fonts arrive

  var TABS = [['mods', 'Mods'], ['order', 'Load order'], ['health', 'Health'], ['crash', 'Crashes'], ['settings', 'Settings']];
  function render() {
    var d = S.data;
    if (!d) return;
    var hasGame = !!d.game;
    $('#app').hidden = !hasGame;
    $('#welcome').hidden = hasGame;
    if (!hasGame) { renderWelcome(); return; }
    document.documentElement.style.setProperty('--card', { s: '196px', m: '250px', l: '320px' }[d.settings.card_size] || '250px');
    renderTop(); renderBanners(); renderView(); renderDetails(); renderHints(); renderStatus();
  }
  function renderTop() {
    var d = S.data, tabs = clear($('#tabs'));
    TABS.forEach(function (t) {
      var b = h('button', { class: 'tab', role: 'tab', 'aria-selected': S.tab === t[0] ? 'true' : 'false', text: t[1], onclick: function () { setTab(t[0]); } });
      if (t[0] === 'health') {
        if (d.summary.errors) b.appendChild(h('span', { class: 'count', text: String(d.summary.errors) }));
        else if (d.summary.warnings) b.appendChild(h('span', { class: 'count warn', text: String(d.summary.warnings) }));
      }
      if (t[0] === 'crash' && d.crash) {
        if (d.crash.hunt && d.crash.hunt.active) b.appendChild(h('span', { class: 'count warn', text: String(d.crash.hunt.step) }));
        else if (d.crash.new) b.appendChild(h('span', { class: 'count', text: '!' }));
      }
      tabs.appendChild(b);
    });
    var g = d.game, chip = clear($('#game-chip'));
    var edition = { remastered: 'Remastered', nextgen: 'Next-Gen', classic: 'Classic', unknown: 'The Witcher 3' }[g.edition] || 'The Witcher 3';
    chip.appendChild(h('div', null, h('b', { text: edition + (g.label ? ' ' + g.label : '') }), h('span', { text: g.root })));
    chip.title = g.root + (g.version ? '\nwitcher3.exe ' + g.version : '');
    chip.onclick = function () { setTab('settings'); };
    $('#launch').onclick = function () { launch(!!(d.crash && d.crash.hunt && d.crash.hunt.active)); };
    $('#launch').disabled = !!g.running;
    $('#launch').querySelector('span').textContent = g.running ? 'Game is running' : 'Launch game';
  }
  function setTab(tab) {
    var toTop = function () {       // a page keeps its place while it is redrawn, but a different page starts at its top
      var page = document.querySelector('#view .page');
      if (page && S.tab !== tab) page.scrollTop = 0;
    };
    if (S.tab === 'order' && tab !== 'order' && S.orderDraft && orderChanged()) {
      confirmBox('Leave without applying?', 'You moved mods in the load order but did not apply it.', 'Discard changes', true).then(function (yes) {
        if (yes) { toTop(); S.orderDraft = null; S.tab = tab; S.sel = null; render(); }
      });
      return;
    }
    toTop();
    S.tab = tab; S.orderDraft = null;
    if (tab !== 'mods') S.sel = null;
    render();
  }
  function renderBanners() {
    var box = clear($('#banners'));
    S.data.findings.forEach(function (f) {
      if (f.key === 'switch_off' || f.key === 'not_writable') {
        box.appendChild(h('div', { class: 'banner error' }, icon('i-error'), h('p', null, h('b', { text: f.title + '. ' }), f.key === 'switch_off' ? 'The game is loading none of your mods.' : 'Installing and switching mods will fail until this is solved.'),
          f.fix ? h('button', { class: 'btn small gold', text: f.fix.label, onclick: function () { doFix(f); } }) : h('button', { class: 'btn small', text: 'What to do', onclick: function () { setTab('health'); } })));
      } else if (f.key === 'running') {
        box.appendChild(h('div', { class: 'banner info' }, icon('i-info'), h('p', { text: 'The game is running. Changes take effect the next time it starts.' })));
      }
    });
    var c = S.data.crash, u = S.data.update;
    if (c && c.hunt && c.hunt.active && S.tab !== 'crash') {
      box.appendChild(h('div', { class: 'banner warn' }, icon('i-search'), h('p', null, h('b', { text: 'The crash search is running. ' }),
        c.hunt.on + ' of ' + c.hunt.total + ' are switched on for test ' + c.hunt.step + '. Your mods go back the way they were when it ends.'),
        h('button', { class: 'btn small gold', text: 'Continue', onclick: function () { setTab('crash'); } })));
    } else if (c && c.new && c.latest && S.tab !== 'crash' && !(c.hunt && c.hunt.result)) {
      var L = c.latest;
      box.appendChild(h('div', { class: 'banner error' }, icon('i-error'), h('p', null, h('b', { text: 'The game crashed ' + stamp(L.time, true) + (L.phase === 'start' ? ', while starting. ' : '. ') }),
        c.changes.length ? plural(c.changes.length, 'thing') + ' changed since it last worked.' : 'See what is known and how to find the cause.'),
        h('button', { class: 'btn small gold', text: 'Open Crashes', onclick: function () { setTab('crash'); } })));
    }
    if (u) {
      box.appendChild(h('div', { class: 'banner info' }, icon('i-info'), h('p', null, h('b', { text: 'The game was updated from ' + u.from + ' to ' + u.to + '. ' }),
        'Your mods were checked against the new version: ' + (S.data.summary.errors ? plural(S.data.summary.errors, 'problem') + ' to solve.' : 'nothing that would stop them was found.')),
        S.data.summary.errors ? h('button', { class: 'btn small gold', text: 'Open Health', onclick: function () { setTab('health'); } }) : null,
        h('button', { class: 'btn small plain', text: 'OK', onclick: function () { api('/api/update/dismiss').then(refresh); } })));
    }
  }
  function stamp(sec, inSentence) {            // a moment: 'today at 09:52', '4 days ago at 09:52', 'Nov 27, 2026, 09:52'
    if (!sec) return 'at an unknown time';
    var dt = new Date(sec * 1000), now = new Date();
    var hm = ('0' + dt.getHours()).slice(-2) + ':' + ('0' + dt.getMinutes()).slice(-2);
    if (dt.toDateString() === now.toDateString()) return 'today at ' + hm;
    var y = new Date(now.getTime() - 86400000);
    if (dt.toDateString() === y.toDateString()) return 'yesterday at ' + hm;
    var day = fmtDate(sec);
    if (/ago$/.test(day)) return day + ' at ' + hm;       // '4 days ago at 09:52', never 'on 4 days ago'
    return (inSentence ? 'on ' : '') + day + ', ' + hm;
  }
  function renderHints() {
    var keys = S.tab === 'mods'
      ? [['Arrows', 'Move'], ['Space', 'Enable / disable'], ['Del', 'Remove'], ['F5', 'Scan'], ['Ctrl F', 'Search'], ['V', 'Grid / list'], ['Ins', 'Install']]
      : S.tab === 'order' ? [['Drag', 'Reorder'], ['Alt ↑ ↓', 'Move the selected row'], ['F5', 'Scan']]
        : [['F5', 'Scan'], ['1 – 5', 'Switch page']];
    var box = clear($('#hint-keys'));
    keys.forEach(function (k) { box.appendChild(h('span', null, h('kbd', { text: k[0] }), k[1])); });
  }
  function renderStatus() {
    var d = S.data, box = clear($('#status'));
    if (!d || !d.game) return;
    var s = d.summary, on = d.online;
    if (S.scanning) box.appendChild(h('span', null, h('i', { class: 'dot working' }), 'Scanning'));
    else if (on.checking) box.appendChild(h('span', null, h('i', { class: 'dot working' }), 'Checking for updates'));
    else if (on.online && (on.busy || on.pending)) box.appendChild(h('span', null, h('i', { class: 'dot working' }), 'Looking up mod pages'));
    else if (on.online && on.offline) box.appendChild(h('span', { title: on.error }, h('i', { class: 'dot off' }), 'Mod pages: no connection'));
    box.appendChild(h('span', { text: plural(s.total, 'mod') + ', ' + s.enabled + ' enabled' }));
    box.appendChild(h('span', { text: fmtSize(s.size) }));
    box.appendChild(h('span', null, h('i', { class: 'dot' + (d.settings.auto_scan ? '' : ' off') }), d.settings.auto_scan ? 'Watching the Mods folder' : 'Automatic scan is off'));
  }

  // ------------------------------------------------------------------- mods page
  var SORTS = [['name', 'Name'], ['order', 'Load order'], ['added', 'Recently added'], ['size', 'Size'], ['type', 'Kind']];
  function visibleItems() {
    var d = S.data, q = S.query.trim().toLowerCase();
    var items = d.items.filter(function (i) {
      if (S.filter === 'on' && i.enabled !== true) return false;
      if (S.filter === 'off' && i.enabled === true) return false;
      if (S.filter === 'new' && !i.new) return false;
      if (S.filter === 'updates' && i.update.state !== 'update') return false;
      if (S.filter === 'issues' && !(i.issues.error || i.issues.warning)) return false;
      if (S.filter === 'modio' && i.kind !== 'modio') return false;
      if (q) {
        var hay = (i.name + ' ' + i.folder + ' ' + (i.author || '') + ' ' + Cards.kindLabel(i.type) + ' ' + (i.page ? i.page.name : '')).toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
    var sort = d.settings.sort || 'name';
    items.sort(function (a, b) {
      if (sort === 'order') { var ao = a.order == null ? 1e9 : a.order, bo = b.order == null ? 1e9 : b.order; if (ao !== bo) return ao - bo; }
      else if (sort === 'added') { if (a.added !== b.added) return b.added - a.added; }
      else if (sort === 'size') { if (a.stats.size !== b.stats.size) return b.stats.size - a.stats.size; }
      else if (sort === 'type') { var c = Cards.kindLabel(a.type).localeCompare(Cards.kindLabel(b.type)); if (c) return c; }
      return a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true });
    });
    return items;
  }
  function renderView() {
    var view = $('#view');
    $('#app').classList.toggle('has-details', S.tab === 'mods' && !!S.sel);
    if (S.tab === 'order') return renderOrder(view);
    if (S.tab === 'health') return renderHealth(view);
    if (S.tab === 'crash') return renderCrash(view);
    if (S.tab === 'settings') return renderSettings(view);
    var d = S.data, s = d.summary;
    var oldScroll = $('.scroll', view), top = oldScroll ? oldScroll.scrollTop : 0;
    var hadSearchFocus = document.activeElement && document.activeElement.id === 'q';
    var caret = hadSearchFocus ? document.activeElement.selectionStart : 0;
    clear(view);

    var bar = h('div', { class: 'bar' });
    var q = h('input', { id: 'q', type: 'text', placeholder: 'Search mods', value: S.query, spellcheck: 'false', 'aria-label': 'Search mods' });
    q.addEventListener('input', function () { S.query = q.value; renderView(); });
    bar.appendChild(h('div', { class: 'search' }, icon('i-search'), q));
    var filters = h('div', { class: 'filters', role: 'group', 'aria-label': 'Show' });
    var problems = d.items.filter(function (i) { return i.issues.error || i.issues.warning; }).length;
    [['all', 'All', s.total, true], ['on', 'Enabled', s.enabled, true], ['off', 'Disabled', s.disabled, s.disabled > 0],
      ['new', 'New', s.new, s.new > 0], ['updates', 'Updates', s.updates, s.updates > 0], ['issues', 'Problems', problems, problems > 0], ['modio', 'In-game menu', s.modio, s.modio > 0]].forEach(function (f) {
      if (!f[3] && S.filter !== f[0]) return;
      filters.appendChild(h('button', { class: 'filter' + (f[0] === 'issues' ? ' hot' : ''), 'aria-pressed': S.filter === f[0] ? 'true' : 'false', onclick: function () { S.filter = f[0]; renderView(); } }, f[1], h('i', { text: String(f[2]) })));
    });
    if (S.filter === 'new' && s.new > 0) filters.appendChild(h('button', { class: 'btn plain small', style: 'margin-left:10px', text: 'Mark all as seen', onclick: function () { S.filter = 'all'; api('/api/item/seen', {}).then(refresh); } }));
    bar.appendChild(filters);
    bar.appendChild(h('span', { class: 'bar-gap' }));
    var sel = h('select', { 'aria-label': 'Sort by', title: 'Sort by' });
    SORTS.forEach(function (o) { sel.appendChild(h('option', { value: o[0], selected: d.settings.sort === o[0], text: o[1] })); });
    sel.addEventListener('change', function () { d.settings.sort = sel.value; api('/api/settings', { sort: sel.value }); renderView(); });
    bar.appendChild(sel);
    bar.appendChild(h('div', { class: 'seg' },
      h('button', { class: 'icon-btn', title: 'Grid', 'aria-label': 'Grid view', 'aria-pressed': d.settings.view !== 'list' ? 'true' : 'false', onclick: function () { setView('grid'); } }, icon('i-grid')),
      h('button', { class: 'icon-btn', title: 'List', 'aria-label': 'List view', 'aria-pressed': d.settings.view === 'list' ? 'true' : 'false', onclick: function () { setView('list'); } }, icon('i-list'))));
    bar.appendChild(h('span', { class: 'sep' }));
    bar.appendChild(h('button', { class: 'icon-btn', title: 'Scan the game folders again (F5)', 'aria-label': 'Scan', onclick: scan }, icon('i-scan')));
    bar.appendChild(h('button', { class: 'btn', id: 'updates-btn', disabled: !!d.online.checking, title: !d.online.online ? 'Needs "Look mods up on Nexus Mods" in Settings' : 'Ask Nexus Mods for newer versions of your mods' + (d.online.checked ? '. Last checked ' + stamp(d.online.checked, true) : ''), 'aria-label': 'Check for updates', onclick: checkUpdates }, icon('i-update'), h('span', { text: d.online.checking ? 'Checking...' : 'Check for updates' })));
    bar.appendChild(h('button', { class: 'btn', id: 'merger-btn', title: 'Open Script Merger to merge mods that change the same script', onclick: openMerger }, icon('i-merge'), 'Open Script Merger'));
    bar.appendChild(h('button', { class: 'btn gold', onclick: function () { openInstall(); } }, icon('i-plus'), 'Install'));
    view.appendChild(bar);
    fitBar();

    var scroll = h('div', { class: 'scroll', id: 'scroll' });
    var items = visibleItems();
    if (!d.items.length) {
      scroll.appendChild(h('div', { class: 'empty' }, h('h2', { text: 'No mods yet' }),
        h('p', { text: 'Install a download, or copy a mod folder into the game\'s Mods folder. It shows up here by itself.' }),
        h('div', { class: 'd-actions', style: 'justify-content:center' },
          h('button', { class: 'btn gold', onclick: function () { openInstall(); } }, icon('i-plus'), 'Install a mod'),
          h('button', { class: 'btn', onclick: function () { open('mods'); } }, icon('i-folder'), 'Open the Mods folder'))));
    } else if (!items.length) {
      scroll.appendChild(h('div', { class: 'empty' }, h('h2', { text: 'Nothing matches' }),
        h('p', { text: S.query ? 'No mod has "' + S.query + '" in its name, folder or author.' : 'No mod fits this filter.' }),
        h('button', { class: 'btn', text: 'Show all mods', onclick: function () { S.query = ''; S.filter = 'all'; renderView(); } })));
    } else if (d.settings.view === 'list') {
      scroll.appendChild(renderList(items));
    } else {
      var grid = h('div', { class: 'grid', id: 'grid' });
      items.forEach(function (item) { grid.appendChild(card(item)); });
      scroll.appendChild(grid);
    }
    view.appendChild(scroll);
    scroll.scrollTop = top;
    if (hadSearchFocus) { q.focus(); try { q.setSelectionRange(caret, caret); } catch (e) { /* ignore */ } }
  }
  function setView(v) {
    S.data.settings.view = v;
    api('/api/settings', { view: v });
    renderView();
  }
  function card(item) {
    var el = h('div', { class: 'card' + (S.sel === item.id ? ' sel' : '') + (item.enabled === true ? '' : ' off'), tabindex: '0', role: 'button', 'aria-label': item.name, dataset: { id: item.id } });
    var cover = h('div', { class: 'cover' }, coverNode(item), toggleBox(item), h('div', { class: 'flags' }, flagsFor(item)));
    var meta = h('div', { class: 'meta' }, h('span', { text: Cards.kindLabel(item.type) }));
    if (item.enabled !== true) meta.appendChild(h('span', { class: 'off', text: item.enabled === 'partial' ? 'Partly enabled' : item.folders.length && !item.folders[0].valid ? 'Not loaded' : 'Disabled' }));
    if (item.version || item.update.state === 'update') meta.appendChild(versionNode(item));
    el.appendChild(cover);
    el.appendChild(h('div', { class: 'body' }, h('div', { class: 'name', text: item.name, title: item.name }), meta));
    el.addEventListener('click', function () { select(item.id); });
    el.addEventListener('dblclick', function () { if (item.kind !== 'modio') setEnabled(item, item.enabled !== true); });
    return el;
  }
  function renderList(items) {
    var sort = S.data.settings.sort;
    function head(key, label) {
      return h('button', { class: sort === key ? 'sorted' : '', text: label, onclick: function () { S.data.settings.sort = key; api('/api/settings', { sort: key }); renderView(); } });
    }
    var list = h('div', { class: 'list', id: 'grid' });
    list.appendChild(h('div', { class: 'list-head' }, h('span'), h('span'), head('name', 'Mod'), h('span', { text: 'Version' }), head('type', 'Kind'), head('order', 'Loads'), head('size', 'Size'), head('added', 'Added'), h('span')));
    items.forEach(function (item) {
      var row = h('div', { class: 'row' + (S.sel === item.id ? ' sel' : '') + (item.enabled === true ? '' : ' off'), tabindex: '0', role: 'button', 'aria-label': item.name, dataset: { id: item.id } },
        toggleBox(item),
        h('div', { class: 'cover' }, coverNode(item)),
        h('div', { style: 'min-width:0' }, h('div', { class: 'name', text: item.name }), h('div', { class: 'sub', text: item.folder + (item.author ? '   by ' + item.author : '') })),
        versionNode(item, 'cell'),
        h('div', { class: 'cell', text: Cards.kindLabel(item.type) }),
        h('div', { class: 'cell num', text: item.order != null ? ordinal(item.order) : item.enabled === true ? '' : 'Off' }),
        h('div', { class: 'cell', text: fmtSize(item.stats.size) }),
        h('div', { class: 'cell', text: fmtDate(item.added) }),
        h('div', { class: 'inline-flags' }, flagsFor(item)));
      row.addEventListener('click', function () { select(item.id); });
      row.addEventListener('dblclick', function () { if (item.kind !== 'modio') setEnabled(item, item.enabled !== true); });
      list.appendChild(row);
    });
    return list;
  }

  // --------------------------------------------------------------------- details
  function renderDetails() {
    var panel = $('#details'), item = S.tab === 'mods' && S.sel ? itemById(S.sel) : null;
    panel.hidden = !item;
    if (!item) { clear(panel); return; }
    var keep = panel.dataset.id === item.id ? panel.scrollTop : 0;
    clear(panel);
    panel.dataset.id = item.id;
    var extra = S.extra[item.id];
    var local = item.kind !== 'modio';

    panel.appendChild(h('div', { class: 'd-cover' }, coverNode(item),
      h('button', { class: 'icon-btn d-close', title: 'Close (Esc)', 'aria-label': 'Close', onclick: function () { S.sel = null; render(); } }, icon('i-x')),
      local ? h('button', { class: 'btn small d-pic', title: 'Choose where this picture comes from', onclick: function () { openPicture(item); } }, icon('i-image'), 'Picture') : null));

    var pad = h('div', { class: 'd-pad' });
    pad.appendChild(h('h2', { class: 'd-title', text: item.name }));
    var by = h('p', { class: 'd-by' });
    if (item.author) by.appendChild(h('span', { text: 'by ' + item.author }));
    if (item.version || item.update.state === 'update') by.appendChild(h('span', null, 'Version ', versionNode(item)));
    by.appendChild(h('span', { text: Cards.kindLabel(item.type) }));
    pad.appendChild(by);

    var stateText, stateSub;
    if (!local) { stateText = item.enabled ? 'Enabled' : 'Disabled'; stateSub = "Switched on and off in the game's own Mods menu"; }
    else if (item.enabled === true) { stateText = 'Enabled'; stateSub = item.order != null ? 'Loads ' + ordinal(item.order) + ' of ' + S.data.order.filter(function (o) { return o.enabled; }).length : 'Loaded with the game'; }
    else if (item.enabled === 'partial') { stateText = 'Partly enabled'; stateSub = 'Some parts are on, some are off. Click to enable all of it.'; }
    else if (item.folders.length && !item.folders[0].valid) { stateText = 'Not loaded'; stateSub = 'The folder name does not start with "mod". See the problem below.'; }
    else { stateText = 'Disabled'; stateSub = item.folders.length && item.folders[0].settings_off && !item.folders[0].tilde ? 'Switched off in mods.settings' : 'The game skips it'; }
    var state = h('button', { class: 'd-state' + (item.enabled === true ? ' on' : '') + (local ? '' : ' locked') }, toggleBox(item), h('div', null, h('b', { text: stateText }), h('small', { text: stateSub })));
    if (local) state.addEventListener('click', function () { setEnabled(item, item.enabled !== true); });
    pad.appendChild(state);

    var up = item.update;
    if (up.state === 'update') {
      pad.appendChild(h('div', { class: 'note update' },
        h('b', { text: up.version && up.version !== up.installed ? 'Version ' + up.version.replace(/^v/i, '') + ' is available' : 'A newer upload of this version is available' }),
        h('p', { text: (up.installed ? 'You have ' + up.installed.replace(/^v/i, '') + '. ' : '') + (up.file ? 'The new file is "' + up.file + '"' + (up.date ? ', uploaded ' + when(up.date) : '') + '. ' : '') + 'Download it from the mod page, then install it here: it replaces the old one.' }),
        h('div', { class: 'd-actions' },
          h('button', { class: 'btn small gold', text: 'Get it on Nexus Mods', onclick: function () { open('url', { url: up.url }); } }),
          h('button', { class: 'btn small', text: 'Skip this version', title: 'Say nothing about this version again. The one after it is shown.', onclick: function () { skipUpdate(item, up.mark); } }))));
    } else if (up.state === 'skipped') {
      pad.appendChild(h('p', { class: 'd-text', style: 'color:var(--ash);font-size:13.5px' }, 'You skipped version ' + (up.version || '(no number)').replace(/^v/i, '') + '. ',
        h('span', { class: 'link', text: 'Show it again', onclick: function () { skipUpdate(item, ''); } })));
    }

    if (item.summary) pad.appendChild(h('p', { class: 'd-text', text: plainText(item.summary) }));

    var actions = h('div', { class: 'd-actions' });
    if (item.page) actions.appendChild(h('button', { class: 'btn small gold', onclick: function () { open('url', { url: item.page.url }); } }, icon('i-link'), 'Open on ' + item.page.source));
    actions.appendChild(h('button', { class: 'btn small', onclick: function () { open('item', { item: item.id }); } }, icon('i-folder'), 'Open folder'));
    if (local) {
      actions.appendChild(h('button', { class: 'btn small', onclick: function () { renameItem(item); } }, icon('i-pen'), 'Rename'));
      actions.appendChild(h('button', { class: 'btn small danger', onclick: function () { removeItem(item); } }, icon('i-trash'), 'Remove'));
    }
    pad.appendChild(actions);

    if (local && item.page && item.page.source === 'Nexus Mods') {
      pad.appendChild(h('p', { class: 'd-text', style: 'color:var(--ash);font-size:13.5px' }, pageReason(item.page) + ' ',
        h('span', { class: 'link', text: 'Not the right page?', onclick: function () { openMatch(item); } })));
    } else if (local && !item.page) {
      pad.appendChild(h('p', { class: 'd-text', style: 'color:var(--ash);font-size:13.5px' }, 'No mod page is linked, so the picture is a drawn title card. ',
        h('span', { class: 'link', text: 'Find its page', onclick: function () { openMatch(item); } })));
    }
    var findings = S.data.findings.filter(function (f) { return f.mods.indexOf(item.id) >= 0 && !f.dismissed; });
    if (findings.length) {
      var sec = h('section', { class: 'sec' }, h('h3', { text: 'Needs attention' }));
      findings.forEach(function (f) {
        sec.appendChild(h('div', { class: 'note ' + f.severity }, h('b', { text: f.title }), h('p', { text: f.detail }),
          f.fix && f.severity !== 'info' ? h('p', { class: 'solution', text: f.fix.explain || f.fix.label }) : null,
          f.fix ? h('button', { class: 'btn small gold', text: f.severity === 'info' && f.fix.kind === 'ack' ? 'Got it' : 'Solve', title: f.fix.explain || f.fix.label, onclick: function () { doFix(f); } }) : null));
      });
      pad.appendChild(sec);
    }

    if (local && item.folders.length) {
      var f0 = item.folders[0];
      var input = h('input', { type: 'number', min: '0', max: '9999', value: f0.priority == null ? '' : String(f0.priority), placeholder: 'none', 'aria-label': 'Priority' });
      var setP = function (v) {
        run(api('/api/priority', { name: f0.name, priority: v })).catch(function () {});
      };
      input.addEventListener('change', function () { setP(input.value === '' ? null : Math.max(0, Math.min(9999, parseInt(input.value, 10) || 0))); });
      pad.appendChild(h('section', { class: 'sec' }, h('h3', { text: 'Load order' }),
        h('dl', { class: 'facts' },
          h('dt', { text: 'Priority' }),
          h('dd', null, h('span', { class: 'prio' },
            h('button', { class: 'icon-btn', title: 'Earlier (wins more often)', 'aria-label': 'Lower number', onclick: function () { setP(Math.max(0, (f0.priority == null ? 1 : f0.priority) - 1)); } }, icon('i-up')),
            input,
            h('button', { class: 'icon-btn', title: 'Later', 'aria-label': 'Higher number', onclick: function () { setP(Math.min(9999, (f0.priority == null ? 0 : f0.priority) + 1)); } }, icon('i-down'))),
            f0.priority != null ? h('button', { class: 'btn plain small', style: 'margin-left:8px', text: 'Clear', onclick: function () { setP(null); } }) : null,
            h('small', { text: 'The lowest number loads first and wins. Mods without a number load after the numbered ones, by name.' })))));
    }

    var facts = h('dl', { class: 'facts' });
    function fact(label, value, small) { facts.appendChild(h('dt', { text: label })); facts.appendChild(h('dd', null, value, small ? h('small', { text: small }) : null)); }
    if (item.folders.length) fact(item.folders.length > 1 ? 'Mod folders' : 'Mod folder', item.folders.map(function (f) { return f.disk; }).join(', '));
    if (item.dlcs.length) fact(item.dlcs.length > 1 ? 'DLC folders' : 'DLC folder', item.dlcs.map(function (f) { return f.name; }).join(', '), 'Adds new things to the game the way its own expansions do');
    item.menus.forEach(function (m) {
      fact('Settings page', m.pages.length ? 'Options > ' + m.pages[0].split('.').map(function (p) { return p.replace(/_/g, ' '); }).join(' > ') : m.file,
        m.file + (m.error ? ' (damaged)' : ', ' + plural(m.options, 'setting')) + (m.enabled ? '' : ', switched off'));
    });
    if (item.stats.scripts) fact('Scripts', plural(item.stats.scripts, 'file'), (item.stats.annotations ? plural(item.stats.annotations, 'hook') + ' into the game' : '') + (item.stats.overrides ? (item.stats.annotations ? ', ' : '') + plural(item.stats.overrides, 'game file') + ' replaced' : ''));
    if (item.stats.blobs) fact('Compiled scripts', 'Yes');
    if (item.stats.bundle_files) fact('Game files changed', String(item.stats.bundle_files), 'Models, textures, definitions and the like, packed in ' + plural(item.stats.bundles, 'bundle'));
    if (item.stats.strings) fact('Languages', String(item.stats.strings));
    if (item.bin.length) fact('Files in bin', String(item.bin.length), item.bin.slice(0, 3).join(', '));
    if (item.has_keys) fact('Keys', 'Brings its own key bindings');
    fact('Size', fmtSize(item.stats.size), plural(item.stats.files, 'file'));
    fact('Added', fmtDate(item.added), item.source === 'manager' ? 'Installed by the manager' + (item.archive ? ' from ' + item.archive : '') : item.source === 'modio' ? "From the game's Mods menu" : 'Copied in by hand, found by the scan');
    pad.appendChild(h('section', { class: 'sec' }, h('h3', { text: 'What it is' }), facts));

    if (extra) {
      if (extra.readme) pad.appendChild(h('section', { class: 'sec' }, h('h3', { text: 'Readme' }), h('pre', { class: 'readme', text: extra.readme })));
      if (extra.scripts_total) {
        var ul = h('ul', { class: 'files' });
        extra.scripts.forEach(function (s) { ul.appendChild(h('li', { class: extra.overrides.indexOf(s) >= 0 ? 'mark' : '', text: s, title: extra.overrides.indexOf(s) >= 0 ? 'Replaces a script of the game' : '' })); });
        pad.appendChild(h('section', { class: 'sec' }, h('h3', { text: 'Script files' }), ul));
      }
      if (extra.bundle_total) {
        var ul2 = h('ul', { class: 'files' });
        extra.bundle_files.forEach(function (s) { ul2.appendChild(h('li', { text: s })); });
        if (extra.bundle_total > extra.bundle_files.length) ul2.appendChild(h('li', { text: '... and ' + (extra.bundle_total - extra.bundle_files.length) + ' more' }));
        pad.appendChild(h('section', { class: 'sec' }, h('h3', { text: 'Game files it changes' }), ul2));
      }
    }
    panel.appendChild(pad);
    panel.scrollTop = keep;
  }
  function skipUpdate(item, mark) { run(api('/api/item/skip_update', { item: item.id, mark: mark })).catch(function () {}); }
  function renameItem(item) {
    promptBox('Rename', 'Only the name shown here changes. The folder keeps its name, so the game and other tools are not affected. Leave empty to go back to the original name.', item.custom_name || item.name, 'Rename')
      .then(function (value) { if (value != null) run(api('/api/item/rename', { item: item.id, name: value })).catch(function () {}); });
  }

  // ------------------------------------------------------- picture and page match
  function openPicture(item) {
    dialog({
      build: function (box, d) {
        box.appendChild(h('header', null, h('h2', { text: 'Picture' }), h('p', { text: 'Where the picture of ' + item.name + ' comes from.' })));
        var body = h('div', { class: 'd-body' });
        body.appendChild(h('button', { class: 'part', onclick: function () { d.close(); openMatch(item); } }, icon('i-link'), h('div', null, h('b', { text: 'From its mod page' }), h('small', { text: item.page ? 'Linked to "' + item.page.name + '". Pick a different page, or remove the link.' : 'Search Nexus Mods and pick the page this mod came from.' }))));
        body.appendChild(h('button', { class: 'part', onclick: function () { d.close(); pickImage(item); } }, icon('i-image'), h('div', null, h('b', { text: 'A picture of your own' }), h('small', { text: 'PNG, JPG, WEBP or GIF. A wide picture (16:9) fits best.' }))));
        if (item.cover_kind === 'custom') body.appendChild(h('button', { class: 'part', onclick: function () { d.close(); run(api('/api/item/cover/clear', { item: item.id })).catch(function () {}); } }, icon('i-undo'), h('div', null, h('b', { text: 'Remove your picture' }), h('small', { text: 'Go back to the mod page picture or the drawn title card.' }))));
        box.appendChild(body);
        box.appendChild(h('footer', null, h('button', { class: 'btn plain', text: 'Close', onclick: function () { d.close(); } })));
      }
    });
  }
  function pickImage(item) {
    var input = $('#file-image');
    input.value = '';
    input.onchange = function () {
      var file = input.files[0];
      if (!file) return;
      if (file.size > 12 * 1048576) { toast('That picture is larger than 12 MB.', 'error'); return; }
      run(api('/api/item/cover?item=' + encodeURIComponent(item.id), null, file), 'Picture changed.').catch(function () {});
    };
    input.click();
  }
  // why this page is linked, in one sentence: only the user's choice or the mod's own files tie a mod to a page
  function pageReason(page) {
    if (page.match === 'user') return 'You linked this page.';
    if (page.match === 'file') return 'Linked by the checksum of the download this mod was installed from.';
    if (page.match === 'files' && page.score >= 0.999) return 'Linked because an upload on this page holds the same files as this mod.';
    if (page.match === 'files') return 'Linked because an upload on this page holds some of the same files, so you may have a different version.';
    return 'Linked to this page.';
  }
  function openMatch(item) {
    dialog({
      wide: true,
      build: function (box, d) {
        box.appendChild(h('header', null, h('h2', { text: 'Find the mod page' }), h('p', { text: 'Pick the Nexus Mods page ' + item.name + ' came from. Its picture and description are then shown here.' })));
        var body = h('div', { class: 'd-body' });
        var input = h('input', { type: 'text', value: item.custom_name || item.name, spellcheck: 'false', 'aria-label': 'Search Nexus Mods', autofocus: true });
        var list = h('ul', { class: 'results' });
        function link(ref) {
          clear(list).appendChild(h('li', { class: 'busy' }, h('div', { class: 'spin' })));
          api('/api/item/link', { item: item.id, page: ref }).then(function () { d.close(); S.extra = {}; refresh().then(function () { toast(ref ? 'Linked.' : 'Link removed. The title card is used.', 'good'); }); })
            .catch(function (err) { clear(list); toast(err.message, 'error'); });
        }
        var asked = 0;
        function search() {
          var query = input.value.trim();
          if (/nexusmods\.com|^\d+$/.test(query)) { asked++; link(query); return; }
          var mine = ++asked;         // an answer to an earlier search must not replace a later one
          clear(list).appendChild(h('li', { class: 'busy' }, h('div', { class: 'spin' })));
          api('/api/item/search', { item: item.id, query: query }).then(function (r) {
            if (mine !== asked) return;
            clear(list);
            if (!r.results.length) { list.appendChild(h('li', { class: 'busy', text: 'Nothing on Nexus Mods matches "' + query + '". Try fewer words, or paste the page\'s link above.' })); return; }
            r.results.forEach(function (m) {
              var pic = h('div', { class: 'cover' });
              if (m.image && !(m.adult && !S.data.settings.show_adult_images)) pic.appendChild(h('img', { src: m.image, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }));
              list.appendChild(h('li', { class: 'result' }, pic,
                h('div', null, h('b', { text: m.name }), m.files ? h('span', { class: 'holds', text: m.files >= 0.999 ? 'Holds the same files as this mod' : 'Holds some of the same files' }) : null, h('small', { text: 'by ' + (m.author || 'unknown') + (m.version ? ', version ' + m.version : '') + (m.updated ? ', updated ' + when(Date.parse(m.updated) / 1000) : '') }), h('small', { text: plainText(m.summary) })),
                h('button', { class: 'btn small gold', text: 'Use this page', onclick: function () { link(String(m.id)); } })));
            });
          }).catch(function (err) { if (mine === asked) clear(list).appendChild(h('li', { class: 'busy', text: err.message })); });
        }
        input.addEventListener('keydown', function (e) { if (e.key === 'Enter') search(); });
        body.appendChild(h('div', { class: 'inline-search' }, input, h('button', { class: 'btn', text: 'Search', onclick: search })));
        body.appendChild(h('p', { style: 'margin:0 0 10px;color:var(--ash);font-size:13.5px', text: 'Search by name, or paste the page\'s link (nexusmods.com/witcher3/mods/1234) or just its number.' }));
        body.appendChild(list);
        box.appendChild(body);
        box.appendChild(h('footer', null,
          item.page ? h('button', { class: 'btn plain', text: 'Remove the link', onclick: function () { link(''); } }) : null,
          h('span', { class: 'grow' }),
          h('button', { class: 'btn plain', text: 'Close', onclick: function () { d.close(); } })));
        if (S.data.settings.online) search();
        else list.appendChild(h('li', { class: 'busy', text: 'Looking up mod pages is switched off in Settings.' }));
      }
    });
  }

  // ---------------------------------------------------------------------- install
  var installQueue = [];
  function openInstall(path, thenRemove) {
    var plan = null, d = null, box = null, state = 'choose', committed = false;

    function body(nodes, foot) {
      clear(box);
      nodes.forEach(function (n) { if (n) box.appendChild(n); });
      if (foot) box.appendChild(foot);
    }
    function busy(text) {
      state = 'busy'; S.progress = '';
      body([h('div', { class: 'busy' }, h('div', { class: 'spin' }), h('p', { id: 'progress-text', text: text, style: 'margin:0' }))]);
    }
    function fail(err) { toast(err.message, 'error'); choose(); }
    function analyze(p) {
      busy('Looking into ' + p.replace(/^.*[\\/]/, ''));
      api('/api/install/analyze', { path: p }).then(function (pl) { plan = pl; showPlan(); }).catch(fail);
    }
    function upload(file) {
      busy('Reading ' + file.name);
      api('/api/upload?name=' + encodeURIComponent(file.name), null, file).then(function (r) { analyze(r.path); }).catch(fail);
    }
    function choose() {
      state = 'choose';
      var input = h('input', { type: 'text', placeholder: 'C:\\Users\\you\\Downloads\\Some Mod-1234-1-0.zip', spellcheck: 'false', 'aria-label': 'Path of a download or folder' });
      function go() { if (input.value.trim()) analyze(input.value.trim()); }
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
      var zone = h('button', { class: 'dropzone', onclick: function () {
        api('/api/pick', { kind: 'archive', title: 'Choose a mod download' }).then(function (r) {
          if (!r.supported) { var f = $('#file-archive'); f.value = ''; f.onchange = function () { takeFiles(f.files); }; f.click(); return; }
          if (r.paths.length) { installQueue = r.paths.slice(1).map(function (p) { return { path: p }; }); analyze(r.paths[0]); }
        }).catch(fail);
      } }, icon('i-plus'), h('b', { text: 'Choose a download' }), h('span', { text: 'A .zip, .7z or .rar file as it came from Nexus Mods. You can also drop files anywhere on this window.' }));
      body([
        h('header', null, h('h2', { text: 'Install a mod' }), h('p', { text: 'The manager looks inside the download first and shows what it would install. Nothing changes until you confirm.' })),
        h('div', { class: 'd-body' }, zone,
          h('div', { class: 'or', text: 'or' }),
          h('div', { class: 'field', style: 'margin:0' }, h('label', { text: 'Paste the path of a download or an unpacked folder' }),
            h('div', { class: 'path' }, input, h('button', { class: 'btn', text: 'Look inside', onclick: go }),
              h('button', { class: 'btn', title: 'Choose an unpacked folder', onclick: function () { api('/api/pick', { kind: 'folder', title: 'Choose the unpacked mod folder' }).then(function (r) { if (r.supported && r.paths.length) analyze(r.paths[0]); else if (!r.supported) toast('Type or paste the folder\'s path instead.'); }).catch(fail); } }, icon('i-folder'))))),
        h('footer', null, h('button', { class: 'btn plain', text: 'Close', onclick: function () { d.close(); } }))
      ]);
      input.focus();
    }
    function takeFiles(files) {
      var list = Array.prototype.slice.call(files || []).filter(function (f) { return /\.(zip|7z|rar)$/i.test(f.name); });
      if (!list.length) { toast('Only .zip, .7z and .rar files can be installed this way.', 'error'); return; }
      installQueue = list.slice(1).map(function (f) { return { file: f }; });
      upload(list[0]);
    }
    function showPlan() {
      state = 'plan';
      var chosen = {};
      plan.components.forEach(function (c) { chosen[c.key] = c.selected; });
      var opts = { bindings: plan.bindings_count > 0, priorities: plan.priorities.length > 0 };
      var list = h('div');
      var installBtn = h('button', { class: 'btn gold', onclick: commit }, icon('i-check'), 'Install');
      function draw() {
        clear(list);
        plan.components.forEach(function (c) {
          var on = !!chosen[c.key];
          var kind = { mod: 'Mod folder', dlc: 'DLC folder', menu: 'Settings page', bin: 'Extra files' }[c.kind];
          var where = c.kind === 'mod' ? 'Mods\\' + c.name : c.kind === 'dlc' ? 'dlc\\' + c.name : c.kind === 'menu' ? 'Options > Mods (' + c.name + ')' : (c.entries || []).slice(0, 3).join(', ') + ((c.entries || []).length > 3 ? ' ...' : '');
          var sub = kind + ', ' + fmtSize(c.size) + (c.rel && c.kind !== 'bin' ? '   from ' + c.rel.replace(/\//g, '\\') : '');
          var tags = h('div', { class: 'tags' });
          if (c.exists) tags.appendChild(h('span', { class: 'flag warn', text: 'Replaces installed', title: 'The version installed now is moved to the trash, so you can go back.' }));
          if (c.optional) tags.appendChild(h('span', { class: 'flag', text: 'Optional' }));
          if (c.renamed_from && c.renamed_from.charAt(0) !== '(') tags.appendChild(h('span', { class: 'flag', text: 'Renamed', title: 'Was "' + c.renamed_from + '". The game only loads folders that start with "mod".' }));
          var row = h('button', { class: 'part', 'aria-pressed': on ? 'true' : 'false', onclick: function () {
            if (c.variant) { plan.components.forEach(function (o) { if (o.variant === c.variant) chosen[o.key] = false; }); chosen[c.key] = true; }
            else chosen[c.key] = !on;
            draw();
          } }, h('span', { class: 'tog' + (c.variant ? ' radio' : '') + (on ? ' on' : '') }, icon('i-check')), h('div', { style: 'min-width:0' }, h('b', { text: c.kind === 'bin' ? c.name + ' (' + c.files + ')' : c.name }), h('small', { text: sub }), c.kind !== 'mod' && c.kind !== 'dlc' ? h('small', { text: where }) : null), tags);
          list.appendChild(row);
        });
        if (plan.bindings_count) list.appendChild(h('button', { class: 'part', onclick: function () { opts.bindings = !opts.bindings; draw(); } }, h('span', { class: 'tog' + (opts.bindings ? ' on' : '') }, icon('i-check')), h('div', null, h('b', { text: 'Add its ' + plural(plan.bindings_count, 'key binding') }), h('small', { text: 'Added to input.settings in your Documents folder. Keys you already set are never changed.' }))));
        if (plan.priorities.length) list.appendChild(h('button', { class: 'part', onclick: function () { opts.priorities = !opts.priorities; draw(); } }, h('span', { class: 'tog' + (opts.priorities ? ' on' : '') }, icon('i-check')), h('div', null, h('b', { text: 'Use the load-order priority the mod asks for' }), h('small', { text: plan.priorities.map(function (p) { return p[0] + ': ' + p[1]; }).join(', ') }))));
        var any = plan.components.some(function (c) { return chosen[c.key]; });
        installBtn.disabled = !any;
      }
      function commit() {
        var selected = plan.components.filter(function (c) { return chosen[c.key]; }).map(function (c) { return c.key; });
        busy('Installing ' + plan.label);
        api('/api/install/commit', { plan: plan.id, selected: selected, bindings: opts.bindings, priorities: opts.priorities, then_remove: !!thenRemove })
          .then(function (summary) {
            committed = true;
            var name = plan.label;
            S.extra = {};
            refresh().then(function () {
              var parts = [];
              if (summary.replaced.length) parts.push('the old version is in the trash');
              if (summary.bindings && summary.bindings.added) parts.push(plural(summary.bindings.added, 'key') + ' added');
              toast(name + ' is installed' + (parts.length ? ' (' + parts.join(', ') + ').' : '.'), 'good');
              if (installQueue.length) { var next = installQueue.shift(); plan = null; committed = false; if (next.file) upload(next.file); else analyze(next.path); }
              else { d.close(); if (itemById(summary.item)) { S.tab = 'mods'; select(summary.item); } }
            });
          }).catch(function (err) { toast(err.message, 'error'); refresh(); showPlan(); });
      }
      draw();
      var hasVariants = plan.components.some(function (c) { return c.variant; });
      body([
        h('header', null, h('h2', { text: plan.label + (plan.version ? '  ' + plan.version : '') }),
          h('p', { text: hasVariants ? 'This download offers the same mod in more than one version. Pick the one you want.' : 'This is what the download holds. Untick what you do not want.' })),
        h('div', { class: 'd-body' }, list,
          plan.notes.length ? h('ul', { class: 'plan-notes' }, plan.notes.map(function (n) { return h('li', { text: n }); })) : null,
          plan.readme ? h('details', { class: 'more' }, h('summary', { text: 'Read the mod\'s readme' }), h('pre', { class: 'readme', text: plan.readme })) : null),
        h('footer', null, h('span', { class: 'grow', text: installQueue.length ? plural(installQueue.length, 'more download') + ' waiting' : '' }),
          h('button', { class: 'btn plain', text: 'Cancel', onclick: function () { d.close(); } }), installBtn)
      ]);
    }

    d = dialog({
      wide: true,
      onclose: function () {
        if (plan && !committed) api('/api/install/cancel', { plan: plan.id }).catch(function () {});
        installQueue = [];
        currentInstall = null;
      },
      build: function (b, api_) { box = b; d = api_; }
    });
    currentInstall = { takeFiles: takeFiles, state: function () { return state; } };
    if (path && typeof path === 'object') takeFiles(path); else if (path) analyze(path); else choose();
  }
  var currentInstall = null;

  // ------------------------------------------------------------------- load order
  function orderRows() { return S.data.order.filter(function (o) { return !o.modio; }); }
  function orderChanged() {
    if (!S.orderDraft) return false;
    var now = orderRows().map(function (o) { return o.name; });
    return now.join('\n') !== S.orderDraft.join('\n');
  }
  function renderOrder(view) {
    var d = S.data, old = $('.page', view), top = old ? old.scrollTop : 0;
    clear(view);
    var rows = orderRows(), byName = {};
    rows.forEach(function (o) { byName[o.name] = o; });
    if (!S.orderDraft || S.orderDraft.length !== rows.length || S.orderDraft.some(function (n) { return !byName[n]; })) S.orderDraft = rows.map(function (o) { return o.name; });
    var changed = orderChanged();
    var page = h('div', { class: 'page' }), inner = h('div', { class: 'page-in' });
    inner.appendChild(h('h1', { text: 'Load order' }));
    inner.appendChild(h('p', { class: 'lede', text: 'When two mods change the same game file, the game uses the one higher on this list. Drag a mod to where it should be, then apply. Mods that do not clash can sit anywhere.' }));
    var hasPriorities = rows.some(function (o) { return o.priority != null; });
    inner.appendChild(h('div', { class: 'lo-tools' },
      h('span', { class: 'grow', text: changed ? 'You changed the order. Apply it to write it to mods.settings.' : '' }),
      changed ? h('button', { class: 'btn plain', text: 'Undo changes', onclick: function () { S.orderDraft = null; renderView(); } }) : null,
      !changed && hasPriorities ? h('button', { class: 'btn', text: 'Back to order by name', title: 'Remove every priority from mods.settings', onclick: function () {
        confirmBox('Go back to ordering by name?', 'Every priority is removed from mods.settings. The game then loads mods in alphabetical order of their folder names. A copy of the file is kept in the manager\'s backups.', 'Remove priorities', true)
          .then(function (yes) { if (yes) { S.orderDraft = null; run(api('/api/order', { clear: true }), 'Priorities removed.').catch(function () {}); } });
      } }) : null,
      h('button', { class: 'btn gold', disabled: !changed, onclick: function () {
        var names = S.orderDraft.slice();
        S.orderDraft = null;
        run(api('/api/order', { names: names }), 'Load order applied.').catch(function () {});
      } }, icon('i-check'), 'Apply order')));

    var modio = d.order.filter(function (o) { return o.modio; });
    if (modio.length) {
      inner.appendChild(h('div', { class: 'lo-group' }, icon('i-lock'), "From the game's Mods menu. The game always loads these first, in the order set there."));
      modio.forEach(function (o) {
        inner.appendChild(h('div', { class: 'lo-row locked' + (o.enabled ? '' : ' off') }, h('span', { class: 'grip' }), h('span', { class: 'rank', text: o.enabled ? String(o.order) : '' }), h('span'),
          h('div', { class: 'lo-name' }, h('b', { text: o.title }), h('small', { text: o.name })), h('span', { class: 'lo-prio', text: o.enabled ? 'Fixed' : 'Off' }), h('span')));
      });
      inner.appendChild(h('div', { class: 'lo-group', text: 'Your mods' }));
    }
    var offset = modio.filter(function (o) { return o.enabled; }).length, rank = offset;
    var original = rows.map(function (o) { return o.name; });
    var list = h('div', { id: 'lo-list' });
    S.orderDraft.forEach(function (name, index) {
      var o = byName[name], item = o.item ? itemById(o.item) : null;
      var loads = o.enabled;
      if (loads) rank++;
      var row = h('div', { class: 'lo-row' + (loads ? '' : ' off') + (original[index] !== name ? ' moved' : ''), draggable: 'true', tabindex: '0', dataset: { name: name } },
        h('span', { class: 'grip', title: 'Drag to move' }, icon('i-grip')),
        h('span', { class: 'rank', text: loads ? String(rank) : '' }),
        item ? toggleBox(item) : h('span'),
        h('div', { class: 'lo-name' }, h('b', { text: o.title }), h('small', { text: o.disk + (o.valid ? '' : '   name does not start with "mod": the game skips it') })),
        h('span', { class: 'lo-prio', text: !loads ? 'Off' : changed ? '' : o.priority != null ? 'Priority ' + o.priority : 'By name' }),
        h('span', { class: 'lo-move' },
          h('button', { class: 'icon-btn', title: 'Move up', 'aria-label': 'Move ' + o.title + ' up', disabled: index === 0, onclick: function () { moveRow(index, index - 1); } }, icon('i-up')),
          h('button', { class: 'icon-btn', title: 'Move down', 'aria-label': 'Move ' + o.title + ' down', disabled: index === S.orderDraft.length - 1, onclick: function () { moveRow(index, index + 1); } }, icon('i-down'))));
      row.addEventListener('dragstart', function (e) { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', name); row.classList.add('dragging'); dragFrom = index; });
      row.addEventListener('dragend', function () { row.classList.remove('dragging'); dragFrom = null; clearOver(); });
      row.addEventListener('dragover', function (e) {
        if (dragFrom == null) return;
        e.preventDefault();
        clearOver();
        var r = row.getBoundingClientRect();
        row.classList.add(e.clientY < r.top + r.height / 2 ? 'over-top' : 'over-bottom');
      });
      row.addEventListener('drop', function (e) {
        if (dragFrom == null) return;
        e.preventDefault();
        var r = row.getBoundingClientRect(), to = e.clientY < r.top + r.height / 2 ? index : index + 1;
        if (to > dragFrom) to--;
        var from = dragFrom;
        dragFrom = null;
        moveRow(from, to);
      });
      row.addEventListener('keydown', function (e) {
        if (e.altKey && e.key === 'ArrowUp' && index > 0) { e.preventDefault(); moveRow(index, index - 1, true); }
        if (e.altKey && e.key === 'ArrowDown' && index < S.orderDraft.length - 1) { e.preventDefault(); moveRow(index, index + 1, true); }
      });
      list.appendChild(row);
    });
    if (!rows.length) inner.appendChild(h('div', { class: 'empty' }, h('h2', { text: 'No mods to order' }), h('p', { text: 'Mods in the game\'s Mods folder appear here.' })));
    inner.appendChild(list);
    page.appendChild(inner);
    view.appendChild(page);
    page.scrollTop = top;
  }
  var dragFrom = null;
  function clearOver() { Array.prototype.forEach.call(document.querySelectorAll('.over-top,.over-bottom'), function (el) { el.classList.remove('over-top', 'over-bottom'); }); }
  function moveRow(from, to, keepFocus) {
    if (to < 0 || to >= S.orderDraft.length || from === to) return;
    var name = S.orderDraft.splice(from, 1)[0];
    S.orderDraft.splice(to, 0, name);
    renderView();
    if (keepFocus) { var row = document.querySelector('.lo-row[data-name="' + (window.CSS && CSS.escape ? CSS.escape(name) : name) + '"]'); if (row) row.focus(); }
  }

  // ------------------------------------------------------------------------ health
  function renderHealth(view) {
    var d = S.data, old = $('.page', view), top = old ? old.scrollTop : 0;
    clear(view);
    var page = h('div', { class: 'page' }), inner = h('div', { class: 'page-in' });
    var shown = d.findings.filter(function (f) { return !f.dismissed; }), hidden = d.findings.filter(function (f) { return f.dismissed; });
    inner.appendChild(h('h1', { text: 'Health' }));
    inner.appendChild(h('p', { class: 'lede', text: 'What would keep your mods from loading or working together on this version of the game, found by reading the files. The game itself is never started for this.' }));
    inner.appendChild(h('div', { class: 'tally' },
      h('div', { class: 'e' }, h('b', { text: String(d.summary.errors) }), d.summary.errors === 1 ? 'Problem' : 'Problems'),
      h('div', { class: 'w' }, h('b', { text: String(d.summary.warnings) }), d.summary.warnings === 1 ? 'Warning' : 'Warnings'),
      h('div', null, h('b', { text: String(d.summary.notes) }), d.summary.notes === 1 ? 'Note' : 'Notes')));
    var open = shown.filter(function (f) { return f.severity !== 'info'; });
    if (open.length) {
      inner.appendChild(h('div', { class: 'solve-bar' },
        h('button', { class: 'btn gold', id: 'solve-all', onclick: solveAll }, icon('i-check'), 'Solve all'),
        h('button', { class: 'btn', onclick: reportForClaude }, icon('i-copy'), 'Report for Claude'),
        h('p', { text: 'Every entry has a recommended solution that cannot break the game. Solve applies it; Solve all applies those that need no choice from you.' })));
    }
    if (!shown.length) inner.appendChild(h('div', { class: 'all-clear' }, icon('i-check'), h('h2', { text: 'Nothing known to break' }), h('p', { text: 'No conflict, missing part or wrong setting was found in ' + plural(d.summary.total, 'mod') + ' on ' + gameName() + '.' })));
    function draw(f) {
      var el = h('div', { class: 'finding ' + f.severity + (f.dismissed ? ' dismissed' : '') }, icon(f.severity === 'error' ? 'i-error' : f.severity === 'warning' ? 'i-warn' : 'i-info'));
      var body = h('div', null, h('div', { class: 'cat', text: f.category }), h('h2', { text: f.title }), h('p', { text: f.detail }));
      if (f.items.length) {
        var ul = h('ul');
        f.items.slice(0, 6).forEach(function (i) { ul.appendChild(h('li', { text: i })); });
        body.appendChild(ul);
        if (f.items.length > 6) {
          var rest = h('ul', { style: 'margin-top:0' });
          f.items.slice(6).forEach(function (i) { rest.appendChild(h('li', { text: i })); });
          body.appendChild(h('details', { class: 'more' }, h('summary', { text: 'Show ' + (f.items.length - 6) + ' more' }), rest));
        }
      }
      if (f.advice) body.appendChild(h('p', { class: 'advice', text: f.advice }));
      var row = h('div', { class: 'f-row' });
      if (f.fix && !f.dismissed) {
        var note = f.severity === 'info' && f.fix.kind === 'ack';
        if (!note) body.appendChild(h('p', { class: 'solution' }, h('b', { text: f.fix.kind === 'guide' ? 'Solution, with a step for you: ' : 'Solution: ' }), f.fix.explain || f.fix.label));
        row.appendChild(h('button', { class: 'btn small gold solve', onclick: function () { doFix(f); } }, note ? 'Got it' : 'Solve'));
        if (f.alt) row.appendChild(h('button', { class: 'btn small', text: f.alt.label, title: f.alt.explain, onclick: function () { doFix(f, true); } }));
      }
      if (f.link) row.appendChild(h('button', { class: 'btn small', onclick: function () { open('url', { url: f.link }); } }, icon('i-link'), 'Open the page'));
      f.mods.forEach(function (id) {
        var item = itemById(id);
        if (item) row.appendChild(h('button', { class: 'modlink', text: item.name, title: 'Show this mod', onclick: function () { S.tab = 'mods'; S.filter = 'all'; S.query = ''; select(id); } }));
      });
      if (f.key !== 'switch_off' && f.key !== 'not_writable') row.appendChild(h('button', { class: 'btn plain small', style: 'margin-left:auto', text: f.dismissed ? 'Show again' : 'Hide', title: f.dismissed ? '' : 'Stop showing this until it changes', onclick: function () { api('/api/dismiss', { key: f.key, on: !f.dismissed }).then(refresh); } }));
      body.appendChild(row);
      el.appendChild(body);
      return el;
    }
    shown.forEach(function (f) { inner.appendChild(draw(f)); });
    if (hidden.length) {
      inner.appendChild(h('button', { class: 'btn plain', style: 'margin-top:8px', text: S.showHidden ? 'Hide the hidden ones again' : 'Show ' + plural(hidden.length, 'hidden item'), onclick: function () { S.showHidden = !S.showHidden; renderView(); } }));
      if (S.showHidden) hidden.forEach(function (f) { inner.appendChild(draw(f)); });
    }
    page.appendChild(inner);
    view.appendChild(page);
    page.scrollTop = top;
  }

  // ----------------------------------------------------------------------- crashes
  function crashTitle(L) {
    var where = L.where === 'addon' ? ' inside ' + L.where_name : L.where === 'driver' ? ' inside the graphics driver' : '';
    if (L.phase === 'start') return 'The game crashed while starting' + where;
    if (L.phase === 'play') return 'The game crashed in play' + where;
    return 'The game crashed' + where;
  }
  function showMod(id) { S.tab = 'mods'; S.filter = 'all'; S.query = ''; select(id); }
  function renderCrash(view) {
    var d = S.data, c = d.crash || {}, old = $('.page', view), top = old ? old.scrollTop : 0;
    clear(view);
    var page = h('div', { class: 'page' }), inner = h('div', { class: 'page-in' });
    inner.appendChild(h('h1', { text: 'Crashes' }));
    inner.appendChild(h('p', { class: 'lede', text: 'What the game\'s crashes left behind, what changed since the game last worked, and a way to find the mod behind a crash for certain. Everything here is read from files on this PC.' }));
    var L = c.latest, H = c.hunt;

    // the latest crash
    if (L) {
      var card = h('div', { class: 'finding ' + (c.new ? 'error' : '') }, icon('i-error'));
      var body = h('div', null, h('div', { class: 'cat', text: (c.new ? 'Latest crash, ' : 'Last crash on record, ') + stamp(L.time) }), h('h2', { text: crashTitle(L) }));
      var ul = h('ul', { class: 'points' });
      c.facts.forEach(function (t) { ul.appendChild(h('li', { text: t })); });
      if (c.repeats > 1) ul.appendChild(h('li', { text: 'The same place in the program was recorded ' + c.repeats + ' times in the last ' + c.days + ' days, so it is the same crash each time.' }));
      body.appendChild(ul);
      if (L.verdict) body.appendChild(h('p', { class: 'advice', text: 'W3CrashFix\'s own verdict: ' + L.verdict }));
      var row = h('div', { class: 'f-row' });
      var named = {};
      (c.pointed || []).forEach(function (hit) {       // the record names a file of a mod: offer the obvious step
        var it = itemById(hit.id);
        if (!it || named[hit.id] || it.kind !== 'local' || it.enabled === false || (H && H.active)) return;
        named[hit.id] = true;
        row.appendChild(h('button', { class: 'btn small gold', text: 'Switch off ' + it.name, onclick: function () { setEnabled(it, false); } }));
      });
      if (!(H && H.active)) row.appendChild(h('button', { class: 'btn small' + (Object.keys(named).length ? '' : ' gold'), text: 'Find the mod that does it', onclick: function () { var el = $('#finder'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }));
      row.appendChild(h('button', { class: 'btn small', onclick: reportForClaude }, icon('i-copy'), 'Report for Claude'));
      if (c.new) row.appendChild(h('button', { class: 'btn plain small', style: 'margin-left:auto', text: 'Mark as read', onclick: function () { api('/api/crash/seen').then(refresh); } }));
      body.appendChild(row);
      card.appendChild(body);
      inner.appendChild(card);
    } else {
      inner.appendChild(h('div', { class: 'all-clear' }, icon('i-check'), h('h2', { text: 'No crash on record' }),
        h('p', { text: 'Neither a W3CrashFix report nor Windows\' own crash records show a crash of the game in the last ' + (c.days || 30) + ' days.' })));
    }
    var src = c.sources || {};
    inner.appendChild(h('p', { class: 'quiet sources' }, 'Looked at: the W3CrashFix report next to witcher3.exe (' + (src.w3crashfix ? 'found' : 'none there; W3CrashFix writes one when it is installed') + ') and Windows\' crash records (' + (src.windows ? 'read' : 'not read yet or not available') + '). ',
      h('span', { class: 'link', text: 'Look again', onclick: function () { toast('Reading the crash records.'); api('/api/crash/refresh').then(refresh).catch(function (err) { toast(err.message, 'error'); }); } })));

    function section(title, sub, id) {
      var right = h('div');
      inner.appendChild(h('section', { class: 'set', id: id || null }, h('h2', null, title, sub ? h('small', { text: sub }) : null), right));
      return right;
    }

    // what changed
    var a = section('Since it last worked', 'A crash that starts after a change usually comes from the change.');
    a.appendChild(h('p', { class: 'plainp', text: c.good_time ? 'Last known to work ' + stamp(c.good_time) + ': ' + c.good_how + '.'
      : 'The manager has not seen the game work yet. It notes the moment whenever the game runs for five minutes and closes without a crash, or a save game is written.' }));
    if (c.changes && c.changes.length) {
      var list = h('ul', { class: 'rows' });
      c.changes.forEach(function (ch) {
        list.appendChild(h('li', null,
          ch.kind === 'mod' ? h('button', { class: 'modlink', text: ch.name, title: 'Show this mod', onclick: function () { showMod(ch.id); } }) : h('b', { text: ch.name }),
          h('span', { text: (ch.kind === 'addon' ? 'add-on file, ' : '') + ch.what + ' since then' })));
      });
      a.appendChild(list);
    } else if (c.good_time) {
      a.appendChild(h('p', { class: 'quiet', text: 'Nothing was added or changed since then, as far as file dates show. An update that kept its old file dates does not show up this way; from now on the manager compares sizes too.' }));
    }
    if (c.removed && c.removed.length) a.appendChild(h('p', { class: 'quiet', text: 'Removed since then: ' + c.removed.join(', ') + '.' }));

    // what to look at first
    if (L && c.suspects && c.suspects.length) {
      var b = section('Look at these first', 'Ranked by what the crash record, the changes and the Health page say. A ranking, not a verdict.');
      var sl = h('ul', { class: 'rows' });
      c.suspects.forEach(function (sx) {
        sl.appendChild(h('li', null,
          sx.kind === 'mod' ? h('button', { class: 'modlink', text: sx.name, title: 'Show this mod', onclick: function () { showMod(sx.id); } }) : h('b', { text: sx.name }),
          h('span', { text: sx.why.join('; ') })));
      });
      b.appendChild(sl);
    }

    // the crash finder
    var f = section('Find it for certain', 'The method that always works: switch half off, start the game, repeat with the guilty half.', 'finder');
    var blocked = d.game.switches.enabled === false || d.game.switches.local === false;
    if (H && H.active) {
      var box = h('div', { class: 'hunt' });
      box.appendChild(h('h3', { text: 'Test ' + H.step + (H.left > 1 ? ', about ' + (H.left - 1) + ' more after it' : ', the last one') }));
      box.appendChild(h('p', { text: H.on + ' of ' + H.total + ' are switched on now (' + H.what + ').' + (H.candidate ? ' The suspect is ' + H.candidate + '.' : '') }));
      var ol = h('ol');
      ol.appendChild(h('li', { text: 'Start the game.' }));
      ol.appendChild(h('li', { text: 'Do what makes it crash. For a crash while starting, wait until the main menu shows.' }));
      ol.appendChild(h('li', { text: 'Close the game and say what happened.' }));
      box.appendChild(ol);
      if (H.drift) box.appendChild(h('p', { class: 'seen', text: 'In the test before this one, ' + (H.drift.count === 1 ? 'one mod that was meant to be on was off: ' : H.drift.count + ' mods that were meant to be on were off: ') + H.drift.names.join(', ') + (H.drift.count > H.drift.names.length ? ' and more' : '') + '. The game switches a mod off by itself when its scripts cannot be built while a mod it needs is off. The search carries on, and its last test, with everything on except the suspect, guards against a wrong result.' }));
      if (H.seen) box.appendChild(h('p', { class: 'seen ' + (H.seen.crashed ? 'bad' : 'ok'), text: 'The manager saw the game close after ' + (H.seen.seconds >= 120 ? Math.round(H.seen.seconds / 60) + ' minutes' : H.seen.seconds + ' seconds') + (H.seen.crashed ? ', and a new crash record appeared.' : ' and found no new crash record.') }));
      box.appendChild(h('div', { class: 'f-row' },
        h('button', { class: 'btn', disabled: d.game.running, onclick: function () { launch(true); } }, icon('i-play'), d.game.running ? 'Game is running' : 'Start the game'),
        h('button', { class: 'btn danger', id: 'hunt-crashed', disabled: d.game.running, text: 'It crashed', onclick: function () { run(api('/api/hunt/answer', { crashed: true })).catch(function () {}); } }),
        h('button', { class: 'btn gold', id: 'hunt-fine', disabled: d.game.running, text: 'It did not crash', onclick: function () { run(api('/api/hunt/answer', { crashed: false })).catch(function () {}); } }),
        h('button', { class: 'btn plain small', style: 'margin-left:auto', text: 'Stop and put everything back', onclick: function () {
          confirmBox('Stop the search?', 'Every mod and add-on file goes back to how it was before the search.', 'Stop the search', false).then(function (yes) { if (yes) run(api('/api/hunt/stop'), 'Everything is back the way it was.').catch(function () {}); });
        } })));
      box.appendChild(h('p', { class: 'quiet', text: 'While half of your mods are off the game may warn about outdated or missing mods, or a mod may complain. That is expected: only a crash counts.' }));
      f.appendChild(box);
    } else if (H && H.result) {
      var R = H.result, done = h('div', { class: 'hunt outcome ' + R.kind });
      done.appendChild(h('h3', { text: R.kind === 'found' ? 'Found: ' + R.names[0] : R.kind === 'more' ? R.names[0] + ', and something else' : R.kind === 'not_these' ? 'Not one of these' : R.kind === 'vanished' ? 'The crash did not come back' : 'Search stopped' }));
      done.appendChild(h('p', { text: R.text }));
      if (R.kind === 'not_these') done.appendChild(h('p', { class: 'quiet', text: 'What is left: mods from the game\'s own Mods menu (the manager cannot switch those; switch them off in the game), add-on files that were not part of the search, the game\'s own files (Steam: Properties, Installed Files, Verify integrity of game files), the graphics driver, or a damaged settings file. The report for Claude lists all of them.' }));
      var rr = h('div', { class: 'f-row' });
      if (R.atoms.length && R.kinds[0] === 'mod') rr.appendChild(h('button', { class: 'btn small', text: 'Show the mod', onclick: function () { showMod(R.atoms[0]); } }));
      if (R.kind === 'more') rr.appendChild(h('button', { class: 'btn small gold', text: 'Search again', onclick: function () { api('/api/hunt/clear').then(function () { return api('/api/hunt/start', {}); }).then(refresh).catch(function (err) { toast(err.message, 'error'); refresh(); }); } }));
      rr.appendChild(h('button', { class: 'btn small', onclick: reportForClaude }, icon('i-copy'), 'Report for Claude'));
      rr.appendChild(h('button', { class: 'btn small ' + (R.kind === 'more' ? '' : 'gold'), text: 'Done', onclick: function () { api('/api/hunt/clear').then(refresh); } }));
      done.appendChild(rr);
      f.appendChild(done);
    } else {
      var count = d.items.filter(function (i) { return i.kind === 'local' && i.enabled === true; }).length;
      var addOn = (c.addons || []).filter(function (x) { return x.enabled; }).length;
      var withAddons = !!d.settings.hunt_addons && addOn > 0;
      var starts = Math.ceil(Math.log(Math.max(2, count + (withAddons ? 1 : 0))) / Math.LN2) + 3;
      f.appendChild(h('p', { class: 'plainp', text: 'The manager does the switching and keeps count; you start the game and say whether it crashed. First everything is switched off, to prove the mods are the cause at all. Then half comes back, and so on. For ' + plural(count, 'mod') + (withAddons ? ' and ' + plural(addOn, 'add-on file') : '') + ' that is about ' + starts + ' starts of the game. At the end everything is put back and only the culprit stays off.' }));
      if (addOn) f.appendChild(h('button', { class: 'switch', role: 'switch', 'aria-checked': withAddons ? 'true' : 'false', onclick: function () { run(api('/api/settings', { hunt_addons: !d.settings.hunt_addons })).catch(function () {}); } },
        h('span', { class: 'tog' + (withAddons ? ' on' : '') }, icon('i-check')), h('div', null, h('b', { text: 'Also test the ' + plural(addOn, 'add-on file') + ' next to witcher3.exe' }), h('small', { text: 'ASI plug-ins, ReShade and its add-ons, and other stand-in DLLs load into the game too. While off, a file is renamed to end in .disabled; it gets its name back at the end.' }))));
      f.appendChild(h('div', { class: 'd-actions' }, h('button', { class: 'btn gold', id: 'hunt-start', disabled: d.game.running || blocked || !count, onclick: function () {
        run(api('/api/hunt/start', { addons: withAddons }), 'Everything is switched off for the first test.').catch(function () {});
      } }, icon('i-search'), 'Start the search')));
      if (blocked) f.appendChild(h('p', { class: 'quiet', text: 'Mods are switched off in the game\'s settings. Turn them on first, with the red bar at the top.' }));
      else if (d.game.running) f.appendChild(h('p', { class: 'quiet', text: 'Close the game first.' }));
    }

    // help
    var g = section('Get help', 'For a crash the files alone do not explain.');
    g.appendChild(h('p', { class: 'plainp', text: 'The report is everything on this page and the Health page, written as a request an assistant such as Claude can work from: what happened, what changed, every mod with its version and dates, every add-on file. The help package adds the files that are usually asked for next.' }));
    g.appendChild(h('div', { class: 'd-actions' },
      h('button', { class: 'btn gold', id: 'report-btn', onclick: reportForClaude }, icon('i-copy'), 'Report for Claude'),
      h('button', { class: 'btn', onclick: makePackage }, icon('i-box'), 'Make a help package'),
      h('button', { class: 'btn plain', onclick: function () { open('reports'); } }, icon('i-folder'), 'Open the reports folder')));

    // add-on files
    if (c.addons && c.addons.length) {
      var x = section('Add-on files', 'Next to witcher3.exe. They load into the game but are not mod folders, so only the search above switches them.');
      var tl = h('ul', { class: 'rows' });
      c.addons.forEach(function (ad) {
        tl.appendChild(h('li', { class: ad.enabled ? '' : 'off' }, h('b', { text: ad.name }),
          h('span', { text: (ad.kind === 'loader' ? 'loads plug-ins' : 'plug-in') + (ad.version ? ', version ' + ad.version : '') + ', changed ' + when(ad.mtime) + (ad.enabled ? '' : ', switched off') })));
      });
      x.appendChild(tl);
    }

    // history
    var past = (c.history || []).filter(function (p) { return !L || p.time !== L.time; });
    if (past.length) {
      var y = section('Earlier crashes');
      var pl = h('ul', { class: 'rows' });
      past.forEach(function (p) {
        pl.appendChild(h('li', null, h('b', { text: stamp(p.time) }),
          h('span', { text: (p.kind || 'crash') + (p.module ? ' in ' + p.module + (p.offset ? '+' + p.offset : '') : '') + (p.seconds != null ? ', ' + p.seconds + ' s after the start' : '') })));
      });
      y.appendChild(pl);
    }
    page.appendChild(inner);
    view.appendChild(page);
    page.scrollTop = top;
  }

  // ---------------------------------------------------------------------- settings
  function renderSettings(view) {
    var d = S.data, g = d.game, st = d.settings, old = $('.page', view), top = old ? old.scrollTop : 0;
    clear(view);
    var page = h('div', { class: 'page' }), inner = h('div', { class: 'page-in' });
    inner.appendChild(h('h1', { text: 'Settings' }));
    function group(title, sub) {
      var right = h('div');
      inner.appendChild(h('section', { class: 'set' }, h('h2', null, title, sub ? h('small', { text: sub }) : null), right));
      return right;
    }
    function pathField(label, value, help, onsave, pickKind, placeholder) {
      var input = h('input', { type: 'text', value: value || '', spellcheck: 'false', placeholder: placeholder || '', 'aria-label': label });
      function save() { if (input.value !== (value || '')) onsave(input.value.trim()); }
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { save(); input.blur(); } });
      input.addEventListener('blur', save);
      return h('div', { class: 'field' }, h('label', { text: label }), h('div', { class: 'path' }, input,
        pickKind ? h('button', { class: 'btn', text: 'Browse', onclick: function () {
          api('/api/pick', { kind: pickKind, title: label }).then(function (r) {
            if (!r.supported) { toast('Type or paste the path into the field instead.'); input.focus(); return; }
            if (r.paths.length) { input.value = r.paths[0]; onsave(r.paths[0]); }
          }).catch(function (err) { toast(err.message, 'error'); });
        } }) : null), help ? h('div', { class: 'help', text: help }) : null);
    }
    function switchRow(key, title, text) {
      var on = !!st[key];
      return h('button', { class: 'switch', role: 'switch', 'aria-checked': on ? 'true' : 'false', onclick: function () {
        var body = {}; body[key] = !on;
        run(api('/api/settings', body)).catch(function () {});
      } }, h('span', { class: 'tog' + (on ? ' on' : '') }, icon('i-check')), h('div', null, h('b', { text: title }), h('small', { text: text })));
    }

    var a = group('Game', 'The installation this window manages.');
    a.appendChild(pathField('Game folder', g.root, { steam: 'Steam', gog: 'GOG', epic: 'Epic Games' }[g.store] ? 'Found as a ' + { steam: 'Steam', gog: 'GOG', epic: 'Epic Games' }[g.store] + ' installation.' : 'The folder that holds bin, content and dlc.',
      function (v) { S.sel = null; run(api('/api/game', { path: v }), 'Game folder changed.').catch(function () {}); }, 'exe'));
    a.appendChild(pathField('Settings folder', st.docs, 'Where the game keeps mods.settings and input.settings. Leave empty to use Documents\\The Witcher 3 (now: ' + g.docs + ').',
      function (v) { run(api('/api/settings', { docs: v }), 'Settings folder changed.').catch(function () {}); }, 'folder', g.docs));
    a.appendChild(h('div', { class: 'd-actions', style: 'margin-top:0' },
      h('button', { class: 'btn small', onclick: function () { open('mods'); } }, icon('i-folder'), 'Mods folder'),
      h('button', { class: 'btn small', onclick: function () { open('dlc'); } }, icon('i-folder'), 'DLC folder'),
      h('button', { class: 'btn small', onclick: function () { open('menus'); } }, icon('i-folder'), 'Menu files'),
      h('button', { class: 'btn small', onclick: function () { open('docs'); } }, icon('i-folder'), 'Settings folder')));

    var b = group('Scanning', 'How the list keeps up with the game folders.');
    b.appendChild(switchRow('auto_scan', 'Watch the game folders', 'A mod you copy into Mods or dlc by hand appears in the list a few seconds later, without pressing Scan.'));
    b.appendChild(switchRow('launch_check', 'Check the mods before the game starts', 'Launch game first scans the folders and checks every mod against your game version (' + gameName() + '). Problems that would stop the game or switch mods off are shown with their solutions before anything starts.'));

    var c = group('Mod pages and pictures', 'Names, descriptions and pictures come from each mod\'s page.');
    c.appendChild(switchRow('online', 'Look mods up on Nexus Mods', 'A page is used only when an upload on it holds the mod\'s own files, or it is the page of the download you installed. Sent: folder names with the names and sizes of a few files in each, the mod\'s name and the download\'s number and checksum. No account is needed. When nothing is found, a title card is drawn instead.'));
    c.appendChild(switchRow('update_check', 'Check for newer versions of the mods once a day', 'Mods with a newer file on their Nexus Mods page are marked Update. Needs the switch above. "Check for updates" on the Mods page checks at once. Nothing is downloaded.'));
    c.appendChild(switchRow('show_adult_images', 'Show pictures of mods marked as adult', 'Off: those mods get a drawn title card.'));
    c.appendChild(h('div', { class: 'd-actions', style: 'margin-top:4px' }, h('button', { class: 'btn small', disabled: !st.online, onclick: function () { api('/api/pages/refresh').then(function () { toast('Looking every mod up again.'); refresh(); }); } }, icon('i-scan'), 'Look everything up again')));

    var e = group('Appearance');
    var sizes = h('div', { class: 'seg' });
    [['s', 'Small'], ['m', 'Medium'], ['l', 'Large']].forEach(function (o) {
      sizes.appendChild(h('button', { class: 'btn small', 'aria-pressed': st.card_size === o[0] ? 'true' : 'false', style: st.card_size === o[0] ? 'border-color:var(--gold);color:var(--gold-hi)' : '', text: o[1], onclick: function () { run(api('/api/settings', { card_size: o[0] })).catch(function () {}); } }));
    });
    e.appendChild(h('div', { class: 'field' }, h('label', { text: 'Size of the pictures in the grid' }), sizes));
    e.appendChild(h('div', { class: 'd-actions', style: 'margin-top:0' }, h('button', { class: 'btn small', onclick: function () { api('/api/shortcut').then(function () { toast('A shortcut is on your desktop.', 'good'); }).catch(function (err) { toast(err.message, 'error'); }); } }, icon('i-plus'), 'Put a shortcut on the desktop')));

    var f = group('Other programs');
    f.appendChild(pathField('Script Merger', st.script_merger, 'Opened by the Script Merger button on the Mods page and by script conflicts on the Health page. Leave empty and the manager looks for it in the game folder, Downloads, Desktop and Documents, and remembers where it found it.',
      function (v) { run(api('/api/settings', { script_merger: v })).catch(function () {}); }, 'program'));
    f.appendChild(pathField('Start the game with', st.launch_command, 'Leave empty: Steam installations start through Steam, others start witcher3.exe. Fill in only if you use your own launcher or command.',
      function (v) { run(api('/api/settings', { launch_command: v })).catch(function () {}); }, null));

    var t = group('Trash', 'Removed and replaced mods wait here until you delete them for good.');
    if (!d.trash.length) t.appendChild(h('p', { style: 'margin:0;color:var(--ash)', text: 'The trash is empty.' }));
    d.trash.forEach(function (entry) {
      var why = { removed: 'Removed', replaced: 'Replaced by a newer install', leftover: 'Left over after installing', installed: 'Download that was installed' }[entry.reason] || 'Removed';
      t.appendChild(h('div', { class: 'trash-row' }, h('div', null, h('b', { text: entry.title }), h('small', { text: why + ', ' + when(entry.time) + ', ' + fmtSize(entry.size) + ', ' + plural(entry.parts.length, 'part') })),
        h('button', { class: 'btn small', onclick: function () { run(api('/api/trash/restore', { id: entry.id }), function (r) { return (r.title || 'It') + ' is back.'; }).catch(function () {}); } }, icon('i-undo'), 'Put back'),
        h('button', { class: 'btn small danger', onclick: function () {
          confirmBox('Delete ' + entry.title + ' for good?', 'This cannot be undone.', 'Delete', true).then(function (yes) { if (yes) run(api('/api/trash/purge', { id: entry.id }), 'Deleted.').catch(function () {}); });
        } }, icon('i-trash'), 'Delete')));
    });
    if (d.trash.length > 1) t.appendChild(h('div', { class: 'd-actions' }, h('button', { class: 'btn small danger', text: 'Empty the trash', onclick: function () {
      confirmBox('Empty the trash?', plural(d.trash.length, 'item') + ' will be deleted for good. This cannot be undone.', 'Empty the trash', true).then(function (yes) { if (yes) run(api('/api/trash/purge', {}), 'The trash is empty.').catch(function () {}); });
    } })));

    var z = group('About');
    z.appendChild(h('div', { class: 'about' },
      h('p', { text: d.app.name + ' ' + d.app.version + '. An unofficial tool for The Witcher 3: Wild Hunt, not made or endorsed by CD PROJEKT RED.' }),
      h('p', { text: 'Before the manager writes to mods.settings, input.settings or dx12user.settings it keeps a dated copy in its data folder. Nothing it removes is deleted; it goes to the trash above.' }),
      h('p', { text: 'Mod pages and pictures: Nexus Mods and mod.io. Type: Barlow by Jeremy Tribby (SIL Open Font License). Unpacking: 7-Zip by Igor Pavlov (GNU LGPL, with the unRAR restriction).' }),
      h('div', { class: 'd-actions', style: 'margin-top:10px' }, h('button', { class: 'btn small', onclick: function () { open('data'); } }, icon('i-folder'), 'Open the data folder (backups, log)'))));
    page.appendChild(inner);
    view.appendChild(page);
    page.scrollTop = top;
  }

  // ------------------------------------------------------------------- first start
  function renderWelcome() {
    var d = S.data, root = clear($('#welcome'));
    var input = h('input', { type: 'text', spellcheck: 'false', placeholder: 'D:\\SteamLibrary\\steamapps\\common\\The Witcher 3', 'aria-label': 'Game folder' });
    function use(path) { if (!path) return; api('/api/game', { path: path }).then(refresh).catch(function (err) { toast(err.message, 'error'); }); }
    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') use(input.value.trim()); });
    var found = h('div', { class: 'found' });
    (d.candidates || []).forEach(function (p) { found.appendChild(h('button', { class: 'btn', onclick: function () { use(p); } }, icon('i-folder'), p)); });
    root.appendChild(h('div', { class: 'welcome' },
      (function () { var e = $('.emblem').cloneNode(true); return e; })(),
      h('h1', null, 'Mod Manager', h('span', { text: 'Remastered' })),
      h('p', { text: (d.candidates || []).length ? 'More than one installation of The Witcher 3 was found. Choose the one to manage.' : 'The game was not found in the usual Steam, GOG and Epic places. Show the manager where The Witcher 3 is installed.' }),
      found,
      h('div', { class: 'field' }, h('label', { text: 'Game folder, or the witcher3.exe inside it' }), h('div', { class: 'path' }, input,
        h('button', { class: 'btn', text: 'Browse', onclick: function () { api('/api/pick', { kind: 'exe', title: 'Choose witcher3.exe (in bin\\x64_dx12)' }).then(function (r) { if (r.supported && r.paths.length) use(r.paths[0]); else if (!r.supported) input.focus(); }); } }),
        h('button', { class: 'btn gold', text: 'Use this folder', onclick: function () { use(input.value.trim()); } })))));
  }

  // ---------------------------------------------------------------------- keyboard
  function moveSelection(dx, dy) {
    var nodes = Array.prototype.slice.call(document.querySelectorAll('#grid .card, #grid .row'));
    if (!nodes.length) return;
    var index = -1;
    nodes.forEach(function (n, i) { if (n.dataset.id === S.sel) index = i; });
    var next;
    if (index < 0) next = 0;
    else {
      var cols = 1;
      if (nodes[0].classList.contains('card')) {
        var top0 = nodes[0].offsetTop;
        cols = 0;
        while (cols < nodes.length && nodes[cols].offsetTop === top0) cols++;
      }
      next = index + dx + dy * cols;
      if (next < 0 || next >= nodes.length) { if (dy && next >= nodes.length && index < nodes.length - 1) next = nodes.length - 1; else return; }
    }
    var id = nodes[next].dataset.id;
    select(id);
    var el = document.querySelector('#grid [data-id="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]');
    if (el) { el.scrollIntoView({ block: 'nearest' }); el.focus({ preventScroll: true }); }
  }
  document.addEventListener('keydown', function (e) {
    if (!S.data || !S.data.game) return;
    var typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
    if (e.key === 'F5' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'r')) { e.preventDefault(); scan(); return; }
    if ($('#modal-root').children.length) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); if (S.tab !== 'mods') setTab('mods'); var q = $('#q'); if (q) { q.focus(); q.select(); } return; }
    if (typing) { if (e.key === 'Escape') { e.target.blur(); if (e.target.id === 'q' && S.query) { S.query = ''; renderView(); } } return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key >= '1' && e.key <= '5') { setTab(TABS[parseInt(e.key, 10) - 1][0]); return; }
    if (S.tab !== 'mods') return;
    var item = S.sel ? itemById(S.sel) : null;
    switch (e.key) {
      case 'ArrowRight': e.preventDefault(); moveSelection(1, 0); break;
      case 'ArrowLeft': e.preventDefault(); moveSelection(-1, 0); break;
      case 'ArrowDown': e.preventDefault(); moveSelection(0, 1); break;
      case 'ArrowUp': e.preventDefault(); moveSelection(0, -1); break;
      case ' ': case 'Enter':
        if (e.target.closest && e.target.closest('button') && !e.target.closest('.card, .row')) return;
        if (e.target.classList && e.target.classList.contains('tog')) return;
        e.preventDefault();
        if (!item && e.target.dataset && e.target.dataset.id) { select(e.target.dataset.id); break; }
        if (item && e.key === ' ') { if (item.kind === 'modio') toast("This mod is switched on and off in the game's Mods menu."); else setEnabled(item, item.enabled !== true); }
        break;
      case 'Delete': if (item) { e.preventDefault(); removeItem(item); } break;
      case 'Escape': if (S.sel) { S.sel = null; render(); } break;
      case 'Insert': e.preventDefault(); openInstall(); break;
      case 'v': case 'V': setView(S.data.settings.view === 'list' ? 'grid' : 'list'); break;
      default: break;
    }
  });

  // ------------------------------------------------------------------- drag and drop
  var dragDepth = 0;
  function hasFiles(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0; }
  window.addEventListener('dragenter', function (e) { if (!hasFiles(e) || !S.data || !S.data.game) return; e.preventDefault(); dragDepth++; $('#drop-veil').hidden = false; });
  window.addEventListener('dragleave', function (e) { if (!hasFiles(e)) return; dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('#drop-veil').hidden = true; });
  window.addEventListener('dragover', function (e) { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
  window.addEventListener('drop', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0; $('#drop-veil').hidden = true;
    if (!S.data || !S.data.game) return;
    var files = e.dataTransfer.files;
    if (currentInstall) { if (currentInstall.state() === 'choose') currentInstall.takeFiles(files); else toast('Finish the install that is open first.'); }
    else openInstall(files);
  });
  window.addEventListener('contextmenu', function (e) { if (!/^(INPUT|TEXTAREA)$/.test(e.target.tagName) && !window.getSelection().toString()) e.preventDefault(); });

  // -------------------------------------------------------------------------- start
  Cards.backdrop($('#backdrop'));
  refresh().then(connect).catch(function (err) {
    document.body.appendChild(h('div', { class: 'veil' }, h('div', { class: 'dialog' }, h('header', null, h('h2', { text: 'The manager is not answering' })), h('div', { class: 'd-body' }, h('p', { text: err.message })))));
  });
  setInterval(function () {
    if (!(S.data && S.data.game) || document.hidden || $('#modal-root').children.length) return;
    var seq = refreshSeq;
    get('/api/state').then(function (d) {
      if (seq !== refreshSeq) return;           // something newer was drawn while this was on its way
      if (d.revision !== S.data.revision || d.online.busy !== S.data.online.busy) { S.data = d; if (S.sel && !itemById(S.sel)) S.sel = null; render(); }
    }).catch(function () {});
  }, 20000);
})();
