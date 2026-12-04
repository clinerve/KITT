
(() => {
  "use strict";

  const ROOT = "kittOrchestrator";
  let observer = null;

  const esc = value =>
    String(value ?? "").replace(/[&<>"']/g, char => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;",
      '"': "&quot;", "'": "&#039;"
    })[char]);

  async function api(url, options = {}) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options
    });

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || `HTTP ${response.status}`);
    }
    return data;
  }

  function message(text, kind = "info") {
    return `<div class="ko-message ko-${kind}">${esc(text)}</div>`;
  }

  function markup() {
    return `
      <section class="ko-shell" id="${ROOT}">
        <header class="ko-header">
          <div>
            <h2>KITT Intelligence Engine</h2>
            <p>One coordinated market-research cycle</p>
          </div>
          <span class="ko-tag">RESEARCH MODE</span>
        </header>

        <div class="ko-controls">
          <label>Instrument
            <select id="koSymbol">
              <option>EURUSD</option>
              <option>XAUUSD</option>
            </select>
          </label>

          <label>Primary timeframe
            <select id="koTimeframe">
              <option>H1</option><option>H4</option>
              <option>M15</option><option>M30</option>
              <option>M5</option><option>M1</option>
              <option>D1</option><option>W1</option>
            </select>
          </label>

          <label>Candle limit
            <select id="koLimit">
              <option value="100">100</option>
              <option value="300" selected>300</option>
              <option value="500">500</option>
              <option value="1000">1,000</option>
              <option value="2000">2,000</option>
            </select>
          </label>

          <button id="koRun">Run research cycle</button>
        </div>

        <div id="koResult">
          ${message("No research cycle has been started yet.")}
        </div>

        <div class="ko-history">
          <div class="ko-history-head">
            <h3>Recent research runs</h3>
            <button id="koRefresh">Refresh history</button>
          </div>
          <div id="koHistory">${message("History has not been loaded.")}</div>
        </div>

        <div class="ko-runtime">
          <div class="ko-history-head">
            <h3>Runtime status</h3>
            <button id="koRuntimeRefresh">Check runtime</button>
          </div>
          <div id="koRuntime">${message("Runtime status not checked.")}</div>
        </div>
      </section>`;
  }

  function renderRun(data) {
    const modules = data.modules || {};

    const cards = Object.entries(modules).map(([name, item]) => {
      const status = item.status || "reported";
      const detail = item.message ||
        item.reason ||
        item.agreement ||
        item.candle_count ||
        "Module returned a result.";

      return `
        <details class="ko-module">
          <summary>
            <strong>${esc(name.replaceAll("_", " "))}</strong>
            <span class="ko-status">${esc(status)}</span>
          </summary>
          <pre>${esc(JSON.stringify(item, null, 2))}</pre>
        </details>`;
    }).join("");

    return `
      <div class="ko-run-summary">
        <div>
          <small>Overall status</small>
          <strong>${esc(data.status)}</strong>
        </div>
        <div>
          <small>Instrument</small>
          <strong>${esc(data.symbol)}</strong>
        </div>
        <div>
          <small>Timeframe</small>
          <strong>${esc(data.timeframe)}</strong>
        </div>
        <div>
          <small>Duration</small>
          <strong>${esc(data.duration_ms)} ms</strong>
        </div>
      </div>
      <p class="ko-run-id">Run ID: <code>${esc(data.run_id)}</code></p>
      <div class="ko-modules">${cards}</div>
      ${data.errors?.length
        ? `<div class="ko-errors"><strong>Warnings / errors</strong>
          <ul>${data.errors.map(e => `<li>${esc(e)}</li>`).join("")}</ul>
        </div>` : ""}
      <p class="ko-policy">
        Research-only cycle. No broker orders or automatic position opening.
      </p>`;
  }

  async function runCycle() {
    const target = document.getElementById("koResult");
    target.innerHTML = message("KITT is running its research modules...");

    const payload = {
      symbol: document.getElementById("koSymbol").value,
      timeframe: document.getElementById("koTimeframe").value,
      limit: Number(document.getElementById("koLimit").value)
    };

    try {
      const data = await api("/orchestrator-api/run", {
        method: "POST",
        body: JSON.stringify(payload)
      });

      target.innerHTML = renderRun(data);
      await loadHistory();
      await loadRuntime();
    } catch (error) {
      target.innerHTML = message(error.message, "error");
    }
  }

  async function loadHistory() {
    const target = document.getElementById("koHistory");
    if (!target) return;

    target.innerHTML = message("Loading research history...");

    try {
      const data = await api("/orchestrator-api/runs?limit=20");

      if (!data.items?.length) {
        target.innerHTML = message("No research runs recorded yet.");
        return;
      }

      target.innerHTML = `
        <div class="ko-table-wrap">
          <table class="ko-table">
            <thead>
              <tr><th>Instrument</th><th>Timeframe</th>
              <th>Status</th><th>Started</th><th>Duration</th></tr>
            </thead>
            <tbody>
              ${data.items.map(item => `
                <tr>
                  <td>${esc(item.symbol)}</td>
                  <td>${esc(item.timeframe)}</td>
                  <td>${esc(item.status)}</td>
                  <td>${esc(item.started_at)}</td>
                  <td>${esc(item.duration_ms)} ms</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>`;
    } catch (error) {
      target.innerHTML = message(error.message, "error");
    }
  }

  async function loadRuntime() {
    const target = document.getElementById("koRuntime");
    if (!target) return;

    target.innerHTML = message("Checking runtime dependencies...");

    try {
      const data = await api("/runtime-api/health");
      target.innerHTML = `
        <div class="ko-run-summary">
          <div><small>System</small><strong>${esc(data.system)}</strong></div>
          <div><small>Status</small><strong>${esc(data.status)}</strong></div>
          <div><small>Uptime</small><strong>${esc(data.runtime_seconds)} s</strong></div>
        </div>
        <pre>${esc(JSON.stringify(data.modules, null, 2))}</pre>`;
    } catch (error) {
      target.innerHTML = message(error.message, "error");
    }
  }

  function bind(root) {
    if (!root || root.dataset.bound === "true") return;
    root.dataset.bound = "true";

    root.querySelector("#koRun")?.addEventListener("click", runCycle);
    root.querySelector("#koRefresh")?.addEventListener("click", loadHistory);
    root.querySelector("#koRuntimeRefresh")?.addEventListener("click", loadRuntime);

    loadHistory();
    loadRuntime();
  }

  function install() {
    const page = document.getElementById("pageContent");
    if (!page) return;

    const text = page.innerText.toLowerCase();
    if (!text.includes("overview")) return;
    if (document.getElementById(ROOT)) return;

    page.insertAdjacentHTML("beforeend", markup());
    bind(document.getElementById(ROOT));
  }

  function start() {
    install();

    const page = document.getElementById("pageContent");
    if (!page || observer) return;

    observer = new MutationObserver(install);
    observer.observe(page, {
      childList: true,
      subtree: true,
      characterData: true
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
