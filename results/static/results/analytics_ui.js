/* EdudataHub — analytics runtime helpers.
   Presentation only: relative time, permission select-all toggles,
   workload sorting + mini bars, matrix medals and recent-activity
   enrichment. Never touches data or view logic. */
(function () {
    "use strict";

    function ready(fn) {
        if (document.readyState !== "loading") fn();
        else document.addEventListener("DOMContentLoaded", fn);
    }

    function relTime(then) {
        var s = Math.floor((Date.now() - then.getTime()) / 1000);
        if (isNaN(s)) return null;
        if (s < 0) return "just now";
        if (s < 60) return "just now";
        var m = Math.floor(s / 60);
        if (m < 60) return m + " min ago";
        var h = Math.floor(m / 60);
        if (h < 24) return h + (h === 1 ? " hour ago" : " hours ago");
        var d = Math.floor(h / 24);
        if (d < 7) return d + (d === 1 ? " day ago" : " days ago");
        return then.toLocaleDateString();
    }

    function emptyHtml(title, sub) {
        return '<div class="ana-empty"><div class="ic">📭</div>' +
            "<p>" + title + "</p><small>" + sub + "</small></div>";
    }

    function initials(name) {
        var parts = String(name || "?").trim().split(/\s+/);
        var ini = (parts[0] ? parts[0][0] : "?") + (parts[1] ? parts[1][0] : "");
        return ini.toUpperCase();
    }

    ready(function () {
        /* --- Skeleton failsafe -----------------------------------
           Charts clear their own skeleton when initialised. Only drop the
           placeholders if Chart.js never arrived, so a library failure can
           never leave a card shimmering forever. */
        if (typeof window.Chart === "undefined") {
            Array.prototype.forEach.call(
                document.querySelectorAll(".chart-card.loading"),
                function (c) { c.classList.remove("loading"); }
            );
        }

        /* --- Teacher workload: sort by load + mini bars ------------ */
        var body = document.getElementById("workloadBody");
        if (body) {
            var rows = Array.prototype.slice.call(
                body.querySelectorAll("tr[data-classes]")
            );
            rows.forEach(function (r) {
                r.dataset.load =
                    (parseInt(r.dataset.classes, 10) || 0) +
                    (parseInt(r.dataset.subjects, 10) || 0);
            });
            rows.sort(function (a, b) {
                return (parseInt(b.dataset.load, 10) || 0) -
                       (parseInt(a.dataset.load, 10) || 0);
            });
            rows.forEach(function (r) { body.appendChild(r); });

            var classMax = 1, subjMax = 1;
            rows.forEach(function (r) {
                classMax = Math.max(classMax, parseInt(r.dataset.classes, 10) || 0);
                subjMax = Math.max(subjMax, parseInt(r.dataset.subjects, 10) || 0);
            });
            rows.forEach(function (r) {
                var cells = r.querySelectorAll("td");
                if (cells.length < 3) return;
                var slots = [
                    { td: cells[1], v: parseInt(r.dataset.classes, 10) || 0, max: classMax },
                    { td: cells[2], v: parseInt(r.dataset.subjects, 10) || 0, max: subjMax }
                ];
                slots.forEach(function (s) {
                    var slot = s.td.querySelector(".ana-mini");
                    if (!slot) return;
                    if (!s.v) { slot.style.display = "none"; return; }
                    slot.innerHTML =
                        '<i style="width:' + Math.round((s.v / s.max) * 100) + '%"></i>';
                });
            });
        }

        /* --- Student matrix: medals for the top 3 ------------------ */
        Array.prototype.forEach.call(
            document.querySelectorAll(".ana-rank"),
            function (cell) {
                var r = parseInt(cell.dataset.rank, 10);
                if (!r || r < 1 || r > 3 || isNaN(r)) return;
                var med = ["🥇", "🥈", "🥉"][r - 1];
                cell.innerHTML = '<span class="med">' + med + "</span>" + cell.textContent;
            }
        );

        /* --- Staff permissions: select-all toggles per column ------ */
        var permTable = document.querySelector(".permissions-table");
        if (permTable) {
            var headCells = permTable.querySelectorAll("thead th");
            Array.prototype.forEach.call(headCells, function (th, idx) {
                if (idx < 2) return; /* Name + Type stay fixed */
                var label = document.createElement("label");
                label.className = "ana-col-all";
                label.title = "Toggle this column";
                var box = document.createElement("input");
                box.type = "checkbox";
                label.appendChild(box);
                th.insertBefore(label, th.firstChild);
                box.addEventListener("change", function () {
                    var on = box.checked;
                    Array.prototype.forEach.call(
                        permTable.querySelectorAll("tbody tr"),
                        function (tr) {
                            var input = tr.children[idx];
                            if (input) {
                                var cb = input.querySelector('input[type="checkbox"]');
                                if (cb) cb.checked = on;
                            }
                        }
                    );
                });
            });
        }

        /* --- Recent activity: avatars, action icons, reltime -------- */
        var act = document.querySelector(".ana-activity");
        if (act) {
            var tb = act.querySelector("tbody");
            var actRows = tb ? tb.querySelectorAll("tr") : [];
            if (tb && !actRows.length) {
                tb.innerHTML =
                    '<tr><td colspan="4">' +
                    emptyHtml("No recent activity",
                              "Actions performed in the system will appear here.") +
                    "</td></tr>";
                actRows = tb.querySelectorAll("tr");
            }
            Array.prototype.forEach.call(actRows, function (tr) {
                var cells = tr.querySelectorAll("td");
                if (cells.length < 4) return;

                /* User avatar */
                var who = cells[0];
                if (who && !who.querySelector(".ana-avatar")) {
                    who.innerHTML =
                        '<span class="ana-user-cell"><span class="ana-avatar">' +
                        initials(who.textContent) + "</span>" +
                        (who.textContent || "—") + "</span>";
                }

                /* Colored action icon */
                var actCell = cells[1];
                if (actCell && !actCell.querySelector(".ana-act-ic")) {
                    var txt = (actCell.textContent || "").toLowerCase();
                    var map = [
                        { re: /edit|updat|chang/, g: "✏️", c: "#0284c7", bg: "#e0f2fe", k: "edit" },
                        { re: /add|creat|regist|new/, g: "➕", c: "#059669", bg: "#dcfce7", k: "add" },
                        { re: /delet|remov/, g: "🗑️", c: "#dc2626", bg: "#fee2e2", k: "del" },
                        { re: /alloc|permission|right|key|assign/, g: "🔑", c: "#d97706", bg: "#fef3c7", k: "key" }
                    ];
                    var hit = null;
                    for (var i = 0; i < map.length; i++) {
                        if (map[i].re.test(txt)) { hit = map[i]; break; }
                    }
                    var icon = document.createElement("span");
                    icon.className = "ana-act-ic";
                    icon.textContent = hit ? hit.g : "📌";
                    icon.style.background = hit ? hit.bg : "#f1f5f9";
                    icon.style.color = hit ? hit.c : "#64748b";
                    actCell.insertBefore(icon, actCell.firstChild);
                    actCell.style.display = "flex";
                    actCell.style.alignItems = "center";
                }

                /* Details: em-dash when empty + truncate with tooltip */
                var det = cells[2];
                if (det) {
                    var detText = (det.textContent || "").trim();
                    if (!detText) {
                        det.textContent = "—";
                        det.classList.add("ana-dash");
                    } else {
                        det.classList.add("ana-details");
                        det.title = detText;
                    }
                }

                /* Relative time with full timestamp on hover */
                var timeCell = cells[3];
                if (timeCell) {
                    var raw = (timeCell.textContent || "").trim();
                    var parsed = new Date(raw);
                    if (!isNaN(parsed.getTime())) {
                        var rel = relTime(parsed);
                        if (rel) {
                            timeCell.title = raw;
                            timeCell.innerHTML =
                                '<span class="ana-time" title="' + raw + '">' + rel + "</span>";
                        }
                    }
                }
            });
        }

        /* --- Rank lists: fallback empty states ---------------------- */
        ["topStudentsList", "weakStudentsList"].forEach(function (id) {
            var el = document.getElementById(id);
            if (el && !el.children.length) {
                el.innerHTML = emptyHtml("No student ranking data",
                                         "Rankings appear once exam marks are published.");
            }
        });
    });
})();
