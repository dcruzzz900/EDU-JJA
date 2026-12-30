/* Shared Profile Foundation: the SAME components draw student and staff profiles. Each page supplies its own data (already
   filtered by the server for this viewer); nothing here decides permissions. React 18, no build step. */
(function () {
  'use strict';
  var host = document.getElementById('profileApp'), boot = document.getElementById('profileData');
  if (!host || !boot || !window.React || !window.ReactDOM) return;          // the server-rendered summary stays
  var h = React.createElement, useState = React.useState, useEffect = React.useEffect;
  var data = JSON.parse(boot.textContent);

  function Text(props) { var v = props.value; return h('span', null, v === null || v === undefined || v === '' ? 'Not recorded' : String(v)); }
  function Photo(props) {
    var broken = useState(false);
    return props.src && !broken[0] ? h('img', { className: 'pf-photo', src: props.src, alt: 'Passport photograph of ' + props.name, onError: function () { broken[1](true); } })
      : h('div', { className: 'pf-photo pf-nophoto', role: 'img', 'aria-label': 'No photograph' }, (props.name || '?').charAt(0).toUpperCase());
  }
  function Status(props) { return h('span', { className: 'pf-status pf-' + (props.tone || 'ok') }, props.label); }
  function Header(p) {
    var d = p.d;
    return h('header', { className: 'pf-header' },
      h(Photo, { src: d.photo, name: d.name }),
      h('div', { className: 'pf-id' },
        h('h2', null, d.name), h(Status, d.status),
        h('dl', { className: 'pf-ids' }, d.ids.map(function (r) { return h('div', { key: r[0] }, h('dt', null, r[0]), h('dd', null, h(Text, { value: r[1] }))); }))),
      h('div', { className: 'pf-actions no-print' }, d.actions.map(function (a) {
        return h('a', { key: a.href, className: 'btn btn-sm ' + (a.primary ? 'btn-primary' : 'btn-secondary'), href: a.href }, a.label);
      })));
  }
  function Stats(p) {
    return h('div', { className: 'pf-stats' }, p.items.map(function (s) {
      return h('div', { className: 'pf-stat', key: s.label }, h('b', null, h(Text, { value: s.value })), h('span', null, s.label), s.hint ? h('small', null, s.hint) : null);
    }));
  }
  var sections = {
    info: function (s) {
      return h('dl', { className: 'pf-info' }, s.rows.map(function (r, i) { return h('div', { key: i }, h('dt', null, r[0]), h('dd', null, h(Text, { value: r[1] }))); }));
    },
    note: function (s) { return h('p', { className: 'muted' }, s.text); },
    table: function (s) {
      if (!s.rows.length) return h('p', { className: 'muted' }, s.empty);
      return h('div', { className: 'table-responsive' }, h('table', { className: 'table table-sm align-middle' },
        h('thead', null, h('tr', null, s.columns.map(function (c) { return h('th', { key: c, scope: 'col' }, c); }))),
        h('tbody', null, s.rows.map(function (row, i) { return h('tr', { key: i }, row.map(function (c, j) { return h('td', { key: j }, h(Text, { value: c })); })); }))));
    },
    timeline: function (s) {
      if (!s.items.length) return h('p', { className: 'muted' }, s.empty);
      return h('ol', { className: 'pf-timeline' }, s.items.map(function (e, i) {
        return h('li', { key: i }, h('small', null, e.when || 'Date not recorded'), h('b', null, e.title), e.detail ? h('span', null, e.detail) : null);
      }));
    },
    links: function (s) {
      return h('ul', { className: 'pf-links' }, s.items.map(function (l) { return h('li', { key: l.href }, h('a', { href: l.href }, l.label)); }));
    },
    documents: function (s) {
      var csrf = data.csrf;
      function hidden() { return h('input', { type: 'hidden', name: 'csrf_token', value: csrf }); }
      return h('div', null,
        s.items.length ? h('ul', { className: 'pf-docs' }, s.items.map(function (d) {
          return h('li', { key: d.view },
            h('div', null, h('b', null, d.name), h('small', null, d.meta)),
            h('a', { className: 'btn btn-sm btn-secondary', href: d.view, target: '_blank', rel: 'noopener' }, 'Preview'),
            h('a', { className: 'btn btn-sm btn-secondary', href: d.download }, 'Download'),
            d.remove ? h('form', { method: 'post', action: d.remove, 'data-no-hub': '1', onSubmit: function (e) { if (e.target.dataset.sure !== '1') { e.preventDefault(); e.target.dataset.sure = '1'; e.target.querySelector('button').textContent = 'Tap again to remove'; } } },
              hidden(), h('button', { className: 'btn btn-sm btn-danger', type: 'submit' }, 'Remove')) : null);
        })) : h('p', { className: 'muted' }, s.empty),
        s.upload ? h('form', { className: 'pf-upload no-print', method: 'post', action: s.upload.action, encType: 'multipart/form-data' }, hidden(),
          s.upload.categories ? h('label', null, 'Document type', h('select', { name: 'category', className: 'form-control' }, s.upload.categories.map(function (c) { return h('option', { key: c }, c); }))) : null,
          h('label', null, 'File', h('input', { type: 'file', name: 'document', required: true, accept: s.upload.accept, className: 'form-control', 'data-max-bytes': s.upload.max, 'data-size-message': 'The document must not exceed 1 MB.' })),
          h('small', { className: 'muted' }, s.upload.help),
          h('button', { className: 'btn btn-primary btn-sm', type: 'submit' }, 'Upload document')) : null);
    }
  };
  function Card(p) {
    var s = p.s;
    return h('section', { className: 'card pf-card' }, s.title ? h('h3', null, s.title) : null, sections[s.type](s));
  }
  /* A tab with its data already in the page is drawn at once; the others are fetched when first opened, page by page. */
  function Panel(p) {
    var tab = p.tab, state = useState({ sections: tab.sections || null, page: 1, pages: 1, error: '', busy: false }), s = state[0], set = state[1];
    function load(page) {
      set(function (o) { return Object.assign({}, o, { busy: true, error: '' }); });
      fetch(tab.url + '?page=' + page, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(function (r) { if (!r.ok) throw new Error(r.status === 403 ? 'You do not have permission to see this.' : 'Could not load this section.'); return r.json(); })
        .then(function (j) {
          set(function (o) {
            var next = j.sections;
            if (page > 1 && o.sections) {                       // older records are added under the newer ones
              next = o.sections.concat([]);
              j.sections.forEach(function (n) {
                if (!n.paged) return;
                var at = -1; next.forEach(function (x, i) { if (x.paged === n.paged) at = i; });
                if (at < 0) next.push(n);
                else { var m = Object.assign({}, next[at]); if (m.rows) m.rows = m.rows.concat(n.rows); if (m.items) m.items = m.items.concat(n.items); next[at] = m; }
              });
            }
            return { sections: next, page: j.page, pages: j.pages, error: '', busy: false };
          });
        })
        .catch(function (e) { set(function (o) { return Object.assign({}, o, { busy: false, error: navigator.onLine ? e.message : 'This section has not been opened on this device yet. Connect to load it.' }); }); });
    }
    useEffect(function () { if (tab.url && !s.sections) load(1); }, []);
    return h('div', { role: 'tabpanel', id: 'pf-panel-' + tab.key, 'aria-labelledby': 'pf-tab-' + tab.key, hidden: !p.active },
      s.error ? h('div', { className: 'alert alert-warning', role: 'alert' }, s.error, ' ', h('button', { type: 'button', className: 'btn btn-sm btn-secondary', onClick: function () { load(1); } }, 'Try again')) : null,
      s.busy && !s.sections ? h('p', { className: 'muted', role: 'status' }, 'Loading…') : null,
      (s.sections || []).map(function (x, i) { return h(Card, { key: i, s: x }); }),
      s.page < s.pages ? h('button', { type: 'button', className: 'btn btn-secondary btn-sm', disabled: s.busy, onClick: function () { load(s.page + 1); } }, s.busy ? 'Loading…' : 'Show older records') : null);
  }
  function Profile() {
    var keys = data.tabs.map(function (t) { return t.key; });
    function fromHash() { var k = location.hash.slice(1); return keys.indexOf(k) >= 0 ? k : keys[0]; }
    var active = useState(fromHash()), opened = useState({});
    opened[0][active[0]] = true;
    useEffect(function () { var f = function () { active[1](fromHash()); }; window.addEventListener('hashchange', f); return function () { window.removeEventListener('hashchange', f); }; }, []);
    return h('div', null, h(Header, { d: data }), h(Stats, { items: data.stats }),
      h('nav', { className: 'pf-tabs no-print', role: 'tablist' }, data.tabs.map(function (t) {
        return h('button', { key: t.key, type: 'button', role: 'tab', id: 'pf-tab-' + t.key, 'aria-controls': 'pf-panel-' + t.key, 'aria-selected': active[0] === t.key,
          onClick: function () { history.replaceState(null, '', '#' + t.key); active[1](t.key); } }, t.label);
      })),
      data.tabs.map(function (t) { return opened[0][t.key] ? h(Panel, { key: t.key, tab: t, active: active[0] === t.key }) : null; }));
  }
  ReactDOM.createRoot(host).render(h(Profile));
})();
