/* Online-user monitoring, browser side (V154, counter added V155).
   1) heartbeat: tells the server this signed-in person is active (every data-presence-interval seconds while the tab is visible);
   2) live counts: the topbar counter [data-online-counter] (Super Admin / School Admin only) and any [data-online-widget] card refresh
      themselves without a page reload; clicking the counter lists who is online. Everything fails silently offline. */
(function () {
  'use strict';
  var body = document.body, url = body.getAttribute('data-presence-url'), csrf = body.getAttribute('data-presence-csrf');
  if (!url) return;
  var interval = Math.max(10, parseInt(body.getAttribute('data-presence-interval'), 10) || 30) * 1000;

  function beat() {
    if (document.hidden || navigator.onLine === false) return;
    try {
      fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf || '', 'Content-Type': 'application/json' }, body: '{}' })
        .catch(function () {});
    } catch (e) { /* ignore */ }
  }
  beat();
  setInterval(beat, interval);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { beat(); refresh(); } });
  window.addEventListener('online', function () { beat(); refresh(); });

  var widget = document.querySelector('[data-online-widget]'), counter = document.querySelector('[data-online-counter]');
  if (!widget && !counter) return;
  var feedUrl = (counter || widget).getAttribute('data-url'), last = null;

  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function setText(root, sel, v) { root.querySelectorAll(sel).forEach(function (n) { if (String(n.textContent) !== String(v)) n.textContent = v; }); }
  function cell(tr, text, bold) { var td = document.createElement('td'); if (bold) { var b = document.createElement('b'); b.textContent = text; td.appendChild(b); } else td.textContent = text; tr.appendChild(td); }

  /* ---- dashboard card ---- */
  function renderWidget(d) {
    if (!widget) return;
    setText(widget, '[data-online-total]', d.total);
    setText(widget, '[data-online-timeout]', String(Math.round(d.timeout / 6) / 10).replace(/\.0$/, ''));
    if (d.scope === 'platform') {
      setText(widget, '[data-online-platform]', d.platform_admins);
      var tb = widget.querySelector('[data-online-schools]'); if (!tb) return;
      tb.textContent = '';
      d.schools.forEach(function (s) { var tr = document.createElement('tr'); cell(tr, s.name); cell(tr, s.total, true); cell(tr, s.admins); cell(tr, s.staff); cell(tr, s.students); cell(tr, s.parents); tb.appendChild(tr); });
    } else {
      setText(widget, '[data-online-admins]', d.admins); setText(widget, '[data-online-staff]', d.staff);
      setText(widget, '[data-online-students]', d.students); setText(widget, '[data-online-parents]', d.parents);
      var ul = widget.querySelector('[data-online-users]'); if (!ul) return;
      ul.textContent = '';
      if (!d.users.length) ul.appendChild(el('li', 'muted', 'No staff online.'));
      d.users.forEach(function (u) { var li = el('li', '', u.name + ' '); li.appendChild(el('small', '', u.group === 'admin' ? 'Admin' : 'Staff')); ul.appendChild(li); });
    }
  }

  /* ---- topbar counter + list ---- */
  function person(list, u) { var li = el('li', 'oc-person'); li.appendChild(el('span', 'oc-name', u.name)); li.appendChild(el('small', 'oc-tag', u.group === 'admin' ? 'Admin' : 'Staff')); list.appendChild(li); }
  function extras(box, s) {
    var bits = []; if (s.students) bits.push(s.students + (s.students === 1 ? ' student' : ' students')); if (s.parents) bits.push(s.parents + (s.parents === 1 ? ' parent' : ' parents'));
    if (bits.length) box.appendChild(el('p', 'oc-extra', bits.join(' \u00b7 ')));
  }
  function renderCounter(d) {
    if (!counter) return;
    setText(counter, '[data-oc-total]', d.total);
    var btn = counter.querySelector('.oc-btn'); if (btn) btn.setAttribute('aria-label', d.total + (d.total === 1 ? ' user online' : ' users online') + '. Show who is online');
    var box = counter.querySelector('[data-oc-list]'); if (!box) return;
    box.textContent = '';
    if (d.scope === 'platform') {
      if (d.platform_admin_names && d.platform_admin_names.length) {
        box.appendChild(el('h3', 'oc-h', 'Platform (' + d.platform_admin_names.length + ')'));
        var pl = el('ul', 'oc-list'); d.platform_admin_names.forEach(function (n) { var li = el('li', 'oc-person'); li.appendChild(el('span', 'oc-name', n)); li.appendChild(el('small', 'oc-tag', 'Super Admin')); pl.appendChild(li); }); box.appendChild(pl);
      }
      var any = false;
      d.schools.forEach(function (s) {
        if (!s.total) return; any = true;
        box.appendChild(el('h3', 'oc-h', s.name + ' (' + s.total + ')'));
        var ul = el('ul', 'oc-list'); s.users.forEach(function (u) { person(ul, u); }); if (s.users.length) box.appendChild(ul); extras(box, s);
      });
      if (!any && !(d.platform_admin_names && d.platform_admin_names.length)) box.appendChild(el('p', 'oc-empty', 'Nobody is online right now.'));
    } else {
      if (d.users.length) { var l2 = el('ul', 'oc-list'); d.users.forEach(function (u) { person(l2, u); }); box.appendChild(l2); }
      else box.appendChild(el('p', 'oc-empty', 'No staff online.'));
      extras(box, d);
    }
  }

  function render(d) { last = d; renderWidget(d); renderCounter(d); }
  function refresh() {
    if (document.hidden || navigator.onLine === false) return;
    fetch(feedUrl, { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; }).then(function (d) { if (d && d.ok) render(d); }).catch(function () {});
  }
  refresh();
  setInterval(refresh, Math.min(interval, 15000));

  /* ---- open / close the list ---- */
  if (counter) {
    var btn = counter.querySelector('.oc-btn'), panel = counter.querySelector('.oc-panel');
    function setOpen(open) {
      panel.hidden = !open; btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) { if (last) renderCounter(last); refresh(); var c = panel.querySelector('.oc-close'); if (c) c.focus(); } else if (document.activeElement && panel.contains(document.activeElement)) btn.focus();
    }
    btn.addEventListener('click', function (e) { e.stopPropagation(); setOpen(panel.hidden); });
    counter.querySelector('.oc-close').addEventListener('click', function () { setOpen(false); });
    document.addEventListener('click', function (e) { if (!panel.hidden && !counter.contains(e.target)) setOpen(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !panel.hidden) setOpen(false); });
  }
})();
