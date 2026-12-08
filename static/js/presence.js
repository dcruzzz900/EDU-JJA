/* Online-user monitoring, browser side (V154).
   1) heartbeat: tells the server this signed-in person is active (every data-presence-interval seconds while the tab is visible);
   2) live counts: any [data-online-widget] refreshes itself without a page reload. Everything fails silently offline. */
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

  var widget = document.querySelector('[data-online-widget]');
  if (!widget) return;
  function setText(sel, v) { var el = widget.querySelector(sel); if (el && String(el.textContent) !== String(v)) el.textContent = v; }
  function cell(tr, text, bold) { var td = document.createElement('td'); if (bold) { var b = document.createElement('b'); b.textContent = text; td.appendChild(b); } else td.textContent = text; tr.appendChild(td); }
  function render(d) {
    setText('[data-online-total]', d.total);
    setText('[data-online-timeout]', String(Math.round(d.timeout / 6) / 10).replace(/\.0$/, ''));
    if (d.scope === 'platform') {
      setText('[data-online-platform]', d.platform_admins);
      var tb = widget.querySelector('[data-online-schools]'); if (!tb) return;
      tb.textContent = '';
      d.schools.forEach(function (s) { var tr = document.createElement('tr'); cell(tr, s.name); cell(tr, s.total, true); cell(tr, s.admins); cell(tr, s.staff); cell(tr, s.students); cell(tr, s.parents); tb.appendChild(tr); });
    } else {
      setText('[data-online-admins]', d.admins); setText('[data-online-staff]', d.staff);
      setText('[data-online-students]', d.students); setText('[data-online-parents]', d.parents);
      var ul = widget.querySelector('[data-online-users]'); if (!ul) return;
      ul.textContent = '';
      if (!d.users.length) { var li0 = document.createElement('li'); li0.className = 'muted'; li0.textContent = 'No staff online.'; ul.appendChild(li0); }
      d.users.forEach(function (u) { var li = document.createElement('li'); li.appendChild(document.createTextNode(u.name + ' ')); var sm = document.createElement('small'); sm.textContent = u.group === 'admin' ? 'Admin' : 'Staff'; li.appendChild(sm); ul.appendChild(li); });
    }
  }
  function refresh() {
    if (document.hidden || navigator.onLine === false) return;
    fetch(widget.getAttribute('data-url'), { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; }).then(function (d) { if (d && d.ok) render(d); }).catch(function () {});
  }
  setInterval(refresh, Math.min(interval, 15000));
})();
