/*
 * Messages page (port of the legacy AngularJS MessageController).
 *
 * Security: message data comes from radio. It is only ever written with
 * textContent or as attribute values (never innerHTML), and links are
 * built with URLSearchParams.
 */
(function () {
  'use strict';

  var PM = window.PM;
  var config = JSON.parse(document.getElementById('pm-config').textContent);
  var LIMIT_COOKIE = 'messageLimit';
  var NOTIFY_COOKIE = 'notificationEnabled';

  var state = {
    messages: [],
    init: null,
    replaceText: [],
    maxId: 0,
    polling: false
  };

  // -- URL state ------------------------------------------------------------

  function filters() {
    var params = new URLSearchParams(window.location.search);
    var out = {};
    ['q', 'agency', 'address', 'alias'].forEach(function (key) {
      var value = params.get(key);
      if (value) { out[key] = value; }
    });
    return out;
  }

  function currentPage() {
    var params = new URLSearchParams(window.location.search);
    var page = parseInt(params.get('page'), 10);
    if (!page) {
      // Legacy route /:page
      var match = window.location.pathname.match(/^\/(\d+)\/?$/);
      page = match ? parseInt(match[1], 10) : 1;
    }
    return page > 0 ? page : 1;
  }

  function hasFilter(f) {
    return Boolean(f.q || f.agency || f.address || f.alias);
  }

  function apiUrl(f, page, sinceId) {
    var params = new URLSearchParams();
    Object.keys(f).forEach(function (key) { params.set(key, f[key]); });
    params.set('page', String(page));
    params.set('limit', PM.getCookie(LIMIT_COOKIE) || '');
    if (sinceId) { params.set('since_id', String(sinceId)); }
    var base = hasFilter(f) ? '/api/messageSearch' : '/api/messages';
    return base + '?' + params.toString();
  }

  function pageUrl(f, page) {
    var params = new URLSearchParams();
    ['q', 'address', 'agency', 'alias'].forEach(function (key) {
      if (f[key]) { params.set(key, f[key]); }
    });
    if (page > 1) { params.set('page', String(page)); }
    var query = params.toString();
    return query ? '/?' + query : '/';
  }

  // -- formatting -----------------------------------------------------------

  function pad(n) { return n < 10 ? '0' + n : String(n); }

  function formatDate(stamp) {
    if (stamp === null || stamp === undefined) { return ['', '']; }
    var d = new Date(stamp * 1000);
    return [d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' +
            pad(d.getDate()), pad(d.getHours()) + ':' + pad(d.getMinutes())];
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = text; }
    return node;
  }

  // -- highlight / replace (legacy angular-textreplace) ----------------------

  function safeRegExp(source, flags) {
    try { return new RegExp(source, flags); } catch (err) { return null; }
  }

  function findRule(text) {
    for (var i = 0; i < state.replaceText.length; i++) {
      var rx = safeRegExp(state.replaceText[i].match, 'gi');
      if (rx && text.search(rx) > -1) { return state.replaceText[i]; }
    }
    return null;
  }

  function renderMessageText(container, text) {
    var rules = state.replaceText.filter(function (r) {
      return r && r.match && safeRegExp(r.match, 'gmi');
    });
    if (!rules.length) {
      container.textContent = text;
      return;
    }
    var combined = safeRegExp(rules.map(function (r) {
      return String(r.match).replace(/^ | $/g, '');
    }).join('|'), 'gmi');
    if (!combined) {
      container.textContent = text;
      return;
    }
    var last = 0;
    var match;
    while ((match = combined.exec(text)) !== null) {
      if (match[0] === '') { combined.lastIndex++; continue; }
      container.appendChild(document.createTextNode(
        text.slice(last, match.index)));
      var rule = findRule(match[0]);
      var mode = rule ? rule.highlight : false;
      if (mode === 'replace') {
        var rx = safeRegExp(rule.match, '');
        container.appendChild(document.createTextNode(
          rx ? match[0].replace(rx, rule.replace || '') : match[0]));
      } else {
        var link = el('a', mode ? 'angular-highlight' : '', match[0]);
        link.href = '/?' + new URLSearchParams({q: match[0]}).toString();
        if (rule && rule.replace) { link.title = rule.replace; }
        container.appendChild(link);
      }
      last = match.index + match[0].length;
    }
    container.appendChild(document.createTextNode(text.slice(last)));
  }

  // -- popovers (legacy uib-popover, placement top, outside click) ----------

  var openPopover = null;

  function closePopover() {
    if (openPopover) {
      openPopover.parentNode.removeChild(openPopover);
      openPopover = null;
    }
  }

  function popoverLinks(kind, msg) {
    var links = [];
    function filterLink(key, value) {
      var params = {};
      params[key] = value;
      links.push(['Filter', '/?' + new URLSearchParams(params).toString(),
                  false]);
    }
    if (kind === 'source') { filterLink('address', msg.source); }
    if (kind === 'address') { filterLink('address', msg.address); }
    if (kind === 'agency') { filterLink('agency', msg.agency); }
    if (kind === 'alias' && msg.alias_id) { filterLink('alias', msg.alias_id); }
    if ((kind === 'address' || kind === 'alias') && config.isAdmin) {
      if (msg.alias_id) {
        links.push(['Edit Alias', '/admin/aliases/' +
                    encodeURIComponent(msg.alias_id), true]);
      }
      if (!msg.alias_id || msg.wildcard) {
        links.push(['Create Alias', '/admin/aliases/new?' +
                    new URLSearchParams({address: msg.address}).toString(),
                    true]);
      }
    }
    return links;
  }

  function showPopover(cell, kind, msg) {
    closePopover();
    var links = popoverLinks(kind, msg);
    if (!links.length) { return; }
    var pop = el('div', 'popover top in');
    pop.setAttribute('role', 'tooltip');
    pop.appendChild(el('div', 'arrow'));
    var content = el('div', 'popover-content');
    var inner = el('div', 'popoverCont');
    links.forEach(function (item) {
      var a = el('a', 'btn', item[0]);
      a.href = item[1];
      if (item[2]) { a.target = '_blank'; a.rel = 'noopener'; }
      inner.appendChild(a);
    });
    content.appendChild(inner);
    pop.appendChild(content);
    pop.style.display = 'block';
    document.body.appendChild(pop);
    var rect = cell.getBoundingClientRect();
    pop.style.top = (window.scrollY + rect.top - pop.offsetHeight) + 'px';
    pop.style.left = (window.scrollX + rect.left + rect.width / 2 -
                      pop.offsetWidth / 2) + 'px';
    openPopover = pop;
  }

  document.addEventListener('click', function (event) {
    if (openPopover && !openPopover.contains(event.target) &&
        !event.target.closest('.clickable-td')) {
      closePopover();
    }
  });

  function clickable(cell, kind, msg) {
    cell.classList.add('clickable-td');
    cell.addEventListener('click', function (event) {
      event.stopPropagation();
      if (openPopover && openPopover.pmCell === cell) {
        closePopover();
        return;
      }
      showPopover(cell, kind, msg);
      if (openPopover) { openPopover.pmCell = cell; }
    });
  }

  // -- table rows -----------------------------------------------------------

  function codeCell(className, text, msg, kind) {
    var td = el('td', className + ' text-center');
    td.style.backgroundColor = msg.color || 'grey';
    var span = el('span', 'small pm-code');
    span.appendChild(el('strong', '', text));
    td.appendChild(span);
    clickable(td, kind, msg);
    return td;
  }

  function iconCell(msg) {
    var td = el('td', 'shrink');
    var stack = el('span', 'fa-stack fa-fw' +
                   (config.smallIcons ? '' : ' fa-lg'));
    stack.style.color = msg.color || 'grey';
    stack.appendChild(el('i', 'fa fa-circle fa-stack-2x'));
    var icon = String(msg.icon || 'question').replace(/[^a-z0-9-]/gi, '');
    stack.appendChild(el('i', 'fa fa-' + icon + ' fa-stack-1x fa-inverse'));
    td.appendChild(stack);
    td.appendChild(document.createTextNode(' '));
    td.appendChild(el('strong', 'pm-agency', msg.agency || ''));
    if (msg.agency) { clickable(td, 'agency', msg); }
    return td;
  }

  function aliasCell(msg) {
    var td = el('td', 'shrink noMobile');
    if (config.loggedIn) {
      td.appendChild(el('span', 'pm-alias', msg.alias || 'Unknown'));
      clickable(td, 'alias', msg);
    } else {
      td.appendChild(el('span', '', msg.alias || ''));
    }
    return td;
  }

  function row(msg) {
    var when = formatDate(msg.timestamp);
    var tr = el('tr');
    tr.appendChild(el('td', 'shrink noMobile noSmall', when[0]));
    tr.appendChild(el('td', 'shrink', when[1]));
    if (config.showSource) {
      tr.appendChild(codeCell('shrink noMobile noSmall', msg.source, msg,
                              'source'));
    }
    if (config.showCapcode && msg.address !== undefined) {
      tr.appendChild(codeCell('shrink noMobile noSmall', msg.address, msg,
                              'address'));
    } else if (config.showCapcode) {
      tr.appendChild(el('td', 'shrink noMobile noSmall'));
    }
    tr.appendChild(iconCell(msg));
    tr.appendChild(aliasCell(msg));
    var td = el('td', 'expand');
    var div = el('div', 'pagerMessage');
    renderMessageText(div, String(msg.message));
    td.appendChild(div);
    tr.appendChild(td);
    return tr;
  }

  function renderRows() {
    closePopover();
    var body = document.getElementById('pm-messages');
    var fragment = document.createDocumentFragment();
    state.messages.forEach(function (msg) { fragment.appendChild(row(msg)); });
    body.textContent = '';
    body.appendChild(fragment);
  }

  // -- pagination (legacy global/pagination.ejs) -----------------------------

  function pageRange(current, count) {
    var start, end;
    if (count <= 10) {
      start = 1; end = count;
    } else if (current <= 6) {
      start = 1; end = 10;
    } else if (current + 4 >= count) {
      start = count - 9; end = count;
    } else {
      start = current - 5; end = current + 4;
    }
    var pages = [];
    for (var i = start; i <= end; i++) { pages.push(i); }
    return pages;
  }

  function pageItem(label, page, opts) {
    var li = el('li', opts.className || '');
    var target;
    if (opts.disabled) {
      li.classList.add('disabled');
      target = el('span');
    } else {
      target = el('a');
      target.href = pageUrl(filters(), page);
      target.addEventListener('click', function (event) {
        event.preventDefault();
        goToPage(page);
      });
    }
    if (opts.icon) {
      target.appendChild(el('i', 'fa ' + opts.icon +
                            (opts.xsText ? ' hidden-xs' : '')));
      if (opts.xsText) {
        target.appendChild(el('span', 'visible-xs', opts.xsText));
      }
    } else {
      target.textContent = label;
    }
    if (opts.aria) { target.setAttribute('aria-label', opts.aria); }
    li.appendChild(target);
    return li;
  }

  function renderPagination() {
    var ul = document.getElementById('pm-pagination');
    ul.textContent = '';
    var init = state.init;
    if (!init || !init.pageCount) {
      ul.classList.add('hidden');
      return;
    }
    var cur = init.currentPage + 1;
    var count = init.pageCount;
    var first = cur === 1;
    var last = cur === count;
    ul.appendChild(pageItem('', 1, {disabled: first, aria: 'First',
                                    icon: 'fa-angle-double-left'}));
    ul.appendChild(pageItem('', cur - 1, {
      disabled: first, aria: 'Previous', icon: 'fa-angle-left',
      xsText: first ? '' : String(cur - 1)}));
    pageRange(cur, count).forEach(function (page) {
      ul.appendChild(pageItem(String(page), page, {
        className: 'hidden-xs' + (page === cur ? ' active' : '')}));
    });
    ul.appendChild(pageItem(String(cur), cur, {className: 'active visible-xs'}));
    ul.appendChild(pageItem('', cur + 1, {
      disabled: last, aria: 'Next', icon: 'fa-angle-right',
      xsText: last ? '' : String(cur + 1)}));
    ul.appendChild(pageItem('', count, {disabled: last, aria: 'Last',
                                        icon: 'fa-angle-double-right'}));
    ul.classList.remove('hidden');
  }

  // -- header bits ------------------------------------------------------------

  function renderHeader() {
    var f = filters();
    var label = f.agency || f.address || f.alias || f.q || '';
    document.getElementById('pm-filter-text').textContent = label;
    document.getElementById('pm-filter').classList.toggle('hidden', !label);
    var limit = state.init && state.init.limit ? state.init.limit :
      (PM.getCookie(LIMIT_COOKIE) || '');
    document.getElementById('pm-limit-label').textContent = String(limit);
    var items = document.querySelectorAll('#pm-limit-menu li');
    for (var i = 0; i < items.length; i++) {
      var value = items[i].firstElementChild.getAttribute('data-limit');
      items[i].classList.toggle('disabled', String(limit) === value);
    }
    var input = document.getElementById('query');
    if (input && document.activeElement !== input) { input.value = f.q || ''; }
    updateSearchButtons();
    document.getElementById('pm-search-reset').classList.toggle(
      'hidden', !hasFilter(f));
    document.getElementById('pm-search-clear').classList.toggle(
      'hidden', hasFilter(f));
  }

  function updateSearchButtons() {
    var input = document.getElementById('query');
    var empty = !input || !input.value;
    ['pm-search-go', 'pm-search-clear'].forEach(function (id) {
      var button = document.getElementById(id);
      button.disabled = empty;
      button.classList.toggle('disabledLink', empty);
    });
  }

  function renderEmpty() {
    var none = state.messages.length === 0;
    var f = filters();
    document.getElementById('pm-empty').classList.toggle('hidden', !none);
    document.getElementById('pm-empty-query').classList.toggle(
      'hidden', !hasFilter(f));
    document.getElementById('pm-empty-none').classList.toggle(
      'hidden', hasFilter(f));
  }

  // -- loading ----------------------------------------------------------------

  function setLoading(on) {
    document.getElementById('pm-loading').classList.toggle('hidden', !on);
    var icon = document.querySelector('#pm-refresh i');
    icon.classList.toggle('fa-spin', on);
  }

  function getJson(url) {
    return fetch(url, {credentials: 'same-origin',
                       headers: {Accept: 'application/json'}})
      .then(function (resp) {
        if (resp.status === 401) {
          window.location.href = '/auth/login';
          throw new Error('Not signed in');
        }
        if (!resp.ok) { throw new Error('HTTP ' + resp.status); }
        return resp.json();
      });
  }

  function load(page) {
    setLoading(true);
    var f = filters();
    return getJson(apiUrl(f, page)).then(function (data) {
      state.init = data.init && data.init.limit ? data.init : null;
      state.replaceText = (data.init && data.init.replaceText) ||
        state.replaceText;
      state.messages = data.messages || [];
      state.maxId = state.messages.reduce(function (max, m) {
        return Math.max(max, m.id);
      }, state.maxId);
      renderRows();
      renderPagination();
      renderHeader();
      renderEmpty();
    }).catch(function (err) {
      if (window.console) { console.log('PagerMon: load failed', err); }
    }).then(function () { setLoading(false); });
  }

  function goToPage(page) {
    window.history.pushState({}, '', pageUrl(filters(), page));
    window.scrollTo(0, 0);
    load(page);
  }

  // -- live updates (polling replaces legacy socket.io) ----------------------

  function notify(msg) {
    if (!('Notification' in window) || !msg.agency) { return; }
    if (PM.getCookie(NOTIFY_COOKIE) === 'false') { return; }
    if (Notification.permission !== 'granted') { return; }
    try {
      new Notification('PagerMon - ' + msg.agency + ' - ' + (msg.alias || ''),
                       {body: String(msg.message),
                        icon: config.notifyIcon});
    } catch (err) { /* Some browsers allow notifications only from a SW. */ }
  }

  function poll() {
    // As legacy: live updates only on page 1.
    if (state.polling || currentPage() !== 1 || !state.maxId) { return; }
    state.polling = true;
    getJson(apiUrl(filters(), 1, state.maxId)).then(function (data) {
      var fresh = (data.messages || []).filter(function (m) {
        return m.id > state.maxId;
      });
      if (!fresh.length) { return; }
      fresh.sort(function (a, b) { return a.id - b.id; });
      fresh.forEach(function (m) {
        state.messages.unshift(m);
        state.maxId = Math.max(state.maxId, m.id);
        notify(m);
      });
      var limit = state.init ? state.init.limit : state.messages.length;
      state.messages = state.messages.slice(0, limit);
      renderRows();
      renderEmpty();
    }).catch(function () { /* Try again at the next interval. */ })
      .then(function () { state.polling = false; });
  }

  // -- controls ---------------------------------------------------------------

  function setupControls() {
    document.getElementById('pm-refresh').addEventListener('click',
      function () { load(currentPage()); });

    var limitMenu = document.getElementById('pm-limit-menu');
    limitMenu.addEventListener('click', function (event) {
      var link = event.target.closest('[data-limit]');
      if (!link) { return; }
      event.preventDefault();
      PM.closeDropdowns(null);
      if (link.parentNode.classList.contains('disabled')) { return; }
      PM.setCookie(LIMIT_COOKIE, link.getAttribute('data-limit'), 30);
      load(currentPage());
    });

    var notifyButton = document.getElementById('pm-notify');
    if ('Notification' in window) {
      notifyButton.classList.remove('hidden');
      var syncNotify = function () {
        notifyButton.classList.toggle(
          'active', PM.getCookie(NOTIFY_COOKIE) !== 'false');
      };
      syncNotify();
      notifyButton.addEventListener('click', function () {
        if (PM.getCookie(NOTIFY_COOKIE) !== 'false') {
          PM.setCookie(NOTIFY_COOKIE, 'false', 30);
        } else {
          PM.setCookie(NOTIFY_COOKIE, 'true', 30);
          Notification.requestPermission();
        }
        syncNotify();
      });
    }

    var input = document.getElementById('query');
    input.addEventListener('input', updateSearchButtons);
    document.getElementById('pm-search-clear').addEventListener('click',
      function () { input.value = ''; updateSearchButtons(); });
    document.getElementById('pm-search').addEventListener('submit',
      function (event) {
        if (!input.value) { event.preventDefault(); }
      });

    window.addEventListener('popstate', function () { load(currentPage()); });
  }

  setupControls();
  renderHeader();
  load(currentPage());
  window.setInterval(poll, Math.max(2, config.pollSeconds) * 1000);
}());
