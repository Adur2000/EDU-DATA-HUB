/* FunZone client: chess square selection, live panel polling and the small
   clock display. All rules stay on the server; this file only sends a move
   the user asked for and redraws what the server returned. */
(function () {
  "use strict";

  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  // A short confirmation before a destructive game action.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.matches || !form.matches("form[data-confirm]")) return;
    if (!window.confirm(form.getAttribute("data-confirm"))) event.preventDefault();
  });

  // ── chess: tap a piece, then its destination ──────────────────────────────
  ready(function () {
    var board = document.querySelector(".fz-board");
    var form = document.getElementById("fz-chess-form");
    if (!board || !form) return;
    var from = null;

    board.addEventListener("click", function (event) {
      var square = event.target.closest(".fz-sq");
      if (!square || board.getAttribute("data-locked") === "1") return;
      var piece = square.getAttribute("data-piece") || "";
      var name = square.getAttribute("data-sq");
      if (!from) {
        if (!piece) return;
        from = name;
        square.classList.add("selected");
        return;
      }
      if (name === from) {
        square.classList.remove("selected");
        from = null;
        return;
      }
      document.getElementById("fz-from").value = from;
      document.getElementById("fz-to").value = name;
      form.submit();
    });
  });

  // ── live panel refresh ───────────────────────────────────────────────────
  function clock(seconds) {
    seconds = Math.max(0, Math.round(seconds));
    var m = Math.floor(seconds / 60);
    var s = seconds % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  ready(function () {
    var panel = document.getElementById("fz-panel");
    if (!panel) return;
    var url = panel.getAttribute("data-poll");
    if (!url || !window.fetch) return;
    var busy = false;
    var typing = false;
    var lastHtml = panel.innerHTML;
    var wordInput = document.querySelector(".fz-word-form input");
    if (wordInput) {
      wordInput.addEventListener("focus", function () { typing = true; });
      wordInput.addEventListener("blur", function () { typing = false; });
    }

    function tick() {
      if (busy || document.hidden || typing) return;
      busy = true;
      fetch(url, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error("offline"); return r.text(); })
        .then(function (html) {
          if (html === lastHtml) return;
          lastHtml = html;
          var focused = document.activeElement;
          var restore = focused && focused.id === "fz-guess";
          panel.innerHTML = html;
          if (restore) {
            var input = document.getElementById("fz-guess");
            if (input) input.focus();
          }
          if (window.fzClockPaint) window.fzClockPaint();
        })
        .catch(function () { /* keep the board the reader already has */ })
        .then(function () { busy = false; });
    }
    setInterval(tick, 2500);

    window.fzClockPaint = function () {
      var clocks = document.querySelectorAll(".fz-clock");
      if (!clocks.length) return;
      var stateUrl = document.querySelector(".fz-status");
      if (!stateUrl || !stateUrl.getAttribute("data-status-url")) return;
      fetch(stateUrl.getAttribute("data-status-url"), { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (!data || !data.clocks) return;
          clocks.forEach(function (el) {
            var side = el.getAttribute("data-clock");
            if (data.clocks[side] !== undefined) el.textContent = clock(data.clocks[side]);
          });
        })
        .catch(function () {});
    };
    window.fzClockPaint();
    setInterval(window.fzClockPaint, 5000);
  });
})();
