// Refreshes the status page every 30 s from /api/status. The server already rendered the
// first state into the HTML, so the page works without this script; it only keeps it current.
(function () {
  "use strict";

  var REFRESH_MS = 30000;
  var STATES = ["up", "down", "unknown"];
  var NO_VALUE = "—";

  var section = document.querySelector(".status[data-status-url]");
  if (!section || !window.fetch) return;
  var note = section.querySelector("[data-status-note]");
  var lastSuccess = section.getAttribute("data-last-success") || null;

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  // The same text the server renders: "14:02:31 UTC".
  function clock(iso) {
    var d = new Date(iso);
    return pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + ":" + pad(d.getUTCSeconds()) + " UTC";
  }

  function timeElement(iso) {
    var t = document.createElement("time");
    t.setAttribute("datetime", iso);
    t.textContent = clock(iso);
    return t;
  }

  function setNote(reachable, checkedAt) {
    note.textContent = "";
    if (reachable) {
      note.append("Updated ", timeElement(checkedAt), " · refreshes every 30 s");
    } else if (lastSuccess) {
      note.append("Monitoring unreachable · last successful update ", timeElement(lastSuccess));
    } else {
      note.append("Monitoring unreachable · no successful update since the site started");
    }
  }

  function setRow(row, device) {
    var state = STATES.indexOf(device.state) >= 0 ? device.state : "unknown";
    var cell = row.querySelector('[data-field="state"]');
    STATES.forEach(function (s) { cell.classList.remove("state-" + s); });
    cell.classList.add("state-" + state);
    cell.textContent = "● " + state.toUpperCase();
    row.querySelector('[data-field="availability"]').textContent = device.availability || NO_VALUE;
    row.querySelector('[data-field="latency"]').textContent = device.latency || NO_VALUE;
  }

  function rows() { return section.querySelectorAll("tr[data-device]"); }

  function show(report) {
    if (report.last_success_at) lastSuccess = report.last_success_at;
    var byName = {};
    report.devices.forEach(function (d) { byName[d.name] = d; });
    rows().forEach(function (row) {
      setRow(row, byName[row.getAttribute("data-device")] || { state: "unknown" });
    });
    setNote(report.reachable, report.checked_at);
  }

  // The site itself did not answer: nothing is known now, the last success stays as it was.
  function showUnreachable() {
    rows().forEach(function (row) { setRow(row, { state: "unknown" }); });
    setNote(false, null);
  }

  function refresh() {
    fetch(section.getAttribute("data-status-url"), { cache: "no-store", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(show)
      .catch(showUnreachable);
  }

  setInterval(refresh, REFRESH_MS);
})();
