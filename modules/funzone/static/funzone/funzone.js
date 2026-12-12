/* FunZone client: Morabaraba taps, live panel polling and the small clock
   display. All rules stay on the server; this file only sends a move the
   user asked for and redraws what the server returned. */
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

  // ── Morabaraba: place a cow, or pick one and then its point ──────────────
  // The panel is redrawn by polling, which replaces the board. Listen on the
  // document so a fresh board still answers taps, and keep the first tap until
  // the second one arrives. Only your own cows can be picked, so a slip can
  // never send the other side's cow.
  var chosen = null;
  function clearChoice(board) {
    if (board && chosen) {
      var old = board.querySelector('.fz-mb-pt[data-sq="' + chosen + '"]');
      if (old) old.classList.remove("selected");
    }
    chosen = null;
  }
  document.addEventListener("click", function (event) {
    var point = event.target.closest && event.target.closest(".fz-mb-pt");
    if (!point) return;
    var board = point.closest(".fz-mb");
    var form = document.getElementById("fz-move-form");
    if (!board || !form || board.getAttribute("data-locked") === "1") return;
    var name = point.getAttribute("data-sq");
    var piece = point.getAttribute("data-piece") || "";
    var side = board.getAttribute("data-side") || "";
    var phase = board.getAttribute("data-phase") || "place";
    var capture = board.getAttribute("data-capture") === "1";
    var mine = !!piece && piece === side;
    function send(from, to) {
      document.getElementById("fz-from").value = from;
      document.getElementById("fz-to").value = to;
      chosen = null;
      if (window.fzSendMove) window.fzSendMove(form);
      else form.submit();
    }
    if (capture) {
      // A mill is waiting for a cow of theirs.
      if (piece && !mine) send("", name);
      return;
    }
    if (phase === "place") {
      if (!piece) send("", name);
      return;
    }
    if (mine) {
      clearChoice(board);
      chosen = name;
      point.classList.add("selected");
      return;
    }
    if (chosen && !piece) send(chosen, name);
  });

  // ── table talk ───────────────────────────────────────────────────────────
  // Send a chat line without leaving the game, then swap in the fresh box.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.id !== "fz-chat-form") return;
    event.preventDefault();
    var input = document.getElementById("fz-chat-input");
    if (!input || !input.value.trim()) return;
    var box = document.getElementById("fz-chat");
    if (!box || !window.fetch) { form.submit(); return; }
    fetch(form.action, {
      method: "POST",
      body: new FormData(form),
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" }
    })
      .then(function (r) { if (!r.ok) throw new Error("offline"); return r.text(); })
      .then(function (html) {
        box.outerHTML = html;
        if (window.fzChatToBottom) window.fzChatToBottom();
      })
      .catch(function () { form.submit(); });
  });

  window.fzChatToBottom = function () {
    var list = document.getElementById("fz-chat-list");
    if (list) list.scrollTop = list.scrollHeight;
  };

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
    var sending = false;
    var typing = false;
    var lastHtml = panel.innerHTML;

    // The header line sits outside the panel, so keep it in step with the
    // turn the server just sent.
    function syncStatus() {
      var inner = document.getElementById("fz-panel-inner");
      var status = document.querySelector(".fz-status");
      if (!inner || !status || inner.getAttribute("data-status") !== "active") return;
      if (!document.querySelector(".fz-mb, .fz-columns")) return;
      status.textContent = inner.getAttribute("data-turn") === inner.getAttribute("data-me")
        ? "Your turn" : "Opponent's turn";
    }

    // Send the move without leaving the page. If fetch is not available the
    // plain form post still works, so the board is never lost.
    window.fzSendMove = function (form) {
      if (sending) return;
      sending = true;
      busy = true;
      fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        credentials: "same-origin",
        headers: { "X-Requested-With": "fetch" }
      })
        .then(function (r) { if (!r.ok) throw new Error("offline"); return r.text(); })
        .then(function (html) {
          panel.innerHTML = html;
          lastHtml = html;
          chosen = null;
          // The header line holds the result after the last move, so take the
          // whole page once when the game ends with this move.
          var inner = document.getElementById("fz-panel-inner");
          if (inner && inner.getAttribute("data-status") !== "active") {
            location.reload();
            return;
          }
          syncStatus();
          if (window.fzChatToBottom) window.fzChatToBottom();
          if (window.fzClockPaint) window.fzClockPaint();
        })
        .catch(function () { form.submit(); })
        .then(function () { sending = false; busy = false; });
    };
    // Focus can land on a fresh input after a redraw, so watch the document.
    document.addEventListener("focusin", function (event) {
      if (event.target && event.target.matches && event.target.matches(".fz-word-form input")) typing = true;
    });
    document.addEventListener("focusout", function (event) {
      if (event.target && event.target.matches && event.target.matches(".fz-word-form input")) typing = false;
    });

    function tick() {
      if (busy || document.hidden || typing) return;
      // A solo Daily Word never changes from another player, and redrawing it
      // would wipe the letters being typed. Leave that panel alone.
      if (document.querySelector(".fz-word")) return;
      // Never redraw under a player who has already picked a piece.
      if (document.querySelector(".fz-mb-pt.selected")) return;
      busy = true;
      fetch(url, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error("offline"); return r.text(); })
        .then(function (html) {
          if (html === lastHtml) return;
          // A refresh that started before the first tap must not wipe it.
          if (document.querySelector(".fz-mb-pt.selected")) return;
          lastHtml = html;
          // Keep what the player is typing in a field that lives in the panel.
          var focused = document.activeElement;
          var keep = (focused && (focused.id === "fz-guess" || focused.id === "fz-chat-input"))
            ? { id: focused.id, value: focused.value, at: focused.selectionStart } : null;
          // The move that ended the game was made by the colleague, so this
          // page still shows "Your turn" above the board. Take the whole page
          // once, when the result first appears.
          var hadResult = !!panel.querySelector(".fz-result");
          panel.innerHTML = html;
          var ended = document.getElementById("fz-panel-inner");
          if (!hadResult && ended && ended.getAttribute("data-status") !== "active") {
            location.reload();
            return;
          }
          if (keep) {
            var field = document.getElementById(keep.id);
            if (field) {
              field.value = keep.value;
              field.focus();
              try { field.setSelectionRange(keep.at, keep.at); } catch (e) {}
            }
          }
          if (window.fzChatToBottom) window.fzChatToBottom();
          // The header line sits outside the panel, so keep it in step with
          // the turn the server just sent for the two live board games.
          if (chosen) {
            var keep = panel.querySelector('.fz-mb-pt[data-sq="' + chosen + '"]');
            if (keep) keep.classList.add("selected");
          }
          var inner = document.getElementById("fz-panel-inner");
          var status = document.querySelector(".fz-status");
          if (inner && status && inner.getAttribute("data-status") === "active"
              && document.querySelector(".fz-mb, .fz-columns")) {
            status.textContent = inner.getAttribute("data-turn") === inner.getAttribute("data-me")
              ? "Your turn" : "Opponent's turn";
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
            // Only the clock of the side to move runs, so only that one is lit.
            if (data.status === "active" && data.side) {
              el.classList.toggle("on", side === data.side);
            } else {
              el.classList.remove("on");
            }
          });
        })
        .catch(function () {});
    };
    window.fzClockPaint();
    setInterval(window.fzClockPaint, 5000);
    window.fzChatToBottom();
  });
})();
