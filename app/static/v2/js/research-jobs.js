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
    if (root.dataset.polling !== "true") {
      root.dataset.polling = "true";
      window.setInterval(() => {
        if (!document.body.contains(root)) return;
        refresh(root).catch(() => {});
      }, 7000);
    }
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

  const phaseLabels = {
    market_data: "Market data",
    data_quality: "Data quality",
    market_analysis: "Market analysis",
    multi_timeframe: "Multi-timeframe context",
    feed_status: "Feed status",
    dataset_summary: "Dataset summary",
    evidence_assessment: "Evidence assessment",
    finalize: "Final report"
  };
  const statusLabel = value => ({
    queued: "Queued", retry_wait: "Waiting to retry", running: "In progress",
    completed: "Completed", failed: "Failed", cancelled: "Cancelled"
  }[String(value || "").toLowerCase()] || "Unknown");
  const dateLabel = value => {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
  };
  const shortId = value => String(value || "").split("-")[0] || "—";

  async function showDetail(root, id) {
    const job = await request("/" + encodeURIComponent(id));
    const checkpoint = job.checkpoint && typeof job.checkpoint === "object" ? job.checkpoint : {};
    const completed = Array.isArray(checkpoint.completed_phases) ? checkpoint.completed_phases : [];
    const current = phaseLabels[checkpoint.phase] || (job.status === "completed" ? "Research finished" : "Awaiting worker");
    const phases = Object.entries(phaseLabels).map(([key, label]) =>
      '<li class="' + (completed.includes(key) ? "complete" : key === checkpoint.phase ? "current" : "") + '">' +
      '<span>' + esc(label) + '</span><strong>' + (completed.includes(key) ? "Done" : key === checkpoint.phase ? "Current" : "Pending") + '</strong></li>'
    ).join("");
    const result = job.result && typeof job.result === "object" ? job.result : {};
    const resultSummary = [
      ["Research result", result.status || (job.status === "completed" ? "Completed" : "Not available")],
      ["Candles analysed", result.candles_analyzed ?? result.candles_count],
      ["Evidence score", result.evidence_score],
      ["Setup", result.setup?.side || result.setup_candidate?.side]
    ].filter(([, value]) => value !== undefined && value !== null && value !== "");
    root.querySelector("[data-jobs-detail]").innerHTML =
      '<section class="notice research-job-detail"><div class="card-header"><div><strong>' +
      esc(job.symbol) + ' · ' + esc(job.timeframe) + ' research</strong><p class="card-subtitle">Job ' +
      esc(shortId(job.job_id)) + ' · ' + esc(statusLabel(job.status)) + '</p></div><span class="pill">' +
      esc(statusLabel(job.status)) + '</span></div>' +
      '<div class="grid grid-3"><article class="metric-card"><span>Attempt</span><strong>' +
      esc(job.attempts) + ' / ' + esc(job.max_attempts) + '</strong></article><article class="metric-card"><span>Current stage</span><strong>' +
      esc(current) + '</strong></article><article class="metric-card"><span>Stages completed</span><strong>' +
      esc(completed.length) + ' / 8</strong></article></div>' +
      '<div class="research-job-section"><strong>Research progress</strong><ol class="research-phase-list">' + phases + '</ol></div>' +
      '<div class="research-job-section"><strong>Job information</strong><p>Created: ' + esc(dateLabel(job.created_at)) +
      '</p><p>Last updated: ' + esc(dateLabel(job.updated_at)) + '</p><p>Worker: ' +
      esc(job.worker_id || "Awaiting worker") + '</p></div>' +
      (resultSummary.length ? '<div class="research-job-section"><strong>Result summary</strong><div class="grid grid-2">' +
        resultSummary.map(([label, value]) => '<article class="metric-card"><span>' + esc(label) + '</span><strong>' + esc(value) + '</strong></article>').join("") +
        '</div></div>' : '') +
      (job.error ? '<p class="notice danger"><strong>Issue:</strong> ' + esc(job.error) + '</p>' : '') +
      '<p class="form-help">Research only · Broker orders disabled. Internal checkpoint data is intentionally hidden.</p></section>';
  }

  const observer = new MutationObserver(mount);
  function start() {
    const page = document.getElementById("pageContent");
    if (page) { observer.observe(page, { childList: true, subtree: true }); mount(); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
