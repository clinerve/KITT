
(() => {
  "use strict";

  const ROOT = "kittResearchPanels";
  let observerStarted = false;

  const escapeHTML = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#039;"
    })[char]);

  async function request(url, options = {}) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options
    });

    const payload = await response.json().catch(() => ({}));

    if (!response.ok) {
      throw new Error(payload.detail || `Request failed: ${response.status}`);
    }

    return payload;
  }

  function panel(title, description, body, id) {
    return `
      <details class="kr-panel" id="${id}">
        <summary>
          <span>
            <strong>${escapeHTML(title)}</strong>
            <small>${escapeHTML(description)}</small>
          </span>
          <span class="kr-chevron">+</span>
        </summary>
        <div class="kr-panel-body">${body}</div>
      </details>`;
  }

  function message(text, kind = "info") {
    return `<div class="kr-message kr-${kind}">${escapeHTML(text)}</div>`;
  }

  function marketAnalysisMarkup() {
    return `
      <section class="kr-research" id="${ROOT}">
        <header class="kr-heading">
          <div>
            <h2>Research Intelligence</h2>
            <p>Open a module when you need its detailed analysis.</p>
          </div>
        </header>

        <div class="kr-grid">
          ${panel(
            "Multi-timeframe agreement",
            "Compare H1, H4 and D1 direction",
            `<div class="kr-controls">
              <label>Instrument
                <select id="krMtfSymbol">
                  <option>EURUSD</option>
                  <option>XAUUSD</option>
                </select>
              </label>
              <label>Timeframes
                <select id="krMtfFrames">
                  <option value="H1,H4,D1">H1 + H4 + D1</option>
                  <option value="M15,H1,H4">M15 + H1 + H4</option>
                  <option value="M5,M15,H1">M5 + M15 + H1</option>
                </select>
              </label>
              <button id="krRunMtf">Analyse</button>
            </div>
            <div id="krMtfResult">${message("Run an analysis to load available candle data.")}</div>`,
            "krMtfPanel"
          )}

          ${panel(
            "Market-data quality",
            "Inspect candle integrity and feed freshness",
            `<div class="kr-controls">
              <label>Instrument
                <select id="krQualitySymbol">
                  <option>EURUSD</option>
                  <option>XAUUSD</option>
                </select>
              </label>
              <label>Timeframe
                <select id="krQualityFrame">
                  <option>H1</option><option>H4</option>
                  <option>M15</option><option>D1</option>
                  <option>M5</option><option>M1</option>
                </select>
              </label>
              <button id="krRunQuality">Inspect data</button>
            </div>
            <div id="krQualityResult">${message("No inspection has been run yet.")}</div>`,
            "krQualityPanel"
          )}

          ${panel(
            "Strategy version registry",
            "Review immutable strategy versions and validation status",
            `<button id="krLoadStrategies">Load strategy versions</button>
             <div id="krStrategyResult">${message("Strategy registry is ready.")}</div>`,
            "krStrategyPanel"
          )}

          ${panel(
            "Evidence scoring",
            "Score the alignment and availability of research evidence",
            `<div class="kr-controls">
              ${["trend","structure","momentum","timeframe_agreement"].map(key => `
                <label>${key.replaceAll("_", " ")}
                  <select data-evidence="${key}">
                    <option value="unknown">Unknown</option>
                    <option value="bullish">Bullish</option>
                    <option value="bearish">Bearish</option>
                    <option value="neutral">Neutral</option>
                    <option value="aligned">Aligned</option>
                  </select>
                </label>`).join("")}
              <label>Volatility
                <select data-evidence="volatility">
                  <option value="unknown">Unknown</option>
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                  <option value="low">Low</option>
                </select>
              </label>
              <label>Data quality
                <select data-evidence="data_quality">
                  <option value="unknown">Unknown</option>
                  <option value="healthy">Healthy</option>
                  <option value="warning">Warning</option>
                  <option value="failed">Failed</option>
                </select>
              </label>
              <button id="krRunEvidence">Calculate score</button>
            </div>
            <div id="krEvidenceResult">${message("The score is not a win probability.")}</div>`,
            "krEvidencePanel"
          )}
        </div>
      </section>`;
  }

  function setupsMarkup() {
    return `
      <section class="kr-research" id="${ROOT}">
        <header class="kr-heading">
          <div>
            <h2>Research Setup Lifecycle</h2>
            <p>Review setup status and its recorded history.</p>
          </div>
          <button id="krLoadSetups">Refresh setups</button>
        </header>
        <div id="krSetupResult">${message("Load recorded research setups to view their status.")}</div>
      </section>`;
  }

  function renderMultiTimeframe(data) {
    const results = Object.entries(data.results || {});
    return `
      <div class="kr-result-head">
        <strong>${escapeHTML(data.symbol)} — ${escapeHTML(data.agreement)}</strong>
        <span>${data.timeframes_available}/${data.timeframes_requested} timeframes available</span>
      </div>
      <div class="kr-result-grid">
        ${results.map(([frame, result]) => `
          <article class="kr-stat">
            <small>${escapeHTML(frame)}</small>
            <strong>${escapeHTML(result.direction || "unavailable")}</strong>
            <span>${escapeHTML(result.status)}</span>
            ${result.last_close !== undefined
              ? `<span>Last close: ${escapeHTML(result.last_close)}</span>` : ""}
            ${result.reason ? `<span>${escapeHTML(result.reason)}</span>` : ""}
          </article>`).join("")}
      </div>
      <p class="kr-note">${escapeHTML(data.note || "")}</p>`;
  }

  function renderQuality(data) {
    return `
      <div class="kr-result-head">
        <strong>Quality: ${escapeHTML(data.status)}</strong>
        <span>${escapeHTML(data.candle_count)} candles checked</span>
      </div>
      <div class="kr-result-grid">
        ${[
          ["Malformed rows", data.malformed_count],
          ["Duplicate timestamps", data.duplicate_count],
          ["Possible gaps", data.possible_gap_count],
          ["Latest candle age (seconds)", data.latest_age_seconds ?? "Unavailable"]
        ].map(([label, value]) => `
          <article class="kr-stat">
            <small>${escapeHTML(label)}</small>
            <strong>${escapeHTML(value ?? 0)}</strong>
          </article>`).join("")}
      </div>
      ${[...(data.errors || []), ...(data.warnings || [])].length
        ? `<ul class="kr-findings">${[...(data.errors || []), ...(data.warnings || [])]
            .map(item => `<li>${escapeHTML(item)}</li>`).join("")}</ul>`
        : message("No quality warnings were reported.", "success")}
    `;
  }

  async function loadMultiTimeframe() {
    const result = document.getElementById("krMtfResult");
    result.innerHTML = message("Analysing stored candles...");
    try {
      const symbol = document.getElementById("krMtfSymbol").value;
      const frames = document.getElementById("krMtfFrames").value;
      const data = await request(
        `/research-api/multi-timeframe/${encodeURIComponent(symbol)}?timeframes=${encodeURIComponent(frames)}`
      );
      result.innerHTML = renderMultiTimeframe(data);
    } catch (error) {
      result.innerHTML = message(error.message, "error");
    }
  }

  async function loadQuality() {
    const result = document.getElementById("krQualityResult");
    result.innerHTML = message("Inspecting stored candles...");
    try {
      const symbol = document.getElementById("krQualitySymbol").value;
      const frame = document.getElementById("krQualityFrame").value;
      const data = await request(
        `/research-api/data-quality/${encodeURIComponent(symbol)}/${encodeURIComponent(frame)}`
      );
      result.innerHTML = renderQuality(data);
    } catch (error) {
      result.innerHTML = message(error.message, "error");
    }
  }

  async function loadStrategies() {
    const result = document.getElementById("krStrategyResult");
    result.innerHTML = message("Loading strategy registry...");
    try {
      const data = await request("/research-api/strategies");
      if (!data.items?.length) {
        result.innerHTML = message("No strategy versions have been registered yet.");
        return;
      }

      result.innerHTML = `<div class="kr-table-wrap"><table class="kr-table">
        <thead><tr><th>Strategy</th><th>Version</th><th>Status</th><th>Fingerprint</th></tr></thead>
        <tbody>${data.items.map(item => `
          <tr>
            <td>${escapeHTML(item.strategy_name)}</td>
            <td>${escapeHTML(item.version)}</td>
            <td>${escapeHTML(item.status)}</td>
            <td><code>${escapeHTML((item.fingerprint || "").slice(0, 16))}…</code></td>
          </tr>`).join("")}</tbody>
      </table></div>`;
    } catch (error) {
      result.innerHTML = message(error.message, "error");
    }
  }

  async function loadEvidence() {
    const result = document.getElementById("krEvidenceResult");
    const payload = {};
    document.querySelectorAll("[data-evidence]").forEach(select => {
      payload[select.dataset.evidence] = select.value;
    });

    result.innerHTML = message("Calculating evidence alignment...");
    try {
      const data = await request("/research-api/evidence-score", {
        method: "POST",
        body: JSON.stringify(payload)
      });

      result.innerHTML = `
        <div class="kr-result-head">
          <strong>${data.score === null ? "Not enough evidence" : `${escapeHTML(data.score)} / 100`}</strong>
          <span>${escapeHTML(data.label)}</span>
        </div>
        <p>Evidence coverage: ${escapeHTML(data.coverage_percent)}%</p>
        <p class="kr-note">${escapeHTML(data.warning)}</p>`;
    } catch (error) {
      result.innerHTML = message(error.message, "error");
    }
  }

  async function loadSetups() {
    const result = document.getElementById("krSetupResult");
    result.innerHTML = message("Loading research setups...");
    try {
      const data = await request("/research-api/setups");
      if (!data.items?.length) {
        result.innerHTML = message("No setups have been recorded yet.");
        return;
      }

      const activeItems = data.items.filter(item =>
        ["BUY", "SELL"].includes(String(item.direction || "").toUpperCase()) &&
        !["WAIT", "EXPIRED"].includes(String(item.status || "").toUpperCase())
      );
      if (!activeItems.length) {
        result.innerHTML = message("No current BUY or SELL setups. Expired and WAIT records are not retained in this catalogue.");
        return;
      }
      result.innerHTML = activeItems.map(item => {
        const setup = item.setup || {};
        const fmt = value => value == null || !Number.isFinite(Number(value)) || Number(value) <= 0
          ? "—" : Number(value).toFixed(5);
        const reasons = Array.isArray(setup.reasoning) ? setup.reasoning : [];
        return `
        <details class="kr-setup">
          <summary>
            <strong>${escapeHTML(item.symbol)} · ${escapeHTML(item.direction)}</strong>
            <span>${escapeHTML(item.status)} · ${escapeHTML(item.timeframe)}</span>
          </summary>
          <div class="kr-result-grid">
            <article class="kr-stat"><small>Entry</small><strong>${fmt(setup.entry_price)}</strong></article>
            <article class="kr-stat"><small>Stop loss</small><strong>${fmt(setup.stop_loss)}</strong></article>
            <article class="kr-stat"><small>Take profit 1</small><strong>${fmt(setup.target_1)}</strong></article>
            <article class="kr-stat"><small>Take profit 2</small><strong>${fmt(setup.target_2)}</strong></article>
            <article class="kr-stat"><small>Take profit 3</small><strong>${fmt(setup.target_3)}</strong></article>
            <article class="kr-stat"><small>Rule score</small><strong>${setup.score == null ? "—" : escapeHTML(setup.score) + "/100"}</strong></article>
          </div>
          <p class="kr-note">Created ${escapeHTML(new Date(item.created_at).toLocaleString())} · Updated ${escapeHTML(new Date(item.updated_at).toLocaleString())}</p>
          ${reasons.length ? '<h4>Research evidence</h4><ul class="kr-findings">' + reasons.map(reason => '<li>' + escapeHTML(reason) + '</li>').join("") + '</ul>' : ''}
          <button data-setup-events="${escapeHTML(item.setup_id)}">View status history</button>
          <div id="krEvents-${escapeHTML(item.setup_id)}"></div>
        </details>`;
      }).join("");
    } catch (error) {
      result.innerHTML = message(error.message, "error");
    }
  }

  async function loadSetupEvents(setupId) {
    const target = document.getElementById(`krEvents-${setupId}`);
    if (!target) return;

    try {
      const data = await request(
        `/research-api/setups/${encodeURIComponent(setupId)}/events`
      );
      target.innerHTML = `<div class="kr-event-list">
        ${(data.items || []).map(event => `
          <article class="kr-event">
            <strong>${escapeHTML(event.new_status || "Status updated")}</strong>
            <p>${escapeHTML(event.reason || "Research lifecycle event")}</p>
            <small>${event.created_at ? escapeHTML(new Date(event.created_at).toLocaleString()) : "Time unavailable"}</small>
          </article>`).join("")}
      </div>`;
    } catch (error) {
      target.innerHTML = message(error.message, "error");
    }
  }

  function bind(root) {
    if (!root || root.dataset.bound === "true") return;
    root.dataset.bound = "true";

    root.querySelector("#krRunMtf")?.addEventListener("click", loadMultiTimeframe);
    root.querySelector("#krRunQuality")?.addEventListener("click", loadQuality);
    root.querySelector("#krLoadStrategies")?.addEventListener("click", loadStrategies);
    root.querySelector("#krRunEvidence")?.addEventListener("click", loadEvidence);
    root.querySelector("#krLoadSetups")?.addEventListener("click", loadSetups);

    root.addEventListener("click", event => {
      const button = event.target.closest("[data-setup-events]");
      if (button) loadSetupEvents(button.dataset.setupEvents);
    });
  }

  function install() {
    const page = document.getElementById("pageContent");
    if (!page) return;

    const text = page.innerText.toLowerCase();
    const isAnalysis = text.includes("market analysis");
    if (!isAnalysis) return;

    const existing = document.getElementById(ROOT);
    if (existing) return;

    page.insertAdjacentHTML(
      "beforeend",
      marketAnalysisMarkup()
    );

    bind(document.getElementById(ROOT));
    loadMultiTimeframe();
    loadQuality();
  }

  function start() {
    install();
    const page = document.getElementById("pageContent");
    if (!page || observerStarted) return;

    observerStarted = true;
    new MutationObserver(install).observe(page, {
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
