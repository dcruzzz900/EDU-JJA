/* School Analytics charts as real text and bars: no chart library and nothing to download from another server, so they
   draw on weak connections and offline. Names wrap, values are printed, sizes follow A-/A+, colours follow the theme.
   Keeps the same entry points the term / class filter already calls. */
(function () {
  "use strict";
  var COLOURS = { Boys: "#2563eb", Girls: "#db2777", Total: "#b45309" }, PALETTE = ["#1d4ed8", "#047857", "#b45309", "#be185d"];
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function num(v) { return typeof v === "number" && isFinite(v) ? v : null; }
  function show(value, unit) { return value === null ? "No data" : (Math.round(value * 10) / 10).toLocaleString() + unit; }

  /* spec: {labels, datasets:[{label, data}], percent: true for 0-100 values, shares: true to add each row's share} */
  function draw(canvas, spec) {
    if (!canvas) return;
    var host = canvas.nextElementSibling && canvas.nextElementSibling.classList.contains("hb") ? canvas.nextElementSibling : null;
    if (!host) { host = el("div", "hb"); canvas.parentNode.insertBefore(host, canvas.nextSibling); }
    canvas.hidden = true;
    host.textContent = "";
    var sets = spec.datasets, all = [], total = 0;
    sets.forEach(function (d) { d.data.forEach(function (v) { if (num(v) !== null) { all.push(v); total += v; } }); });
    var max = spec.percent ? 100 : Math.max.apply(null, all.concat([1])), unit = spec.percent ? "%" : "";
    if (sets.length > 1) {
      var legend = host.appendChild(el("div", "hb-legend"));
      sets.forEach(function (d, i) { var item = legend.appendChild(el("span")); item.appendChild(el("i")).style.background = COLOURS[d.label] || PALETTE[i % 4]; item.appendChild(document.createTextNode(d.label)); });
    }
    var list = host.appendChild(el("ul", "hb-list"));
    spec.labels.forEach(function (label, row) {
      var item = list.appendChild(el("li"));
      item.appendChild(el("b", "hb-name", label));
      sets.forEach(function (d, i) {
        var v = num(d.data[row]), line = item.appendChild(el("div", "hb-row"));
        line.appendChild(el("span", "hb-series" + (sets.length > 1 ? "" : " hb-sr"), d.label));
        var bar = line.appendChild(el("span", "hb-track")).appendChild(el("span", "hb-bar"));
        bar.style.width = (v === null ? 0 : Math.max(0, Math.min(100, v * 100 / max))) + "%";
        bar.style.background = COLOURS[d.label] || PALETTE[(sets.length > 1 ? i : 0) % 4];
        line.appendChild(el("span", "hb-value", show(v, unit) + (spec.shares && total && v !== null ? " (" + Math.round(v * 100 / total) + "%)" : "")));
      });
    });
  }

  /* role charts (server specs with their own "View as table" and empty message) */
  function role(spec) {
    var canvas = document.getElementById(spec.id); if (!canvas) return;
    var card = canvas.closest(".rc-card"), body = canvas.closest(".rc-body"), empty = card && card.querySelector(".rc-empty");
    if (body) { body.hidden = !!spec.empty; body.classList.add("hb-body"); }
    if (empty) { empty.hidden = !spec.empty; if (spec.empty) empty.textContent = spec.empty; }
    if (spec.empty) return;
    var words = (spec.title || "") + " " + spec.datasets.map(function (d) { return d.label; }).join(" ");
    var values = [].concat.apply([], spec.datasets.map(function (d) { return d.data; }));
    draw(canvas, { labels: spec.labels, datasets: spec.datasets, shares: spec.type === "doughnut",
                   percent: /average|rate|percent|%|score/i.test(words) && spec.type !== "doughnut" && values.every(function (v) { return v === null || v <= 100; }) });
  }
  window.schoolHubRoleCharts = { update: function (specs) { (specs || []).forEach(role); } };

  var last = {};
  function pages(data) {
    Object.keys(data || {}).forEach(function (k) { last[k] = data[k]; });
    var d = last;
    if (d.classLabels) draw(document.getElementById("chartClassPerf"), { labels: d.classLabels, percent: true,
      datasets: [{ label: "Average score", data: d.classAvg || [] }, { label: "Pass rate", data: d.classPass || [] }] });
    if (d.attendanceLabels) draw(document.getElementById("chartAttendance"), { labels: d.attendanceLabels, percent: true,
      datasets: [{ label: "Attendance rate", data: d.attendanceRate || [] }] });
    if (d.enrolmentLabels) draw(document.getElementById("chartEnrolment"), { labels: d.enrolmentLabels,
      datasets: [{ label: "Boys", data: d.enrolmentBoys || [] }, { label: "Girls", data: d.enrolmentGirls || [] }, { label: "Total", data: d.enrolmentCount || [] }] });
  }
  window.schoolHubDashboardCharts = pages;
  window.schoolHubDashboardCharts.update = pages;

  /* name every cell from its column heading, so phones can show a row as a card (the filter swaps tables, so watch) */
  function label() {
    document.querySelectorAll(".card table.table:not(.hb-stack), .card table.data:not(.hb-stack)").forEach(function (t) {
      var heads = [].map.call(t.querySelectorAll("th:not([scope=row])"), function (h) { return h.textContent.trim(); });
      if (!heads.length || t.closest(".rc-table")) return;
      [].forEach.call(t.rows, function (row) {
        if (row.querySelector("th") && !row.querySelector("td")) { row.classList.add("hb-head"); return; }
        [].forEach.call(row.cells, function (cell, i) { cell.setAttribute("data-label", heads[i] || ""); });
      });
      t.classList.add("hb-stack");
    });
  }
  label();
  new MutationObserver(label).observe(document.body, { childList: true, subtree: true });
  document.querySelectorAll("canvas[data-rc-spec]").forEach(function (c) { try { role(JSON.parse(c.getAttribute("data-rc-spec"))); } catch (e) { /* the table remains */ } });
  var server = document.getElementById("analyticsData");
  if (server) pages(JSON.parse(server.textContent));
})();
