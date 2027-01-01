
(() => {
  "use strict";

  const ROOT_ID = "kittFeedMonitor";
  let observer = null;

  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#039;"
    })[char]);

  async function api(url, options = {}) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options
    });

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || `Request failed: ${response.status}`);
    }
    return data;
  }

  function message(text, type = "info") {
    return `<div class="kf-message kf-${type}">${esc(text)}</div>`;
  }

  function markup() {
    return `
      <section class="kf-container" id="${ROOT_ID}">
        <header class="kf-header">
          <div>
            <h3>Market Feed Monitor</h3>
            <p>Provider connectivity and ingestion health. Candle freshness is evaluated separately against market-session state.</p>
          </div>
          <button id="kfRefresh">Refresh status</button>
        </header>

        <div class="kf-provider" id="kfProvider">
          ${message("Checking provider configuration...")}
        </div>

        <div class="kf-ingest">
          <label>Instrument
            <select id="kfSymbol">
              <option>EURUSD</option>
              <option>XAUUSD</option>
            </select>
          </label>

          <label>Timeframe
            <select id="kfTimeframe">
              <option>H1</option>
              <option>H4</option>
              <option>M15</option>
              <option>M30</option>
              <option>M5</option>
              <option>M1</option>
              <option>D1</option>
              <option>W1</option>
            </select>
          </label>

          <label>Candle count
            <select id="kfLimit">
              <option value="100">100</option>
              <option value="300" selected>300</option>
              <option value="500">500</option>
              <option value="1000">1,000</option>
              <option value="2000">2,000</option>
            </select>
          </label>

          <button id="kfIngest">Request data ingestion</button>
        </div>

        <div id="kfIngestResult">
          ${message("No ingestion request has been made in this session.")}
        </div>

        <h4>Latest feed records</h4>
        <div id="kfFeedRecords">
          ${message("Feed records have not been loaded.")}
        </div>
      </section>`;
  }

  function renderProvider(items) {
    const target = document.getElementById("kfProvider");
    if (!target) return;

    target.innerHTML = (items || []).map(item => `
      <div class="kf-provider-row">
        <strong>${esc(item.provider)}</strong>
        <span class="kf-status">${esc(item.status)}</span>
        <p>${esc(item.message)}</p>
        <small>
          Configured: ${item.configured ? "Yes" : "No"}
        </small>
      </div>
    `).join("") || message("No providers are registered.");
  }

  function renderRecords(records) {
    const target = document.getElementById("kfFeedRecords");
    if (!target) return;

    if (!records?.length) {
      target.innerHTML = message("No feed records have been recorded yet.");
      return;
    }

    target.innerHTML = `
      <div class="kf-table-wrap">
        <table class="kf-table">
          <thead>
            <tr>
              <th>Instrument</th>
              <th>Timeframe</th>
              <th>Provider</th>
              <th>Ingestion status</th>
              <th>Candles</th>
              <th>Latest candle</th>
              <th>Checked</th>
            </tr>
          </thead>
          <tbody>
            ${records.map(item => `
              <tr>
                <td>${esc(item.symbol)}</td>
                <td>${esc(item.timeframe)}</td>
                <td>${esc(item.provider)}</td>
                <td class="kf-status-cell kf-status-${["healthy", "warning", "failed"].includes(String(item.status || "").toLowerCase()) ? String(item.status).toLowerCase() : "unknown"}">${esc(item.status)}</td>
                <td>${esc(item.received_count)}</td>
                <td>${esc(item.latest_timestamp || "Unavailable")}</td>
                <td>${esc(item.checked_at)}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>`;
  }

  async function refresh() {
    const providerTarget = document.getElementById("kfProvider");
    const recordsTarget = document.getElementById("kfFeedRecords");

    if (providerTarget) {
      providerTarget.innerHTML = message("Loading provider status...");
    }

    try {
      const [providers, status] = await Promise.all([
        api("/feed-api/providers"),
        api("/feed-api/status")
      ]);

      renderProvider(providers.items);
      renderRecords(status.feeds);
    } catch (error) {
      if (providerTarget) {
        providerTarget.innerHTML = message(error.message, "error");
      }
      if (recordsTarget) {
        recordsTarget.innerHTML = message("Unable to load feed records.", "error");
      }
    }
  }

  async function ingest() {
    const target = document.getElementById("kfIngestResult");
    if (!target) return;

    target.innerHTML = message("Requesting market data from configured provider...");

    const payload = {
      symbol: document.getElementById("kfSymbol").value,
      timeframe: document.getElementById("kfTimeframe").value,
      limit: Number(document.getElementById("kfLimit").value),
      provider: "http_json"
    };

    try {
      const result = await api("/feed-api/ingest", {
        method: "POST",
        body: JSON.stringify(payload)
      });

      target.innerHTML = `
        <div class="kf-result">
          <strong>Ingestion: ${esc(result.status)}</strong>
          <p>${esc(result.symbol)} · ${esc(result.timeframe)}</p>
          <p>Received: ${esc(result.received_candles)} candles</p>
          <p>Latest candle: ${esc(result.latest_timestamp)}</p>
          <p>Duration: ${esc(result.duration_ms)} ms</p>
          <p>Data quality: ${esc(result.quality.status)}</p>
        </div>`;

      await refresh();
    } catch (error) {
      target.innerHTML = message(error.message, "error");
      await refresh();
    }
  }

  function bind(root) {
    if (!root || root.dataset.bound === "true") return;
    root.dataset.bound = "true";

    root.querySelector("#kfRefresh")?.addEventListener("click", refresh);
    root.querySelector("#kfIngest")?.addEventListener("click", ingest);

    refresh();
  }

  function install() {
    const page = document.getElementById("pageContent");
    if (!page) return;

    const pageText = page.innerText.toLowerCase();
    if (!pageText.includes("market monitor")) return;
    if (document.getElementById(ROOT_ID)) return;

    page.insertAdjacentHTML("beforeend", markup());
    bind(document.getElementById(ROOT_ID));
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
