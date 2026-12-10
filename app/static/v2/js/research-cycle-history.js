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
        <div class="kr-panel" id="krReplayPanel">
          <div class="kr-panel-body">
            <h3>Historical Data Replay</h3>
            <p class="kr-note">Chronological research replay with separate training, validation and test periods. Future candles are withheld from each replay step.</p>
            <div class="kr-controls">
              <label>Data source <input id="krReplaySource" type="text" maxlength="100" placeholder="Exact imported source name"></label>
              <label>Dataset candles <select id="krReplayLimit"><option value="1000">1,000</option><option value="3000">3,000</option><option value="5000" selected>5,000</option><option value="10000">10,000</option></select></label>
              <button type="button" data-action="replay-manifest">Build replay manifest</button>
              <button type="button" data-action="replay-evaluate">Evaluate all partitions</button>
            </div>
            <div id="krReplayManifest" class="kr-message">Choose the exact imported data source to prepare a replay.</div>
            <div id="krReplayEvaluation" class="kr-message">Partition evaluation has not been run.</div>
            <div class="kr-panel"><h4>Saved experiment registry</h4><div id="krExperimentHistory" class="kr-message">Loading saved experiments...</div><div id="krExperimentDetail"></div></div>
            <div id="krReplayStep"></div>
          </div>
        </div>
      </section>`);

    const root = document.getElementById(ROOT);
    root.addEventListener("click", async event => {
      const button = event.target.closest("[data-action], [data-cycle-id], [data-replay-partition], [data-replay-next], [data-govern-experiment-id]");
      if (!button) return;
      if (button.dataset.action === "run") await runCycle(root);
      if (button.dataset.action === "refresh") await loadHistory(root);
      if (button.dataset.action === "replay-manifest") await loadReplayManifest(root);
      if (button.dataset.action === "replay-evaluate") await evaluateReplay(root);
      if (button.dataset.action === "experiment-refresh") await loadExperimentHistory(root);
      if (button.dataset.action === "experiment-compare") await compareSelectedExperiments(root);
      if (button.dataset.action === "experiment-compare-regimes") await compareSelectedRegimes(root);
      if (button.dataset.governExperimentId) await governExperiment(root, button.dataset.governExperimentId);
      if (button.dataset.experimentId) await loadExperimentDetail(root, button.dataset.experimentId);
      if (button.dataset.replayPartition) await startReplay(root, button.dataset.replayPartition, Number(button.dataset.cursor));
      if (button.dataset.replayNext) await advanceReplay(root);
      if (button.dataset.cycleId) await loadDetail(root, button.dataset.cycleId);
    });
    loadHistory(root);
    loadExperimentHistory(root);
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


  async function loadReplayManifest(root) {
    const target = root.querySelector("#krReplayManifest");
    const source = root.querySelector("#krReplaySource").value.trim();
    const symbol = root.querySelector("#krCycleSymbol").value;
    const timeframe = root.querySelector("#krCycleFrame").value;
    const limit = root.querySelector("#krReplayLimit").value;
    if (!source) {
      target.textContent = "Enter the exact source label used when importing this dataset.";
      target.classList.add("kr-error");
      return;
    }
    target.textContent = "Validating dataset and preparing chronological partitions...";
    const params = new URLSearchParams({symbol, timeframe, source, limit});
    try {
      const report = await api("/research/replay/manifest?" + params.toString());
      root.dataset.replaySymbol = symbol;
      root.dataset.replayTimeframe = timeframe;
      root.dataset.replaySource = source;
      root.dataset.replayLimit = limit;
      target.innerHTML = '<p><strong>Dataset:</strong> ' + escapeHTML(report.dataset.candle_count) +
        ' candles · ' + escapeHTML(report.dataset.period_start) + ' to ' + escapeHTML(report.dataset.period_end) +
        '</p><p><strong>Fingerprint:</strong> <code>' + escapeHTML(report.dataset_fingerprint) + '</code></p>' +
        '<div class="kr-grid">' + Object.entries(report.split.partitions).map(([name, part]) =>
          '<article class="kr-stat"><small>' + escapeHTML(name.toUpperCase()) + '</small><strong>' +
          escapeHTML(part.candle_count) + ' candles</strong><span>' + escapeHTML(part.period_start) +
          ' → ' + escapeHTML(part.period_end) + '</span><button type="button" data-replay-partition="' +
          escapeHTML(name) + '" data-cursor="' + escapeHTML(part.start_index) + '">Start ' +
          escapeHTML(name) + ' replay</button></article>').join("") + '</div>' +
        '<p class="kr-note">Warm-up candles provide historical context only and are excluded from each partition’s scored range. Splits are chronological and never shuffled.</p>';
      root.querySelector("#krReplayStep").innerHTML = "";
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  async function startReplay(root, partition, cursor) {
    root.dataset.replayPartition = partition;
    root.dataset.replayCursor = String(cursor);
    await renderReplayStep(root);
  }

  async function advanceReplay(root) {
    const next = Number(root.dataset.replayNextCursor);
    if (!Number.isInteger(next)) return;
    root.dataset.replayCursor = String(next);
    await renderReplayStep(root);
  }

  async function renderReplayStep(root) {
    const target = root.querySelector("#krReplayStep");
    const params = new URLSearchParams({
      symbol: root.dataset.replaySymbol,
      timeframe: root.dataset.replayTimeframe,
      source: root.dataset.replaySource,
      partition: root.dataset.replayPartition,
      cursor: root.dataset.replayCursor,
      limit: root.dataset.replayLimit,
      lookback: "100"
    });
    target.textContent = "Loading next chronological candle...";
    try {
      const step = await api("/research/replay/step?" + params.toString());
      root.dataset.replayNextCursor = step.next_cursor == null ? "" : String(step.next_cursor);
      const candle = step.current_candle;
      target.innerHTML = '<section class="kr-explanation"><h3>' +
        escapeHTML(step.partition.toUpperCase()) + ' replay · candle ' +
        escapeHTML(step.scored_candle_count) + '</h3><p>' + escapeHTML(candle.timestamp) +
        '</p><div class="kr-grid">' +
        [['Open', candle.open], ['High', candle.high], ['Low', candle.low], ['Close', candle.close]].map(([label, value]) =>
          '<div class="kr-stat"><small>' + label + '</small><strong>' + escapeHTML(value) + '</strong></div>').join("") +
        '</div><p class="kr-note">Context candles visible: ' + escapeHTML(step.context_count) +
        ' · Future data exposed: No · Execution: Disabled</p>' +
        (step.has_next ? '<button type="button" data-replay-next="1">Advance one candle</button>' :
          '<p><strong>Partition complete.</strong> No further candles remain in this segment.</p>') +
        '</section>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }


  function renderStatisticalAssessment(assessment, stability) {
    if (!assessment) return '<p class="kr-note">Statistical assessment unavailable.</p>';
    const interval = assessment.win_rate_confidence_interval;
    const meanInterval = assessment.average_net_pnl_confidence_interval;
    const windows = Array.isArray(stability?.windows) ? stability.windows : [];
    return '<details class="kr-setup"><summary>Statistical confidence · ' +
      escapeHTML(assessment.sample_grade) + ' · ' + escapeHTML(assessment.observations) +
      ' observations</summary><p>Win rate: ' +
      escapeHTML(assessment.win_rate_percent == null ? "—" : assessment.win_rate_percent + "%") +
      ' · 95% Wilson interval: ' +
      escapeHTML(interval ? interval.lower_percent + "%–" + interval.upper_percent + "%" : "Unavailable") +
      '</p><p>Average net P/L: ' + escapeHTML(assessment.average_net_pnl ?? "—") +
      ' · 95% interval: ' +
      escapeHTML(meanInterval ? meanInterval.lower + " to " + meanInterval.upper : "Unavailable") +
      '</p><p><strong>Sample interpretation:</strong> ' + escapeHTML(assessment.interpretation) +
      '</p><p><strong>Chronological stability:</strong> ' +
      escapeHTML(stability?.status || "unavailable") + ' · Positive windows: ' +
      escapeHTML(stability?.positive_windows ?? 0) + ' / ' +
      escapeHTML(stability?.windows_required ?? 0) + '</p>' +
      (windows.length ? '<ul>' + windows.map(item => '<li>Window ' +
        escapeHTML(item.window) + ': ' + escapeHTML(item.observations) +
        ' observations · Net P/L ' + escapeHTML(item.net_pnl) +
        ' · ' + (item.positive_net_pnl ? 'positive' : 'not positive') +
        '</li>').join("") + '</ul>' : '') +
      '<p class="kr-note">' + escapeHTML((assessment.limitations || []).join(" ")) +
      ' ' + escapeHTML(stability?.warning || "") + '</p></details>';
  }

  function renderCostStress(assessment) {
    if (!assessment) return '<p class="kr-note">Cost stress assessment unavailable.</p>';
    const rows = (assessment.scenarios || []).map(item =>
      '<tr><td>' + escapeHTML(item.name) + '</td><td>' +
      escapeHTML(item.trade_count) + '</td><td>' +
      escapeHTML(item.net_pnl) + '</td><td>' +
      escapeHTML(item.net_pnl_delta_vs_baseline) + '</td><td>' +
      escapeHTML(item.total_costs) + '</td><td>' +
      escapeHTML(item.max_drawdown) + '</td></tr>'
    ).join("");
    return '<details class="kr-setup"><summary>Transaction-cost stress · ' +
      escapeHTML(assessment.sensitivity) + '</summary>' +
      '<p class="kr-note">Same historical signal sequence, with spread and slippage multiplied together. No strategy parameters are changed.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Scenario</th><th>Trades</th><th>Net P/L</th><th>Δ vs baseline</th><th>Costs</th><th>Drawdown</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="6">No stress scenarios available.</td></tr>') +
      '</tbody></table></div>' +
      (assessment.sample_warning ? '<p class="kr-note">' + escapeHTML(assessment.sample_warning) + '</p>' : '') +
      '<p class="kr-note">' + escapeHTML(assessment.interpretation || "") + '</p></details>';
  }

  function renderRegimeAttribution(attribution) {
    if (!attribution) return '<p class="kr-note">Regime attribution unavailable.</p>';
    const groups = attribution.by_regime_and_volatility || {};
    const rows = Object.entries(groups).map(([name, metrics]) =>
      '<tr><td>' + escapeHTML(name) + '</td><td>' + escapeHTML(metrics.trade_count) +
      '</td><td>' + escapeHTML(metrics.win_rate == null ? "—" : metrics.win_rate + "%") +
      '</td><td>' + escapeHTML(metrics.net_pnl) + '</td><td>' +
      escapeHTML(metrics.sample_status) + '</td></tr>'
    ).join("");
    return '<details class="kr-setup"><summary>Market regime attribution · ' +
      escapeHTML(attribution.classified_trades || 0) + ' classified trades</summary>' +
      '<p class="kr-note">Regime is measured at signal-candle close using only prior candles. ' +
      escapeHTML(attribution.unclassified_trades || 0) + ' trades could not be classified.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Regime / volatility</th>' +
      '<th>Trades</th><th>Win rate</th><th>Net P/L</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No classified trades in this partition.</td></tr>') +
      '</tbody></table></div><p class="kr-note">' + escapeHTML(attribution.disclaimer || "") +
      '</p></details>';
  }

  function renderRegimeRobustness(assessment) {
    if (!assessment) return '<p class="kr-note">Regime robustness assessment unavailable.</p>';
    const rows = (assessment.groups || []).map(group =>
      '<tr><td>' + escapeHTML(group.name) + '</td><td>' +
      escapeHTML(group.trade_count) + '</td><td>' +
      escapeHTML(group.net_pnl) + '</td><td>' +
      escapeHTML(group.sample_status) + '</td></tr>'
    ).join("");
    return '<details class="kr-setup"><summary>Regime robustness · ' +
      escapeHTML(assessment.status) + '</summary>' +
      '<p class="kr-note">Eligible groups: ' + escapeHTML(assessment.eligible_group_count) +
      ' / ' + escapeHTML(assessment.observed_group_count) +
      ' · Positive groups: ' + escapeHTML(assessment.positive_groups) +
      ' · Negative groups: ' + escapeHTML(assessment.negative_groups) +
      ' · Flat groups: ' + escapeHTML(assessment.flat_groups) + '</p>' +
      '<p class="kr-note">Positive-group consistency: ' +
      escapeHTML(assessment.positive_group_consistency_percent == null ? "—" : assessment.positive_group_consistency_percent + "%") +
      ' · Largest positive-group share: ' +
      escapeHTML(assessment.largest_positive_group_share_percent == null ? "—" : assessment.largest_positive_group_share_percent + "%") +
      '</p><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Regime / volatility</th><th>Trades</th><th>Net P/L</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="4">No regime groups available.</td></tr>') +
      '</tbody></table></div><ul>' +
      (assessment.limitations || []).map(note => '<li>' + escapeHTML(note) + '</li>').join("") +
      '</ul></details>';
  }

  function renderEventSequences(analysis) {
    if (!analysis) return '<p class="kr-note">Historical event sequencing unavailable.</p>';
    const rows = (analysis.sequences || []).map(item =>
      '<tr><td><code>' + escapeHTML(item.sequence) + '</code></td><td>' +
      escapeHTML(item.event_count) + '</td><td>' +
      escapeHTML(item.completed_sweep_outcomes) + '</td><td>' +
      escapeHTML(item.sample_status) + '</td></tr>'
    ).join('');
    const observations = (analysis.observations || []).slice(-20).reverse().map(item =>
      '<tr><td>' + escapeHTML(item.sweep_timestamp || item.sweep_index) + '</td><td>' +
      escapeHTML(item.preceding_volatility_from && item.preceding_volatility_to
        ? item.preceding_volatility_from + ' → ' + item.preceding_volatility_to
        : 'No recent transition') + '</td><td>' +
      escapeHTML(item.swept_side) + '</td><td>' +
      escapeHTML(item.subsequent_break_direction) + '</td><td>' +
      escapeHTML(item.sweep_outcome) + '</td></tr>'
    ).join('');
    return '<details class="kr-setup"><summary>Historical event sequences · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.sweep_event_count ?? 0) +
      ' sequences observed</summary><p class="kr-note">Regime transitions are measured before the sweep; structural breaks must occur afterward. Sweep outcomes are fixed-horizon retrospective labels.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Sequence key</th><th>Events</th><th>Completed outcomes</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="4">No event sequences available.</td></tr>') +
      '</tbody></table></div><h4>Recent sequence observations</h4><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Sweep time</th><th>Prior volatility transition</th><th>Sweep side</th><th>Later break</th><th>Sweep outcome</th></tr></thead><tbody>' +
      (observations || '<tr><td colspan="5">No observations.</td></tr>') +
      '</tbody></table></div><p class="kr-note">' +
      escapeHTML(analysis.interpretation || '') + '</p><p class="kr-note">' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderEventConfluence(analysis) {
    if (!analysis) return '<p class="kr-note">Event confluence analysis unavailable.</p>';
    const labels = {
      sweep_only: 'Sweep only',
      sweep_plus_aligned_break: 'Sweep + aligned structural break',
      sweep_plus_opposing_break: 'Sweep + opposing structural break',
      sweep_plus_unclassified_break: 'Sweep + unclassified structural break'
    };
    const rows = Object.entries(analysis.groups || {}).map(([name, group]) =>
      '<tr><td>' + escapeHTML(labels[name] || name) + '</td><td>' +
      escapeHTML(group.event_count ?? 0) + '</td><td>' +
      escapeHTML(group.reclaimed ?? 0) + '</td><td>' +
      escapeHTML(group.not_reclaimed ?? 0) + '</td><td>' +
      escapeHTML(group.pending ?? 0) + '</td><td>' +
      escapeHTML(group.reclaim_rate_percent == null ? '—' : group.reclaim_rate_percent + '%') +
      '</td><td>' + escapeHTML(group.sample_status || 'unavailable') + '</td></tr>'
    ).join('');
    return '<details class="kr-setup"><summary>Event confluence · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.sweep_event_count ?? 0) +
      ' sweep events</summary><p class="kr-note">Same-candle overlap with a close-confirmed structural break: ' +
      escapeHTML(analysis.same_candle_break_overlap_count ?? 0) + ' (' +
      escapeHTML(analysis.same_candle_break_overlap_percent == null ? '—' : analysis.same_candle_break_overlap_percent + '%') +
      '). A buy-side sweep is treated as bearish rejection; a sell-side sweep as bullish rejection.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Event group</th><th>Events</th><th>Reclaimed</th><th>Not reclaimed</th><th>Pending</th><th>Reclaim rate</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="7">No sweep observations available.</td></tr>') +
      '</tbody></table></div><p class="kr-note">' +
      escapeHTML(analysis.interpretation || '') + '</p><p class="kr-note">' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderLiquiditySweepOutcomes(analysis) {
    if (!analysis) return '<p class="kr-note">Liquidity-sweep outcome analysis unavailable.</p>';
    const rows = (analysis.outcomes || []).slice(-20).reverse().map(item =>
      '<tr><td>' + escapeHTML(item.event_timestamp || item.event_index) + '</td><td>' +
      escapeHTML(item.swept_side) + '</td><td>' + escapeHTML(item.outcome) +
      '</td><td>' + escapeHTML(item.bars_observed) + ' / ' +
      escapeHTML(item.horizon_bars) + '</td><td>' +
      escapeHTML(item.reclaim_bars_after_event ?? '—') + '</td></tr>'
    ).join('');
    const counts = analysis.outcome_counts || {};
    return '<details class="kr-setup"><summary>Sweep follow-through · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.event_count ?? 0) +
      ' observations</summary><p class="kr-note">Fixed horizon: ' +
      escapeHTML(analysis.horizon_bars ?? '—') + ' subsequent candles · Reclaimed: ' +
      escapeHTML(counts.level_reclaimed ?? 0) + ' · Not reclaimed: ' +
      escapeHTML(counts.level_not_reclaimed ?? 0) + ' · Pending: ' +
      escapeHTML(counts.pending_insufficient_horizon ?? 0) + '</p><p class="kr-note">Reclaim rate among completed observations: ' +
      escapeHTML(analysis.reclaim_rate_percent == null ? '—' : analysis.reclaim_rate_percent + '%') +
      '</p><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Event time</th><th>Swept side</th><th>Outcome</th><th>Observed</th><th>Reclaimed after</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No sweep events to evaluate.</td></tr>') +
      '</tbody></table></div><p class="kr-note">Showing at most the latest 20 observations. ' +
      escapeHTML(analysis.limitations || '') + '</p><p class="kr-note">' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderLiquiditySweeps(analysis) {
    if (!analysis) return '<p class="kr-note">Liquidity-sweep proxy analysis unavailable.</p>';
    const rows = (analysis.events || []).slice(-20).reverse().map(event =>
      '<tr><td>' + escapeHTML(event.timestamp || event.index) + '</td><td>' +
      escapeHTML(event.event) + '</td><td>' + escapeHTML(event.reference_level) +
      '</td><td>' + escapeHTML(event.wick_extreme) + '</td><td>' +
      escapeHTML(event.close) + '</td></tr>'
    ).join('');
    return '<details class="kr-setup"><summary>Liquidity-sweep price-action proxy · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.event_count ?? 0) +
      ' events</summary><p class="kr-note">Buy-side sweep: wick above a previously confirmed swing high, then close back at or below it. Sell-side sweep: wick below a confirmed swing low, then close back at or above it.</p><p class="kr-note">Buy-side: ' +
      escapeHTML(analysis.event_counts?.buy_side_sweep ?? 0) + ' · Sell-side: ' +
      escapeHTML(analysis.event_counts?.sell_side_sweep ?? 0) + ' · Consumed levels: ' +
      escapeHTML(analysis.consumed_reference_levels ?? 0) + '</p><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Time</th><th>Pattern</th><th>Level</th><th>Wick extreme</th><th>Close</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No qualifying OHLC sweep patterns in this partition.</td></tr>') +
      '</tbody></table></div><p class="kr-note">Showing at most the latest 20 events. ' +
      escapeHTML(analysis.limitations || '') + '</p><p class="kr-note">' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderBreakoutOutcomes(analysis) {
    if (!analysis) return '<p class="kr-note">Breakout outcome analysis unavailable.</p>';
    const labels = {
      failed_reentry: 'Failed · close re-entered prior range',
      held_through_horizon: 'Held beyond level through full horizon',
      pending_insufficient_horizon: 'Pending · incomplete observation window'
    };
    const counts = Object.entries(analysis.outcome_counts || {}).map(([key, value]) =>
      '<li>' + escapeHTML(labels[key] || key) + ': ' + escapeHTML(value) + '</li>'
    ).join('');
    const rows = (analysis.outcomes || []).slice(-20).reverse().map(item =>
      '<tr><td>' + escapeHTML(item.event_timestamp || item.event_index) + '</td><td>' +
      escapeHTML(item.direction) + '</td><td>' + escapeHTML(item.broken_level) + '</td><td>' +
      escapeHTML(labels[item.outcome] || item.outcome) + '</td><td>' +
      escapeHTML(item.bars_observed) + ' / ' + escapeHTML(item.horizon_bars) + '</td></tr>'
    ).join('');
    return '<details class="kr-setup"><summary>Breakout failure and follow-through · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.event_count ?? 0) +
      ' events</summary><p class="kr-note">Fixed observation horizon: ' +
      escapeHTML(analysis.horizon_bars ?? '—') + ' subsequent candles. A failure requires a later candle close back through the broken level. Incomplete windows are not counted as successes or failures.</p><ul>' +
      counts + '</ul><p class="kr-note">Failure rate among completed outcomes: ' +
      escapeHTML(analysis.failure_rate_percent == null ? 'Not available' : analysis.failure_rate_percent + '%') +
      ' · Completed: ' + escapeHTML(analysis.completed_outcomes ?? 0) + '</p><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Break time</th><th>Direction</th><th>Level</th><th>Outcome</th><th>Observed</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No break events to evaluate.</td></tr>') +
      '</tbody></table></div><p class="kr-note">Showing at most the latest 20 events. ' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderStructuralBreaks(analysis) {
    if (!analysis) return '<p class="kr-note">Structural-break analysis unavailable.</p>';
    const labels = {
      bullish_shift: 'Bullish structure shift',
      bearish_shift: 'Bearish structure shift',
      bullish_continuation: 'Bullish continuation break',
      bearish_continuation: 'Bearish continuation break',
      bullish_break: 'Bullish break · prior bias unknown',
      bearish_break: 'Bearish break · prior bias unknown'
    };
    const counts = Object.entries(analysis.event_counts || {}).map(([key, count]) =>
      '<li>' + escapeHTML(labels[key] || key) + ': ' + escapeHTML(count) + '</li>'
    ).join('');
    const events = (analysis.events || []).slice(-20).reverse().map(event =>
      '<tr><td>' + escapeHTML(event.timestamp || event.index) + '</td><td>' +
      escapeHTML(labels[event.event] || event.event) + '</td><td>' +
      escapeHTML(event.prior_structure_bias || 'unknown') + '</td><td>' +
      escapeHTML(event.broken_level) + '</td><td>' + escapeHTML(event.close) + '</td></tr>'
    ).join('');
    return '<details class="kr-setup"><summary>Structural breaks and shifts · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.event_count ?? 0) +
      ' confirmed events</summary><p class="kr-note">A break requires a candle close crossing a swing level that was confirmed before that candle. A shift is a break against the prior classified structure bias.</p>' +
      '<ul>' + counts + '</ul><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Time</th><th>Event</th><th>Prior bias</th><th>Level</th><th>Close</th></tr></thead><tbody>' +
      (events || '<tr><td colspan="5">No confirmed structural breaks in this partition.</td></tr>') +
      '</tbody></table></div><p class="kr-note">Showing at most the latest 20 events. ' +
      escapeHTML(analysis.unclassified_candles ?? 0) + ' candles lacked sufficient structure context.</p><p class="kr-note">' +
      escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderStructureTransitions(analysis) {
    if (!analysis) return '<p class="kr-note">Market-structure transition analysis unavailable.</p>';
    const states = ['higher_high_higher_low', 'lower_high_lower_low', 'mixed_structure'];
    const labels = {higher_high_higher_low: 'Higher highs + higher lows', lower_high_lower_low: 'Lower highs + lower lows', mixed_structure: 'Mixed structure'};
    const rows = Object.entries(analysis.transition_matrix || {}).map(([from, row]) =>
      '<tr><td>' + escapeHTML(labels[from] || from) + '</td>' +
      states.map(to => {
        const item = row.transitions?.[to] || {};
        return '<td>' + escapeHTML(item.count ?? 0) + ' · ' + escapeHTML(item.frequency_percent == null ? '—' : item.frequency_percent + '%') + '</td>';
      }).join('') + '<td>' + escapeHTML(row.sample_status || 'unavailable') + '</td></tr>'
    ).join('');
    const durations = Object.entries(analysis.duration_by_structure || {}).map(([name, item]) =>
      '<li>' + escapeHTML(labels[name] || name) + ': median ' + escapeHTML(item.median_bars ?? '—') +
      ' bars · mean ' + escapeHTML(item.mean_bars ?? '—') + ' · runs ' + escapeHTML(item.completed_runs ?? 0) + '</li>'
    ).join('');
    return '<details class="kr-setup"><summary>Market-structure transitions · ' + escapeHTML(analysis.status) +
      ' · ' + escapeHTML(analysis.valid_adjacent_pairs ?? 0) + ' adjacent pairs</summary>' +
      '<p class="kr-note">Only confirmed swing structure available at each candle close is included. Rows are prior states; columns are next states.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>From / to</th><th>HH + HL</th><th>LH + LL</th><th>Mixed</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No confirmed structure transitions.</td></tr>') +
      '</tbody></table></div><h4>Structure duration</h4><ul>' + durations + '</ul>' +
      '<p class="kr-note">Classified: ' + escapeHTML(analysis.classified_candles ?? 0) +
      ' · Unclassified: ' + escapeHTML(analysis.unclassified_candles ?? 0) +
      ' · Swing confirmation window: ' + escapeHTML(analysis.swing_confirmation_window ?? '—') +
      '</p><p class="kr-note">' + escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderRegimeTransitions(analysis) {
    if (!analysis) return '<p class="kr-note">Market-condition transition analysis unavailable.</p>';
    const rows = Object.entries(analysis.transition_matrix || {}).map(([from, row]) =>
      '<tr><td>' + escapeHTML(from) + '</td>' +
      ['trending', 'ranging', 'transitional'].map(to => {
        const item = row.transitions?.[to] || {};
        return '<td>' + escapeHTML(item.count ?? 0) + ' · ' + escapeHTML(item.frequency_percent == null ? '—' : item.frequency_percent + '%') + '</td>';
      }).join('') + '<td>' + escapeHTML(row.sample_status || 'unavailable') + '</td></tr>'
    ).join('');
    const volatilityRows = Object.entries(analysis.volatility_transition_matrix || {}).map(([from, row]) =>
      '<tr><td>' + escapeHTML(from) + '</td>' +
      ['low', 'normal', 'high'].map(to => {
        const item = row.transitions?.[to] || {};
        return '<td>' + escapeHTML(item.count ?? 0) + ' · ' +
          escapeHTML(item.frequency_percent == null ? '—' : item.frequency_percent + '%') + '</td>';
      }).join('') + '<td>' + escapeHTML(row.sample_status || 'unavailable') + '</td></tr>'
    ).join('');
    const volatilityDurations = Object.entries(analysis.duration_by_volatility || {}).map(([name, item]) =>
      '<li>' + escapeHTML(name) + ': median ' + escapeHTML(item.median_bars ?? '—') +
      ' bars · mean ' + escapeHTML(item.mean_bars ?? '—') + ' · runs ' +
      escapeHTML(item.completed_runs ?? 0) + '</li>'
    ).join('');
    const durations = Object.entries(analysis.duration_by_regime || {}).map(([name, item]) =>
      '<li>' + escapeHTML(name) + ': median ' + escapeHTML(item.median_bars ?? '—') +
      ' bars · mean ' + escapeHTML(item.mean_bars ?? '—') + ' · completed runs ' +
      escapeHTML(item.completed_runs ?? 0) + '</li>'
    ).join('');
    return '<details class="kr-setup"><summary>Market-condition transitions · ' +
      escapeHTML(analysis.status) + ' · ' + escapeHTML(analysis.valid_adjacent_pairs ?? 0) +
      ' adjacent pairs</summary><p class="kr-note">Rows are the prior regime; columns are the next regime. Values show count · historical frequency.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>From / to</th><th>Trending</th><th>Ranging</th><th>Transitional</th><th>Sample</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5">No transition observations.</td></tr>') +
      '</tbody></table></div><h4>Regime duration</h4><ul>' + durations + '</ul>' +
      '<p class="kr-note">Classified candles: ' + escapeHTML(analysis.classified_candles ?? 0) +
      ' · Unclassified: ' + escapeHTML(analysis.unclassified_candles ?? 0) +
      ' · Lookback: ' + escapeHTML(analysis.lookback_candles ?? '—') + '</p>' +
      '<h4>Volatility transitions</h4><p class="kr-note">Rows are the prior volatility state; columns are the next state.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>From / to</th><th>Low</th><th>Normal</th><th>High</th><th>Sample</th></tr></thead><tbody>' +
      (volatilityRows || '<tr><td colspan="5">No volatility transition observations.</td></tr>') +
      '</tbody></table></div><h4>Volatility duration</h4><ul>' + volatilityDurations + '</ul>' +
      '<p class="kr-note">Volatility adjacent pairs: ' + escapeHTML(analysis.volatility_transition_pairs ?? 0) + '</p>' +
      '<p class="kr-note">' + escapeHTML(analysis.disclaimer || '') + '</p></details>';
  }

  function renderEvidenceQuality(assessment) {
    if (!assessment) return '<details class="kr-setup"><summary>Evidence quality · unavailable</summary><p class="kr-note">No unified evidence assessment was returned.</p></details>';
    const d = assessment.dimensions || {};
    const rows = [
      ['Overall evidence grade', assessment.grade],
      ['Data integrity', d.data_integrity + ' · score ' + (d.data_quality_score ?? '—')],
      ['Trade sample', d.trade_sample + ' · ' + (d.trade_observations ?? 0) + ' observations'],
      ['Chronological consistency', d.chronological_consistency + ' · ' + (d.positive_chronological_windows_percent == null ? '—' : d.positive_chronological_windows_percent + '% positive windows')],
      ['Regime coverage', d.regime_coverage + ' · eligible ' + (d.eligible_regime_groups ?? 0) + ' · small ' + (d.small_sample_regime_groups ?? 0)],
      ['Partition isolation', d.partition_isolation]
    ].map(([label, value]) => '<tr><th>' + escapeHTML(label) + '</th><td>' + escapeHTML(value) + '</td></tr>').join('');
    const limitations = (assessment.limitations || []).map(item => '<li>' + escapeHTML(item) + '</li>').join('');
    return '<details class="kr-setup"><summary>Unified evidence quality · ' + escapeHTML(assessment.grade || assessment.status) + '</summary>' +
      '<p class="kr-note">A multi-dimensional evidence review. It deliberately does not create a synthetic confidence percentage.</p>' +
      '<div class="kr-table-wrap"><table class="kr-table"><tbody>' + rows + '</tbody></table></div>' +
      (limitations ? '<h4>Evidence limitations</h4><ul>' + limitations + '</ul>' : '<p>No additional limitations were reported by these checks.</p>') +
      '<p class="kr-note">' + escapeHTML(assessment.interpretation || '') + '</p></details>';
  }

  async function evaluateReplay(root) {
    const target = root.querySelector("#krReplayEvaluation");
    const source = root.querySelector("#krReplaySource").value.trim();
    const symbol = root.querySelector("#krCycleSymbol").value;
    const timeframe = root.querySelector("#krCycleFrame").value;
    const limit = root.querySelector("#krReplayLimit").value;
    if (!source) {
      target.textContent = "Enter the exact source label and build a valid replay manifest first.";
      target.classList.add("kr-error");
      return;
    }
    target.textContent = "Running isolated training, validation and final holdout evaluations...";
    try {
      const params = new URLSearchParams({symbol, timeframe, source, limit});
      const report = await api("/research/replay/evaluate?" + params.toString(), {method: "POST"});
      const order = ["training", "validation", "test"];
      const cards = order.map(name => {
        const part = report.partitions[name] || {};
        const metrics = part.metrics || {};
        return '<article class="kr-stat"><small>' + escapeHTML(name.toUpperCase()) +
          '</small><strong>' + escapeHTML(part.status || "unavailable") +
          '</strong><span>Trades: ' + escapeHTML(part.trade_count ?? 0) +
          ' · Win rate: ' + escapeHTML(metrics.win_rate == null ? "—" : Number(metrics.win_rate).toFixed(1) + "%") +
          '</span><span>Net P/L: ' + escapeHTML(metrics.net_pnl ?? "—") +
          ' · Max drawdown: ' + escapeHTML(metrics.max_drawdown ?? "—") +
          '</span><span>Profit factor: ' + escapeHTML(metrics.profit_factor ?? "—") +
          ' · Forced end exits: ' + escapeHTML(part.forced_end_exits ?? 0) +
          '</span>' + renderStatisticalAssessment(part.statistical_assessment, part.chronological_stability) + renderCostStress(part.robustness_assessment) + renderRegimeAttribution(part.regime_attribution) + renderRegimeRobustness(part.regime_robustness) + renderRegimeTransitions(part.regime_transitions) + renderStructureTransitions(part.structure_transitions) + renderStructuralBreaks(part.structural_breaks) + renderBreakoutOutcomes(part.breakout_outcomes) + renderLiquiditySweeps(part.liquidity_sweeps) + renderLiquiditySweepOutcomes(part.liquidity_sweep_outcomes) + renderEventConfluence(part.event_confluence) + renderEventSequences(part.event_sequences) + renderEvidenceQuality(part.evidence_quality) + '</article>';
      }).join("");
      target.innerHTML = '<p><strong>Evaluation:</strong> ' + escapeHTML(report.status) +
        ' · Experiment: <code>' + escapeHTML(report.experiment_id || 'not saved') + '</code>' +
        ' · Strategy v' + escapeHTML(report.strategy_version) +
        '</p><p><strong>Dataset fingerprint:</strong> <code>' +
        escapeHTML(report.dataset_fingerprint) + '</code></p><div class="kr-grid">' + cards +
        '</div><p class="kr-note">' + escapeHTML(report.disclaimer) +
        '</p><details class="kr-setup"><summary>Evaluation controls and parameters</summary><pre>' +
        escapeHTML(JSON.stringify({controls: report.controls, parameters: report.parameters}, null, 2)) +
        '</pre></details>';
      await loadExperimentHistory(root);
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }


  async function loadExperimentHistory(root) {
    const target = root.querySelector("#krExperimentHistory");
    if (!target) return;
    target.textContent = "Loading saved experiments...";
    try {
      const data = await api("/research/experiments?limit=30");
      if (!data.items?.length) {
        target.textContent = "No saved experiments yet.";
        return;
      }
      target.innerHTML = '<div class="kr-controls"><button type="button" data-action="experiment-refresh">Refresh registry</button><button type="button" data-action="experiment-compare">Compare selected (2)</button><button type="button" data-action="experiment-compare-regimes">Compare regimes (2)</button></div>' +
        '<p class="kr-note">Select exactly two experiments. Comparisons require identical datasets, market, evaluation engines, partition boundaries and cost assumptions.</p>' +
        '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Select</th><th>Instrument</th><th>Timeframe</th><th>Strategy</th><th>Created</th><th></th></tr></thead><tbody>' +
        data.items.map(item => '<tr><td><input type="checkbox" data-experiment-select value="' + escapeHTML(item.experiment_id) + '" aria-label="Select experiment"></td><td>' + escapeHTML(item.symbol) + '</td><td>' +
          escapeHTML(item.timeframe) + '</td><td>' + escapeHTML(item.strategy_version) +
          '</td><td>' + escapeHTML(item.created_at) + '</td><td><button type="button" data-experiment-id="' +
          escapeHTML(item.experiment_id) + '">Open report</button><select data-evidence-class="' + escapeHTML(item.experiment_id) + '">' +
          '<option value="exploratory">Exploratory</option><option value="validation">Validation</option><option value="holdout">Final holdout</option></select>' +
          '<input type="text" data-parent-experiment="' + escapeHTML(item.experiment_id) + '" placeholder="Parent experiment ID (optional)">' +
          '<button type="button" data-govern-experiment-id="' + escapeHTML(item.experiment_id) + '">Record evidence</button></td></tr>').join("") +
        '</tbody></table></div>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  async function loadExperimentDetail(root, experimentId) {
    const target = root.querySelector("#krExperimentDetail");
    target.textContent = "Loading saved experiment...";
    try {
      const report = await api("/research/experiments/" + encodeURIComponent(experimentId));
      target.innerHTML = '<details class="kr-setup" open><summary><strong>' +
        escapeHTML(report.symbol + " · " + report.timeframe + " · experiment") +
        '</strong></summary><p>Fingerprint: <code>' + escapeHTML(report.dataset_fingerprint) +
        '</code></p><pre>' + escapeHTML(JSON.stringify(report, null, 2)) + '</pre></details>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }


  async function governExperiment(root, experimentId) {
    const target = root.querySelector("#krExperimentDetail");
    const classification = root.querySelector('[data-evidence-class="' + CSS.escape(experimentId) + '"]')?.value;
    const parent = root.querySelector('[data-parent-experiment="' + CSS.escape(experimentId) + '"]')?.value.trim();
    target.textContent = "Recording immutable evidence classification and lineage...";
    try {
      const record = await api("/research/experiments/" + encodeURIComponent(experimentId) + "/governance", {
        method: "POST",
        body: JSON.stringify({
          evidence_classification: classification,
          parent_experiment_id: parent || null
        })
      });
      target.innerHTML = '<section class="kr-explanation"><h3>Evidence governance recorded</h3><p>Classification: <strong>' +
        escapeHTML(record.evidence_classification) + '</strong></p><p>Parent: ' +
        escapeHTML(record.parent_experiment_id || "None") + '</p><p>Final holdout locked: ' +
        escapeHTML(record.holdout_final ? "Yes — read-only" : "No") +
        '</p><p class="kr-note">This record is append-only. An existing classification or lineage cannot be overwritten.</p></section>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  async function compareSelectedExperiments(root) {
    const target = root.querySelector("#krExperimentDetail");
    const selected = Array.from(root.querySelectorAll("[data-experiment-select]:checked"))
      .map(input => input.value);
    if (selected.length !== 2) {
      target.textContent = "Select exactly two saved experiments before comparing.";
      target.classList.add("kr-error");
      return;
    }
    target.textContent = "Checking dataset and evaluation compatibility...";
    try {
      const result = await api("/research/experiments/compare", {
        method: "POST",
        body: JSON.stringify({
          baseline_experiment_id: selected[0],
          candidate_experiment_id: selected[1]
        })
      });
      const rows = Object.entries(result.partitions || {}).map(([name, part]) =>
        '<tr><td>' + escapeHTML(name.toUpperCase()) + '</td><td>' +
        escapeHTML(part.baseline_trade_count) + '</td><td>' +
        escapeHTML(part.candidate_trade_count) + '</td><td><pre>' +
        escapeHTML(JSON.stringify(part.metric_deltas_candidate_minus_baseline)) +
        '</pre></td><td>' + escapeHTML(part.sample_warning || "—") + '</td></tr>'
      ).join("");
      target.innerHTML = '<section class="kr-explanation"><h3>Experiment comparison · ' +
        escapeHTML(result.status) + '</h3><p>Comparison ID: <code>' +
        escapeHTML(result.comparison_id) + '</code></p>' +
        (result.incompatibilities?.length ? '<p>Incompatible fields: ' +
          escapeHTML(result.incompatibilities.join(", ")) + '</p>' : '') +
        (rows ? '<div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Partition</th><th>Baseline trades</th><th>Candidate trades</th><th>Metric deltas</th><th>Sample note</th></tr></thead><tbody>' +
          rows + '</tbody></table></div>' : '<p>No metric comparison was produced because the experiments are incompatible.</p>') +
        '<p class="kr-note">' + escapeHTML(result.disclaimer) +
        ' Holdout evidence is read-only; it cannot be used as an optimisation target.</p></section>';
    } catch (error) {
      target.textContent = error.message;
      target.classList.add("kr-error");
    }
  }

  async function compareSelectedRegimes(root) {
    const target = root.querySelector("#krExperimentDetail");
    const selected = Array.from(root.querySelectorAll("[data-experiment-select]:checked"))
      .map(input => input.value);
    if (selected.length !== 2) {
      target.textContent = "Select exactly two saved experiments before comparing regimes.";
      target.classList.add("kr-error");
      return;
    }
    target.textContent = "Comparing like-for-like regime evidence...";
    try {
      const result = await api("/research/experiments/compare-regimes", {
        method: "POST",
        body: JSON.stringify({
          baseline_experiment_id: selected[0],
          candidate_experiment_id: selected[1]
        })
      });
      const sections = Object.entries(result.partitions || {}).map(([partition, data]) => {
        const rows = Object.entries(data.groups || {}).map(([name, group]) =>
          '<tr><td>' + escapeHTML(name) + '</td><td>' +
          escapeHTML(group.baseline?.trade_count ?? "—") + '</td><td>' +
          escapeHTML(group.candidate?.trade_count ?? "—") + '</td><td><pre>' +
          escapeHTML(JSON.stringify(group.metric_deltas_candidate_minus_baseline || {})) +
          '</pre></td><td>' + escapeHTML(group.sample_warning || "—") + '</td></tr>'
        ).join("");
        return '<details class="kr-setup"><summary>' + escapeHTML(partition.toUpperCase()) +
          ' · ' + escapeHTML(data.status) + (data.read_only_evidence ? ' · READ ONLY' : '') +
          '</summary><div class="kr-table-wrap"><table class="kr-table"><thead><tr><th>Regime / volatility</th>' +
          '<th>Baseline</th><th>Candidate</th><th>Metric deltas</th><th>Sample note</th></tr></thead><tbody>' +
          (rows || '<tr><td colspan="5">No matching regime groups.</td></tr>') +
          '</tbody></table></div></details>';
      }).join("");
      target.innerHTML = '<section class="kr-explanation"><h3>Regime-conditioned comparison · ' +
        escapeHTML(result.status) + '</h3>' +
        (result.incompatibilities?.length ? '<p>Incompatible fields: ' +
          escapeHTML(result.incompatibilities.join(", ")) + '</p>' : '') +
        sections + '<p class="kr-note">' + escapeHTML(result.interpretation || "") +
        ' ' + escapeHTML(result.disclaimer || "") + '</p></section>';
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
