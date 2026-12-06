(() => {
  "use strict";

  const ROOT = "krCycleHistoryModule";
  const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  })[char]);

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      ...options
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Research request failed.");
    return payload;
  }

  function install() {
    const page = document.getElementById("pageContent");
    if (!page || document.getElementById(ROOT)) return;
    if (!page.innerText.toLowerCase().includes("market analysis")) return;

    page.insertAdjacentHTML("beforeend", `
      <section class="kr-research" id="${ROOT}">
        <header class="kr-heading">
          <div>
            <h2>Research Cycle Lab</h2>
            <p>Run a complete evidence cycle and keep a durable, reviewable record.</p>
          </div>
          <button type="button" data-action="refresh">Refresh history</button>
        </header>
        <div class="kr-panel kr-cycle-panel">
          <div class="kr-panel-body">
            <div class="kr-controls">
              <label>Instrument
                <select id="krCycleSymbol"><option>EURUSD</option><option>XAUUSD</option></select>
              </label>
              <label>Primary timeframe
                <select id="krCycleFrame">
                  <option>M15</option><option>H1</option><option>H4</option>
                  <option>M5</option><option>M30</option><option>D1</option>
                </select>
              </label>
              <label>Context timeframes
                <select id="krCycleFrames">
                  <option value="H1,H4,D1">H1 + H4 + D1</option>
                  <option value="M15,H1,H4">M15 + H1 + H4</option>
                  <option value="M5,M15,H1">M5 + M15 + H1</option>
                </select>
              </label>
              <button type="button" data-action="run">Run research cycle</button>
            </div>
            <div id="krCycleResult" class="kr-message">No cycle has been run in this session.</div>
          </div>
        </div>
        <div class="kr-panel">
          <div class="kr-panel-body">
            <h3>Saved research history</h3>
            <div id="krCycleHistory" class="kr-message">Loading saved reports...</div>
            <div id="krCycleDetail"></div>
          </div>
        </div>
      </section>`);

    const root = document.getElementById(ROOT);
    root.addEventListener("click", async event => {
      const button = event.target.closest("[data-action], [data-cycle-id]");
      if (!button) return;
      if (button.dataset.action === "run") await runCycle(root);
      if (button.dataset.action === "refresh") await loadHistory(root);
      if (button.dataset.cycleId) await loadDetail(root, button.dataset.cycleId);
    });
    loadHistory(root);
  }

  function renderExplanation(explanation) {
    if (!explanation || typeof explanation !== "object") return "";
    const findings = Array.isArray(explanation.findings) ? explanation.findings : [];
    const items = findings.map(item =>
      '<li><strong>' + escapeHTML(item.title || "Observation") + '</strong><small>' +
      escapeHTML(item.detail || "") + '</small></li>'
    ).join("");
    const limitations = Array.isArray(explanation.limitations) ? explanation.limitations : [];
    return '<section class="kr-explanation"><h3>Research explanation</h3><p>' +
      escapeHTML(explanation.summary || "No explanation is available.") +
      '</p><ul class="kr-findings">' + (items || '<li>No additional findings were measured.</li>') +
      '</ul>' + (limitations.length ? '<h4>Evidence limitations</h4><ul class="kr-findings">' +
      limitations.map(value => '<li>' + escapeHTML(value) + '</li>').join("") + '</ul>' : '') +
      '<p class="kr-note">' + escapeHTML(explanation.disclaimer || "") + '</p></section>';
  }

  async function runCycle(root) {
    const result = root.querySelector("#krCycleResult");
    const symbol = root.querySelector("#krCycleSymbol").value;
    const timeframe = root.querySelector("#krCycleFrame").value;
    const timeframes = root.querySelector("#krCycleFrames").value;
    const params = new URLSearchParams({ limit: "300", timeframes });
    result.textContent = "Collecting available market data and evaluating evidence...";
    try {
      const report = await api(
        "/research-api/cycle/" + encodeURIComponent(symbol) + "/" +
        encodeURIComponent(timeframe) + "?" + params.toString(),
        { method: "POST" }
      );
      const persistence = report.persistence || {};
      result.innerHTML =
        '<div class="kr-result-head"><strong>' +
        escapeHTML(report.symbol + " · " + report.timeframe + " · " + report.status) +
        '</strong><span>Evidence: ' +
        escapeHTML(report.evidence?.score == null ? "Unavailable" : report.evidence.score + " / 100") +
        '</span></div><p>Cycle: <code>' + escapeHTML(report.cycle_id) +
        '</code></p><p>Snapshot: ' + escapeHTML(report.snapshot?.snapshot_status || "unknown") +
        ' · Multi-timeframe: ' + escapeHTML(report.multi_timeframe?.agreement || "unknown") +
        '</p><p>Data integrity: ' + escapeHTML(report.data_integrity?.quality_score == null ? "Unavailable" : report.data_integrity.quality_score + " / 100") +
        ' · ' + escapeHTML(report.data_integrity?.status || "unknown") + '</p><p>Saved: ' + (persistence.persisted ? "Yes" : "No") +
        (persistence.error ? " — " + escapeHTML(persistence.error) : "") +
        '</p>' + renderExplanation(report.explanation) +
        '<p class="kr-note">' + escapeHTML(report.interpretation?.note || "Research evidence only.") +
        '</p>';
      await loadHistory(root);
    } catch (error) {
      result.textContent = error.message;
      result.classList.add("kr-error");
    }
  }

  async function loadHistory(root) {
    const target = root.querySelector("#krCycleHistory");
    target.textContent = "Loading saved reports...";
    try {
      const data = await api("/research-api/cycles?limit=30");
      if (!data.items?.length) {
        target.textContent = "No saved research cycles yet.";
        return;
      }
      target.innerHTML = '<div class="kr-table-wrap"><table class="kr-table">' +
        '<thead><tr><th>Instrument</th><th>Timeframe</th><th>Status</th><th>Generated</th><th></th></tr></thead><tbody>' +
        data.items.map(item => '<tr><td>' + escapeHTML(item.symbol) +
          '</td><td>' + escapeHTML(item.timeframe) + '</td><td>' +
          escapeHTML(item.status) + '</td><td>' + escapeHTML(item.generated_at) +
          '</td><td><button type="button" data-cycle-id="' + escapeHTML(item.cycle_id) +
          '">Open report</button></td></tr>').join("") +
        '</tbody></table></div>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  async function loadDetail(root, cycleId) {
    const target = root.querySelector("#krCycleDetail");
    target.textContent = "Loading report...";
    try {
      const report = await api("/research-api/cycles/" + encodeURIComponent(cycleId));
      target.innerHTML = '<details class="kr-setup" open><summary><strong>' +
        escapeHTML(report.symbol + " · " + report.timeframe + " research report") +
        '</strong><span>' + escapeHTML(report.status) +
        '</span></summary><pre>' +
        escapeHTML(JSON.stringify(report, null, 2)) + '</pre></details>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  function start() {
    install();
    const page = document.getElementById("pageContent");
    if (page) new MutationObserver(install).observe(page, {
      childList: true, subtree: true, characterData: true
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
