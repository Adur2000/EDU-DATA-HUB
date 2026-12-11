/* Copy each table's header text into its cells as data-label, so the phone
   card layout (portal_tables.css) can name every value. Only list tables on
   the school, teacher, accountant and HR pages are marked: grids such as a
   timetable keep their own layout. */
(function () {
  "use strict";

  var SELECTOR = [
    ".tbl-wrap table",
    ".tm-wrap table.t",
    ".an-card table.an-table",
    "table.an-table"
  ].join(",");

  function mark(table) {
    if (table.dataset.ptReady === "1") return;
    var head = table.tHead && table.tHead.rows[0];
    if (!head) return;
    var labels = [];
    for (var i = 0; i < head.cells.length; i += 1) {
      labels.push((head.cells[i].innerText || "").trim());
    }
    var bodies = table.tBodies || [];
    for (var b = 0; b < bodies.length; b += 1) {
      var rows = bodies[b].rows || [];
      for (var r = 0; r < rows.length; r += 1) {
        var cells = rows[r].cells || [];
        for (var c = 0; c < cells.length; c += 1) {
          if (!cells[c].hasAttribute("data-label") && labels[c]) {
            cells[c].setAttribute("data-label", labels[c]);
          }
        }
      }
    }
    table.classList.add("pt-cards");
    table.dataset.ptReady = "1";
  }

  function run() {
    var tables = document.querySelectorAll(SELECTOR);
    for (var i = 0; i < tables.length; i += 1) mark(tables[i]);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", run);
  } else {
    run();
  }
})();
