// Payments real-time feed (accountant dashboard).
// Polls the event cursor endpoint; swaps in a Channels socket later without
// changing the rendering logic. Self-contained, no full-page refreshes.
(function () {
  "use strict";

  var feedEl = document.getElementById("payments-feed");
  if (!feedEl) return; // not on the accountant dashboard

  var cursor = 0;
  var pollTimer = null;
  var backoff = 2000; // reconnect backoff, doubles up to 30s
  var seenEvents = {}; // duplicate suppression

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function fmtAmount(amount, currency) {
    return (currency || "KES") + " " + amount;
  }

  function rowFor(payload) {
    var row = el("div", "pay-row pay-row--" + payload.status);
    row.setAttribute("data-tx", payload.transaction_id);

    var main = el("div", "pay-row__main");
    main.appendChild(el("span", "pay-row__student", payload.student_name));
    main.appendChild(el("span", "pay-row__ref", payload.transaction_id));

    var meta = el("div", "pay-row__meta");
    meta.appendChild(el("span", "pay-row__amount", fmtAmount(payload.amount, payload.currency)));
    meta.appendChild(el("span", "pay-row__status", payload.status.toUpperCase()));
    if (payload.receipt_number) {
      meta.appendChild(el("span", "pay-row__receipt", "Receipt: " + payload.receipt_number));
    }
    if (payload.completion_time) {
      meta.appendChild(el("span", "pay-row__time", "Completed " + payload.completion_time));
    } else {
      var timer = el("span", "pay-row__timer");
      var started = Date.now();
      timer.textContent = "Processing… 0s";
      setInterval(function () {
        var s = Math.floor((Date.now() - started) / 1000);
        timer.textContent = "Processing… " + s + "s";
      }, 1000);
      meta.appendChild(timer);
    }
    row.appendChild(main);
    row.appendChild(meta);
    return row;
  }

  function upsertRow(payload) {
    var existing = feedEl.querySelector('[data-tx="' + payload.transaction_id + '"]');
    if (existing) {
      var fresh = rowFor(payload);
      existing.replaceWith(fresh);
      return fresh;
    }
    var row = rowFor(payload);
    feedEl.insertBefore(row, feedEl.firstChild);
    return row;
  }

  function applyEvent(evt) {
    if (seenEvents[evt.id]) return; // duplicate suppression
    seenEvents[evt.id] = true;
    var payload = evt.payload || {};
    var row = upsertRow(payload);
    if (evt.type === "new_payment_pending") {
      row.classList.add("pay-row--flash");
      showToast("New payment from " + payload.student_name);
    }
    if (evt.type === "status_update" && payload.previous_status === "processing") {
      row.classList.add(payload.status === "success" ? "pay-row--flash-green" : "pay-row--flash-red");
      showToast(
        payload.status === "success"
          ? "Payment completed - " + payload.student_name + " (" + payload.receipt_number + ")"
          : "Payment failed - " + payload.student_name
      );
    }
  }

  function showToast(message) {
    var host = document.getElementById("pay-toasts") || (function () {
      var h = el("div");
      h.id = "pay-toasts";
      document.body.appendChild(h);
      return h;
    })();
    var toast = el("div", "pay-toast", message);
    host.appendChild(toast);
    setTimeout(function () { toast.classList.add("pay-toast--show"); }, 10);
    setTimeout(function () {
      toast.classList.remove("pay-toast--show");
      setTimeout(function () { toast.remove(); }, 400);
    }, 4200);
  }

  function tick() {
    fetch("/modules/payments/feed/?after=" + cursor, {
      credentials: "same-origin",
      headers: { "Accept": "application/json" },
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("feed " + resp.status);
        return resp.json();
      })
      .then(function (data) {
        backoff = 2000;
        if (data.snapshot && data.snapshot.length) {
          data.snapshot.forEach(upsertRow);
        }
        (data.events || []).forEach(applyEvent);
        cursor = data.cursor || cursor;
        pollTimer = setTimeout(tick, 4000);
      })
      .catch(function () {
        // network hiccup: reconnect automatically with backoff
        backoff = Math.min(backoff * 2, 30000);
        pollTimer = setTimeout(tick, backoff);
      });
  }

  // pause polling when the tab is hidden (memory/CPU friendly)
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      clearTimeout(pollTimer);
      pollTimer = null;
    } else if (!pollTimer) {
      tick();
    }
  });

  tick();
})();
