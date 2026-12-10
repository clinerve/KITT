(() => {
  "use strict";
  const ROOT = "kittScheduleMonitor";
  const API = "/scheduler-api";
  let observer = null;
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  })[char]);
  async function request(path, options = {}) {
    const response = await fetch(API + path, {
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      cache: "no-store", ...options
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Scheduler request failed.");
    return data;
  }
  function markup() {
    return '<section class="card" id="' + ROOT + '" style="margin-top:18px">' +
      '<div class="card-header"><div><h3>Continuous Research Monitoring</h3>' +
      '<p class="card-subtitle">Configure persistent server-side research schedules. The dashboard may be closed while the host remains online.</p></div>' +
      '<button class="btn" type="button" data-schedule-refresh>Refresh status</button></div>' +
      '<div class="toolbar" style="margin:14px 0;align-items:end">' +
      '<label>Instrument <select class="select" data-schedule-symbol><option>EURUSD</option><option>XAUUSD</option></select></label>' +
      '<label>Timeframe <select class="select" data-schedule-timeframe><option>M5</option><option>M15</option><option>M30</option><option>H1</option><option>H4</option><option>D1</option><option>W1</option><option>M1</option></select></label>' +
      '<label>Interval <select class="select" data-schedule-interval><option value="5">5 minutes</option><option value="15">15 minutes</option><option value="30">30 minutes</option><option value="60" selected>1 hour</option><option value="240">4 hours</option><option value="1440">24 hours</option></select></label>' +
      '<label style="display:flex;gap:8px;align-items:center"><input type="checkbox" data-schedule-enabled> Enable schedule</label>' +
      '<button class="btn btn-primary" type="button" data-schedule-save>Save schedule</button></div>' +
      '<div class="notice" data-schedule-worker>Loading worker health...</div>' +
      '<div class="form-help" data-schedule-message role="status">Research only · stale feeds are never used to invalidate setups · broker orders disabled.</div>' +
      '<div data-schedule-list class="form-help">Loading configured schedules...</div></section>';
  }
  async function refresh(root) {
    const values = await Promise.all([request("/schedules"), request("/worker")]);
    const schedules = values[0].items || [];
    const worker = values[1];
    const positionMonitor = worker.last_position_monitor_result || {};
    root.querySelector("[data-schedule-worker]").textContent =
      "Worker: " + (worker.running ? "RUNNING" : "STOPPED") +
      " · Last poll: " + (worker.last_poll_at || "not recorded") +
      " · Last successful poll: " + (worker.last_successful_poll_at || "not recorded") +
      " · Research cycles: " + Number(worker.cycles_started || 0) +
      " · Research failures: " + Number(worker.cycles_failed || 0) +
      " · Position monitor (M1 candle close): " + (positionMonitor.status || "not recorded") +
      " · Position checks: " + Number(positionMonitor.positions_checked || 0) +
      " · Monitor failures: " + Number(worker.position_monitor_failures || 0) +
      " · Last position poll: " + (worker.last_position_monitor_at || "not recorded");
    root.querySelector("[data-schedule-list]").innerHTML = schedules.length
      ? '<div class="table-wrap"><table class="data-table"><thead><tr><th>Instrument</th><th>Timeframe</th><th>Enabled</th><th>Interval</th><th>Last cycle</th></tr></thead><tbody>' +
        schedules.map(item => '<tr><td>' + esc(item.symbol) + '</td><td>' + esc(item.timeframe) +
          '</td><td>' + (item.enabled ? "Yes" : "No") + '</td><td>' + esc(item.interval_minutes) +
          ' min</td><td>' + esc(item.last_run_at || "Never") + '</td></tr>').join("") +
        '</tbody></table></div>'
      : "No persistent schedules configured. Create one above.";
  }
  async function save(root) {
    const payload = {
      symbol: root.querySelector("[data-schedule-symbol]").value,
      timeframe: root.querySelector("[data-schedule-timeframe]").value,
      interval_minutes: Number(root.querySelector("[data-schedule-interval]").value),
      enabled: root.querySelector("[data-schedule-enabled]").checked
    };
    await request("/schedules", { method: "PUT", body: JSON.stringify(payload) });
    root.querySelector("[data-schedule-message]").textContent =
      "Schedule saved. The server-side worker will run due cycles while the host remains online.";
    await refresh(root);
  }
  function mount() {
    const page = document.getElementById("pageContent");
    const heading = document.getElementById("pageHeading");
    if (!page || !heading || !heading.textContent.includes("Market Analysis")) return;
    if (document.getElementById(ROOT)) return;
    page.insertAdjacentHTML("beforeend", markup());
    const root = document.getElementById(ROOT);
    root.addEventListener("click", async event => {
      const button = event.target.closest("button");
      if (!button) return;
      button.disabled = true;
      try {
        if (button.hasAttribute("data-schedule-refresh")) await refresh(root);
        if (button.hasAttribute("data-schedule-save")) await save(root);
      } catch (error) {
        root.querySelector("[data-schedule-message]").textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    refresh(root).catch(error => {
      root.querySelector("[data-schedule-message]").textContent = error.message;
    });
  }
  function start() {
    mount();
    const page = document.getElementById("pageContent");
    if (!page || observer) return;
    observer = new MutationObserver(mount);
    observer.observe(page, { childList: true, subtree: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();