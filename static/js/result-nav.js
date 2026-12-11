/* V155: swipe left -> next student, swipe right -> previous student (touch screens), in the class's result order.
   The Previous / Next buttons work without this script. A swipe is ignored while typing, on controls, and inside anything that scrolls
   sideways (wide tables, the result sheet), so it can never fight normal scrolling or lose typed comments. */
(function () {
  'use strict';
  var nav = document.querySelector('[data-result-nav]'); if (!nav) return;
  var prev = nav.getAttribute('data-prev'), next = nav.getAttribute('data-next');
  var sx = 0, sy = 0, t0 = 0, ok = false;
  function blocked(el) {
    for (var n = el; n && n !== document.body; n = n.parentElement) {
      var tag = n.tagName; if (/^(INPUT|TEXTAREA|SELECT|BUTTON|A|LABEL)$/.test(tag) || n.isContentEditable) return true;
      if (n.scrollWidth > n.clientWidth + 4 && /(auto|scroll)/.test(getComputedStyle(n).overflowX)) return true;
    }
    return false;
  }
  function dirty() { return document.querySelector('form [data-dirty="1"], .is-dirty'); }
  document.addEventListener('touchstart', function (e) {
    if (e.touches.length !== 1) { ok = false; return; }
    var t = e.touches[0]; sx = t.clientX; sy = t.clientY; t0 = Date.now(); ok = !blocked(e.target);
  }, { passive: true });
  document.addEventListener('touchend', function (e) {
    if (!ok) return; ok = false;
    var t = e.changedTouches[0], dx = t.clientX - sx, dy = t.clientY - sy;
    if (Date.now() - t0 > 700 || Math.abs(dx) < 70 || Math.abs(dx) < Math.abs(dy) * 1.8) return;
    var go = dx < 0 ? next : prev; if (go && !dirty()) window.location.href = go;
  }, { passive: true });
})();
