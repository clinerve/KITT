(() => {
  "use strict";
  const ROOT_ID = "kittResearchJobsPanel";
  const API = "/research-jobs";
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);

  async function request(path, options = {}) {
    const response = await fetch(API + path, {
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      ...options
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Research job request failed.");
    return data;
  }

  function mount() {
    const page = document.getElementById("pageContent");
    if (!page || document.getElementById(ROOT_ID)) return;
    if (!document.getElementById("pageHeading")?.textContent.includes("Market Analysis")) return;
    page.insertAdjacentHTML("beforeend", `
      <section class="card" id="${ROOT_ID}" style="margin-top:18px">
        <div class="card-header"><div><h3>Research Job Queue</h3><p class="card-subtitle">Durable research tasks, retries and worker status</p></div>
        <button class="btn" type="button" data-jobs-refresh>Refresh</button></div>
        <div class="toolbar" style="margin:14px 0">
          <label>Instrument <select class="select" data-jobs-symbol><option>EURUSD</option><option>XAUUSD</option></select></label>
          <label>Timeframe <select class="select" data-jobs-timeframe><option>H1</option><option>H4</option><option>M15</option><option>M5</option><option>D1</option></select></label>
          <button class="btn btn-primary" type="button" data-jobs-submit>Queue research</button>
        </div>
        <div data-jobs-metrics class="notice">Loading queue metrics...</div>
        <div data-jobs-message class="form-help" role="status">Research only · Broker orders disabled.</div>
        <div data-jobs-list class="form-help">Loading jobs...</div><div data-jobs-detail></div>
      </section>`);
    const root = document.getElementById(ROOT_ID);
    root.addEventListener("click", async event => {
      const button = event.target.closest("button");
      if (!button) return;
      button.disabled = true;
      try {
        if (button.hasAttribute("data-jobs-refresh")) await refresh(root);
        if (button.hasAttribute("data-jobs-submit")) {
          const symbol = root.querySelector("[data-jobs-symbol]").value;
          const timeframe = root.querySelector("[data-jobs-timeframe]").value;
          const random = crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2);
          const job = await request("", { method: "POST", body: JSON.stringify({
            symbol, timeframe, candle_limit: 300, idempotency_key: "dashboard-" + random
          })});
          root.querySelector("[data-jobs-message]").textContent = "Queued research job " + job.job_id;
          await refresh(root);
        }
        if (button.dataset.jobsExecute) {
          const result = await request("/" + encodeURIComponent(button.dataset.jobsExecute) + "/execute", { method: "POST" });
          root.querySelector("[data-jobs-message]").textContent = "Research job finished: " + result.status;
          await refresh(root);
        }
        if (button.dataset.jobsCancel) {
          await request("/" + encodeURIComponent(button.dataset.jobsCancel) + "/cancel", { method: "POST" });
          root.querySelector("[data-jobs-message]").textContent = "Cancellation requested.";
          await refresh(root);
        }
        if (button.dataset.jobsDetail) await showDetail(root, button.dataset.jobsDetail);
      } catch (error) {
        root.querySelector("[data-jobs-message]").textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    refresh(root).catch(error => { root.querySelector("[data-jobs-message]").textContent = error.message; });
  }

  async function refresh(root) {
    const [metrics, jobs] = await Promise.all([request("/metrics"), request("?limit=30")]);
    root.querySelector("[data-jobs-metrics]").textContent =
      "Total " + metrics.total_jobs + " · Waiting " + metrics.waiting_jobs +
      " · Running " + metrics.active_jobs + " · Completed " + metrics.by_status.completed +
      " · Failed " + metrics.by_status.failed;
    const list = root.querySelector("[data-jobs-list]");
    if (!jobs.items.length) { list.textContent = "No research jobs have been queued."; return; }
    list.innerHTML = '<div class="table-wrap"><table class="data-table"><thead><tr><th>Instrument</th><th>Timeframe</th><th>Status</th><th>Attempts</th><th>Actions</th></tr></thead><tbody>' +
      jobs.items.map(job => '<tr><td>' + esc(job.symbol) + '</td><td>' + esc(job.timeframe) +
      '</td><td>' + esc(job.status) + '</td><td>' + esc(job.attempts) + ' / ' + esc(job.max_attempts) +
      '</td><td><button class="btn" data-jobs-detail="' + esc(job.job_id) + '">Details</button> ' +
      (["queued", "retry_wait"].includes(job.status) ? '<button class="btn" data-jobs-execute="' + esc(job.job_id) + '">Run research</button>' : '') +
      (["queued", "retry_wait", "running"].includes(job.status) ? '<button class="btn" data-jobs-cancel="' + esc(job.job_id) + '">Cancel</button>' : '') +
      '</td></tr>').join("") + '</tbody></table></div>';
  }

  async function showDetail(root, id) {
    const job = await request("/" + encodeURIComponent(id));
    root.querySelector("[data-jobs-detail]").innerHTML =
      '<details open class="notice"><summary>Job ' + esc(job.job_id) + ' · ' + esc(job.status) +
      '</summary><p>Created: ' + esc(job.created_at) + '</p><p>Updated: ' + esc(job.updated_at) +
      '</p><p>Checkpoint: ' + esc(JSON.stringify(job.checkpoint)) + '</p><p>Error: ' +
      esc(job.error || "None") + '</p><p>Attempts recorded: ' + esc(job.attempt_history.length) +
      '</p><p>Research only · Broker orders disabled.</p></details>';
  }

  const observer = new MutationObserver(mount);
  function start() {
    const page = document.getElementById("pageContent");
    if (page) { observer.observe(page, { childList: true, subtree: true }); mount(); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
