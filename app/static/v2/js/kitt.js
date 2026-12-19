(() => {
  "use strict";

  // Bootstrap the authenticated browser session before allowing dashboard API
  // calls. All unsafe same-origin requests carry the per-session CSRF token.
  const nativeFetch = window.fetch.bind(window);
  let dashboardCsrfToken = "";
  const dashboardSessionReady = nativeFetch("/auth/session", {
    credentials: "same-origin", cache: "no-store"
  }).then(async response => {
    if (!response.ok) throw new Error("Dashboard session unavailable.");
    const session = await response.json();
    if (!session.authenticated) {
      window.location.replace("/login");
      return;
    }
    dashboardCsrfToken = session.csrf_token || "";
  }).catch(() => {
    window.location.replace("/login");
  });

  window.fetch = async (input, init = {}) => {
    const requestUrl = typeof input === "string" ? input : input.url;
    const path = requestUrl.split("?")[0];
    if (requestUrl.startsWith("/") && !["/auth/session", "/auth/login"].includes(path)) {
      await dashboardSessionReady;
      if (!dashboardCsrfToken) throw new Error("Dashboard session expired. Sign in again.");
      const requestMethod = (init.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
      const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined));
      if (!["GET", "HEAD", "OPTIONS"].includes(requestMethod)) {
        headers.set("X-KITT-CSRF", dashboardCsrfToken);
      }
      const response = await nativeFetch(input, { ...init, headers, credentials: "same-origin" });
      if (response.status === 401 && !["/auth/logout"].includes(path)) {
        window.location.replace("/login");
      }
      return response;
    }
    return nativeFetch(input, init);
  };

  const content = document.getElementById("pageContent");
  const heading = document.getElementById("pageHeading");
  const breadcrumb = document.getElementById("pageBreadcrumb");
  const sidebar = document.getElementById("sidebar");
  const realBanner = document.getElementById("realModeBanner");

  const state = {
    page: "overview",
    mode: "demo",
    symbol: "EURUSD",
    timeframe: "H1",
    marketDetailsOpen: false,
    tradingTab: "account",
    analysisModule: null,
    setupDetail: null,
    virtualCapital: "",
    allocatedCapital: "",
    currency: "USD",
    leverageCeiling: "10",
    permission: "monitor",
    learningTab: "performance"
  };

  const pageNames = {
    overview: "Overview",
    monitor: "Market Monitor",
    setups: "Free Setups",
    analysis: "Market Analysis",
    trading: "Trading Zone",
    learning: "Learning & Performance"
  };

  const escapeHtml = (value) => String(value).replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);

  const emptyState = (title, description, icon = "◌") => `
    <div class="empty-state">
      <div>
        <div class="empty-icon">${icon}</div>
        <strong>${escapeHtml(title)}</strong>
        <p>${escapeHtml(description)}</p>
      </div>
    </div>`;

  function navigate(page) {
    if (!pageNames[page]) return;
    state.page = page;
    // Open the consolidated report immediately; the module catalogue remains one click away.
    state.analysisModule = page === "analysis" ? ["Market Report", "Consolidated market observations with timestamps and supporting evidence."] : null;
    state.setupDetail = null;
    heading.textContent = pageNames[page];
    breadcrumb.textContent = pageNames[page];

    document.querySelectorAll(".nav-item").forEach(button => {
      button.classList.toggle("active", button.dataset.page === page);
    });

    sidebar.classList.remove("open");
    render();
  }

  function render() {
    const pages = {
      overview: renderOverview,
      monitor: renderMonitor,
      setups: renderSetups,
      analysis: renderAnalysis,
      trading: renderTrading,
      learning: renderLearning
    };
    pages[state.page]();
  }

  function intro(kicker, title, description, action = "") {
    return `
      <div class="page-intro">
        <div>
          <div class="eyebrow">${escapeHtml(kicker)}</div>
          <h2>${escapeHtml(title)}</h2>
          <p>${escapeHtml(description)}</p>
        </div>
        ${action}
      </div>`;
  }

  function renderOverview() {
    content.innerHTML = `
      ${intro("COMMAND CENTRE", "KITT system overview",
        "A live summary of configured services and persisted research state. Values are loaded from KITT APIs; unavailable data stays explicit.")}

      <div class="grid grid-4">
        <div class="card">
          <div class="metric-label">Market feed</div>
          <div class="metric-value" id="overviewFeedValue">Checking…</div>
          <div class="metric-note" id="overviewFeedNote">Checking provider configuration and recent ingestion</div>
        </div>
        <div class="card">
          <div class="metric-label">Research engine</div>
          <div class="metric-value" id="overviewResearchValue">Checking…</div>
          <div class="metric-note" id="overviewResearchNote">Reading backend runtime health</div>
        </div>
        <div class="card">
          <div class="metric-label">Demo account</div>
          <div class="metric-value" id="overviewAccountValue">Checking…</div>
          <div class="metric-note" id="overviewAccountNote">Reading virtual account state</div>
        </div>
        <div class="card">
          <div class="metric-label">Trading permission</div>
          <div class="metric-value" id="overviewPermissionValue">Checking…</div>
          <div class="metric-note" id="overviewPermissionNote">Reading account-mode execution permissions</div>
        </div>
        <div class="card">
          <div class="metric-label">Background monitoring</div>
          <div class="metric-value" id="overviewWorkerValue">Checking…</div>
          <div class="metric-note" id="overviewWorkerNote">Reading persistent research worker health</div>
        </div>
        <div class="card">
          <div class="metric-label">MT5 broker account</div>
          <div class="metric-value" id="overviewBrokerValue">Checking…</div>
          <div class="metric-note" id="overviewBrokerNote">Reading authenticated account identity</div>
        </div>
      </div>

      <div class="grid grid-2" style="margin-top:16px">
        <div class="card">
          <div class="card-header"><h3>Workspace navigation</h3><span class="pill blue">6 workspaces</span></div>
          <button class="quick-link" data-go="monitor">
            <div><div class="quick-link-title">Market Monitor</div><div class="quick-link-desc">Inspect one instrument and timeframe at a time</div></div><span class="arrow">›</span>
          </button>
          <button class="quick-link" data-go="setups">
            <div><div class="quick-link-title">Free Setups</div><div class="quick-link-desc">Review persisted research setups and lifecycle status</div></div><span class="arrow">›</span>
          </button>
          <button class="quick-link" data-go="analysis">
            <div><div class="quick-link-title">Market Analysis</div><div class="quick-link-desc">Inspect trend, structure, volatility and multi-timeframe evidence</div></div><span class="arrow">›</span>
          </button>
          <button class="quick-link" data-go="trading">
            <div><div class="quick-link-title">Trading Zone</div><div class="quick-link-desc">Switch between internal paper trading, broker Demo and Real Live monitoring</div></div><span class="arrow">›</span>
          </button>
          <button class="quick-link" data-go="learning">
            <div><div class="quick-link-title">Learning & Performance</div><div class="quick-link-desc">Inspect historical evaluation and recorded outcomes</div></div><span class="arrow">›</span>
          </button>
        </div>

        <div class="card">
          <div class="card-header"><h3>System readiness</h3><span class="pill amber" id="overviewReadinessBadge">Checking</span></div>
          <div class="toggle-row">
            <div class="toggle-copy"><strong>Market data provider</strong><small id="overviewProviderDetail">Checking HTTPS provider configuration.</small></div>
            <span class="pill" id="overviewProviderStatus">Unknown</span>
          </div>
          <div class="toggle-row">
            <div class="toggle-copy"><strong>Research and runtime services</strong><small id="overviewRuntimeDetail">Checking backend component health.</small></div>
            <span class="pill" id="overviewRuntimeStatus">Unknown</span>
          </div>
          <div class="toggle-row">
            <div class="toggle-copy"><strong>Virtual demo ledger</strong><small id="overviewLedgerDetail">Checking virtual account configuration.</small></div>
            <span class="pill" id="overviewLedgerStatus">Unknown</span>
          </div>
          <div class="notice" style="margin-top:14px">KITT does not invent prices, candles, setup levels or account figures. A configured provider is not healthy until ingestion succeeds. Real-money execution remains disabled; broker Demo entries require authenticated MT5 and EA permission.</div>
        </div>
      </div>
      <div class="grid grid-2" style="margin-top:16px">
        <div class="card">
          <div class="card-header"><h3>MT5 account snapshot</h3><span class="pill amber" id="overviewBrokerHealth">Checking</span></div>
          <div class="kitt-account-summary" id="overviewBrokerMetrics">
            <div><span>Balance</span><strong>—</strong></div>
            <div><span>Equity</span><strong>—</strong></div>
            <div><span>Free margin</span><strong>—</strong></div>
            <div><span>Used margin</span><strong>—</strong></div>
            <div><span>Open positions</span><strong>—</strong></div>
            <div><span>EA Demo entry</span><strong>—</strong></div>
          </div>
          <p class="metric-note" id="overviewBrokerFreshness">Account telemetry is not yet verified.</p>
        </div>
        <div class="card">
          <div class="card-header"><h3>Trading engines</h3><span class="pill amber" id="overviewEnginesHealth">Checking</span></div>
          <div class="toggle-row"><div class="toggle-copy"><strong>Quick Trading</strong><small id="overviewQuickDetail">Checking active session</small></div><span class="pill" id="overviewQuickStatus">Unknown</span></div>
          <div class="toggle-row"><div class="toggle-copy"><strong>Long Trading</strong><small id="overviewLongDetail">Checking account-bound runtime</small></div><span class="pill" id="overviewLongStatus">Unknown</span></div>
          <div class="toggle-row"><div class="toggle-copy"><strong>Broker Demo entry gate</strong><small id="overviewEntryGateDetail">Checking MT5 EA switch</small></div><span class="pill" id="overviewEntryGateStatus">Unknown</span></div>
        </div>
      </div>
      <div class="grid grid-2" style="margin-top:16px">
        <div class="card">
          <div class="card-header"><h3>EURUSD trading session</h3><span class="pill" id="overviewEurSessionState">Checking</span></div>
          <div class="metric-note" id="overviewEurSessionDetail">Reading broker session schedule and recovery gates.</div>
        </div>
        <div class="card">
          <div class="card-header"><h3>XAUUSD trading session</h3><span class="pill" id="overviewXauSessionState">Checking</span></div>
          <div class="metric-note" id="overviewXauSessionDetail">Reading broker session schedule and recovery gates.</div>
        </div>
      </div>`;
    loadOverviewStatus();
  }

  async function loadOverviewStatus() {
    const getJson = async (path) => {
      const response = await fetch(path, {
        headers: { "Accept": "application/json" },
        cache: "no-store"
      });
      if (!response.ok) throw new Error(`${path} returned HTTP ${response.status}`);
      return response.json();
    };
    const setText = (id, value) => {
      const element = document.getElementById(id);
      if (element) element.textContent = String(value);
    };

    const results = await Promise.allSettled([
      getJson("/feed-api/providers"),
      getJson("/feed-api/status"),
      getJson("/runtime-api/health"),
      getJson("/demo-api/accounts/current"),
      getJson("/control-api/mode"),
      getJson("/scheduler-api/worker"),
      getJson("/live-api/profiles/default/market"),
      getJson("/feed-api/market-session/EURUSD"),
      getJson("/feed-api/market-session/XAUUSD"),
      getJson("/live-api/profiles/default/bridge/status"),
      getJson("/live-api/profiles/default/long-execution/activation"),
      getJson("/quick-api/profiles/default/sessions/active")
    ]);
    const value = (index) => results[index].status === "fulfilled"
      ? results[index].value : null;

    const providers = value(0);
    const feeds = value(1);
    const runtime = value(2);
    const account = value(3);
    const control = value(4);
    const worker = value(5);
    const bridge = value(6)?.market || {};
    const brokerAccount = value(9)?.bridge || {};
    const longRuntime = value(10)?.activation || {};
    const quickSession = value(11)?.session || null;
    const bridgeConnected = bridge.connected === true;
    const renderSession = (prefix, response) => {
      const stateElement = document.getElementById(prefix + "State");
      const session = response?.session;
      const policy = response?.policy || {};
      if (!session) {
        setText(prefix + "State", "Unavailable");
        setText(prefix + "Detail", "Session status endpoint could not be reached.");
        if (stateElement) stateElement.className = "pill amber";
        return;
      }

      const marketState = String(session.state || "UNKNOWN").toUpperCase();
      const blockers = Array.isArray(policy.resume_blockers) ? policy.resume_blockers : [];
      const candleState = response?.candle_freshness?.status || "unavailable";
      const owner = policy.active_strategy_owner || "UNKNOWN";
      const ownerReady = policy.active_owner_reconciliation_ready === true;
      const recoveryAvailable = policy.recovery_evidence_available === true;
      let phase = "RECOVERY CHECK REQUIRED";
      let tone = "amber";

      if (marketState === "DAILY_BREAK") {
        phase = "BROKER DAILY BREAK · POSITIONS PRESERVED";
        tone = "amber";
      } else if (marketState === "WEEKEND_CLOSED" || marketState === "CLOSED") {
        phase = "WEEKEND / SCHEDULED CLOSE · POSITIONS PRESERVED";
        tone = "amber";
      } else if (marketState === "HOLIDAY_CLOSED") {
        phase = "BROKER HOLIDAY CLOSE · POSITIONS PRESERVED";
        tone = "amber";
      } else if (marketState === "DISCONNECTED") {
        phase = "MT5 DISCONNECTED · NEW ENTRIES BLOCKED";
        tone = "amber";
      } else if (marketState === "UNKNOWN") {
        phase = "MARKET STATE UNKNOWN · FAILING CLOSED";
        tone = "amber";
      } else if (marketState === "PRE_CLOSE") {
        phase = "PRE-CLOSE · NEW ENTRIES HELD";
        tone = "amber";
      } else if (marketState === "REOPENING") {
        phase = "REOPENING · WAITING FOR CONFIRMATION";
        tone = "amber";
      } else if (policy.demo_account_ready === false) {
        phase = "DEMO ACCOUNT REQUIRED · REAL ENTRY PATH DISABLED";
        tone = "amber";
      } else if (policy.symbol_entry_allowed === false) {
        phase = "BROKER SYMBOL RESTRICTS NEW ENTRIES";
        tone = "amber";
      } else if (!recoveryAvailable) {
        phase = "WAITING FOR SIGNED MT5 HEARTBEAT";
        tone = "amber";
      } else if (blockers.includes("COMPLETE_AUTHENTICATED_POSITION_SNAPSHOT_REQUIRED")) {
        phase = "WAITING FOR COMPLETE MT5 POSITION SNAPSHOT";
        tone = "amber";
      } else if (blockers.includes("QUICK_LONG_EXECUTION_COMMANDS_UNRESOLVED")) {
        phase = "RECONCILING EXECUTION COMMANDS";
        tone = "amber";
      } else if (candleState !== "fresh") {
        phase = "WAITING FOR FRESH CLOSED CANDLES";
        tone = "amber";
      } else if (policy.allow_new_positions === true) {
        phase = "READY · RECOVERY CHECKS PASSED";
        tone = "green";
      } else if (!ownerReady) {
        phase = "RECONCILING " + owner + " POSITIONS";
        tone = "amber";
      } else {
        phase = "WAITING FOR FRESH BROKER QUOTES";
        tone = "amber";
      }

      if (stateElement) stateElement.className = "pill " + tone;
      setText(prefix + "State", marketState + " · " + phase);

      const quick = policy.quick_reconciliation_ready === true ? "Quick ledger reconciled" : "Quick ledger pending";
      const long = policy.long_reconciliation_ready === true ? "Long ledger reconciled" : "Long ledger pending";
      const blockerText = blockers.length ? blockers.join(", ") : "No recovery blockers reported";
      setText(prefix + "Detail",
        (session.reason || "Session reason unavailable") + " · " +
        (session.schedule_source || "Unknown schedule") + " · " +
        "Owner: " + owner + (ownerReady ? " reconciled" : " pending") + " · " +
        quick + " · " + long + " · Candles: " + candleState + " · " + blockerText);
    };
    renderSession("overviewEurSession", value(7));
    renderSession("overviewXauSession", value(8));

    if (providers) {
      const configured = (providers.items || []).some(item => item.configured === true);
      const feedSummary = feeds?.summary || {};
      const hasHealthyFeed = Number(feedSummary.healthy || 0) > 0;
      const feedValue = hasHealthyFeed ? "Healthy" : bridgeConnected ? "MT5 connected" : configured ? "HTTPS configured" : "Not connected";
      setText("overviewFeedValue", feedValue);
      setText("overviewFeedNote", hasHealthyFeed
        ? "At least one recent ingestion is healthy"
        : bridgeConnected ? "Authenticated MT5 bridge is connected; candle freshness is checked separately"
        : configured ? "HTTPS provider configured; successful ingestion is still required"
        : "Connect the local MT5 bridge or configure a trusted HTTPS candle endpoint");
      setText("overviewProviderStatus", feedValue);
      setText("overviewProviderDetail", bridgeConnected
        ? "Authenticated MT5 bridge connected for real quotes and closed-candle ingestion."
        : configured
          ? "HTTPS provider endpoint is configured; feed health depends on successful ingestion."
          : "No MT5 bridge heartbeat or HTTPS market-data endpoint is currently connected.");
    } else {
      setText("overviewFeedValue", "Unavailable");
      setText("overviewFeedNote", "Provider status endpoint could not be reached");
      setText("overviewProviderStatus", "Unavailable");
    }

    if (runtime) {
      const status = runtime.status || "unknown";
      setText("overviewResearchValue", status === "operational" ? "Operational" :
        status === "operational_with_warnings" ? "Warnings" : status);
      setText("overviewResearchNote", `${Number(runtime.summary?.healthy || 0)} of ${Number(runtime.summary?.total_components || 0)} components healthy`);
      setText("overviewRuntimeStatus", status);
      setText("overviewRuntimeDetail", `${Number(runtime.failures?.length || 0)} failed component(s); ${Number(runtime.warnings?.length || 0)} warning(s)`);
      setText("overviewReadinessBadge", status.replaceAll("_", " "));
    } else {
      setText("overviewResearchValue", "Unavailable");
      setText("overviewResearchNote", "Runtime health endpoint could not be reached");
      setText("overviewRuntimeStatus", "Unavailable");
    }

    if (account) {
      const demo = account.account;
      if (demo) {
        const metrics = account.metrics || {};
        const currency = metrics.currency || demo.currency || "USD";
        setText("overviewAccountValue", `${currency} ${Number(metrics.balance || 0).toFixed(2)}`);
        setText("overviewAccountNote", `${Number(metrics.open_positions || 0)} open simulated position(s) · virtual balance`);
        setText("overviewLedgerStatus", "Configured");
        setText("overviewLedgerDetail", "Virtual account and local simulation ledger are available.");
      } else {
        setText("overviewAccountValue", "Not configured");
        setText("overviewAccountNote", "Create a virtual account in Trading Zone");
        setText("overviewLedgerStatus", "Not configured");
        setText("overviewLedgerDetail", "No virtual account has been created yet.");
      }
    } else {
      setText("overviewAccountValue", "Unavailable");
      setText("overviewAccountNote", "Demo account endpoint could not be reached");
      setText("overviewLedgerStatus", "Unavailable");
    }

    const brokerIdentityKnown = Boolean(brokerAccount.broker && brokerAccount.account_id);
    setText("overviewBrokerValue", brokerIdentityKnown
      ? `${brokerAccount.broker} · ${brokerAccount.account_id}`
      : "Not paired");
    setText("overviewBrokerNote", brokerIdentityKnown
      ? `${brokerAccount.account_trade_mode || "UNKNOWN"} · ${brokerAccount.server || "server unavailable"}`
      : "Attach the signed MT5 bridge to pair an account.");
    const brokerCurrency = brokerAccount.account_currency || "—";
    const brokerMetrics = document.getElementById("overviewBrokerMetrics");
    if (brokerMetrics) {
      const metric = (label, value) => `<div><span>${label}</span><strong>${value}</strong></div>`;
      brokerMetrics.innerHTML = [
        metric("Balance", brokerAccount.balance == null ? "—" : `${brokerCurrency} ${Number(brokerAccount.balance).toFixed(2)}`),
        metric("Equity", brokerAccount.equity == null ? "—" : `${brokerCurrency} ${Number(brokerAccount.equity).toFixed(2)}`),
        metric("Free margin", brokerAccount.free_margin == null ? "—" : `${brokerCurrency} ${Number(brokerAccount.free_margin).toFixed(2)}`),
        metric("Used margin", brokerAccount.used_margin == null ? "—" : `${brokerCurrency} ${Number(brokerAccount.used_margin).toFixed(2)}`),
        metric("Open positions", Array.isArray(brokerAccount.positions) ? String(brokerAccount.positions.length) : "—"),
        metric("EA Demo entry", brokerAccount.demo_entry_armed === true ? "ARMED" : "DISARMED")
      ].join("");
    }
    const brokerHealth = brokerAccount.connected === true && brokerAccount.authenticated === true
      ? "Authenticated" : brokerAccount.status || "Not connected";
    setText("overviewBrokerHealth", brokerHealth);
    setText("overviewBrokerFreshness", brokerAccount.heartbeat_age_seconds == null
      ? "No verified heartbeat age available."
      : `Last authenticated heartbeat ${Number(brokerAccount.heartbeat_age_seconds).toFixed(1)} seconds ago · ${brokerAccount.blocked_reason || ""}`);
    setText("overviewQuickStatus", quickSession?.status || "No session");
    setText("overviewQuickDetail", quickSession
      ? `Net P/L ${Number(quickSession.net_session_pnl || 0).toFixed(2)} USD · target ${Number(quickSession.profit_target || 0).toFixed(2)} USD`
      : "No active broker Quick session.");
    setText("overviewLongStatus", longRuntime.enabled === true ? "Active" : longRuntime.configured_enabled ? "Paused" : "Off");
    setText("overviewLongDetail", longRuntime.reason || "Broker Long runtime is not active.");
    setText("overviewEntryGateStatus", brokerAccount.demo_entry_armed === true ? "Armed" : "Blocked");
    setText("overviewEntryGateDetail", brokerAccount.demo_entry_armed === true
      ? "Fresh authenticated MT5 Demo entry switch is armed."
      : "New broker Demo entries remain blocked until the EA reports its Demo switch armed.");
    const engineWarnings = [brokerAccount.connected !== true, brokerAccount.demo_entry_armed !== true,
      longRuntime.enabled !== true].filter(Boolean).length;
    setText("overviewEnginesHealth", engineWarnings ? "Guarded" : "Ready");

    if (control?.control) {
      const mode = control.control.mode || "MONITOR_ONLY";
      setText("overviewPermissionValue", mode === "AUTONOMOUS_DEMO" ? "Autonomous Demo" : "Monitor Only");
      setText("overviewPermissionNote", "Permission applies only to virtual demo simulation");
    } else {
      setText("overviewPermissionValue", "Unavailable");
      setText("overviewPermissionNote", "Control mode endpoint could not be reached");
    }

    if (worker) {
      const running = worker.running === true;
      const failed = Number(worker.cycles_failed || 0);
      setText("overviewWorkerValue", running ? (failed ? "Running · warnings" : "Running") : "Stopped");
      const positionMonitor = worker.last_position_monitor_result || {};
      setText("overviewWorkerNote",
        running
          ? `Last poll: ${worker.last_poll_at || "not yet recorded"} · ${Number(worker.cycles_started || 0)} research cycle(s) · Position monitor: ${positionMonitor.status || "waiting"} · ${Number(positionMonitor.positions_checked || 0)} position(s) checked`
          : "Background research and virtual-position monitoring worker is not running.");
    } else {
      setText("overviewWorkerValue", "Unavailable");
      setText("overviewWorkerNote", "Worker health endpoint could not be reached.");
    }

    if (results.some(result => result.status === "rejected")) {
      setText("overviewReadinessBadge", "Partial data");
    }
  }

  function renderMonitor() {
    content.innerHTML = `
      ${intro("LIVE MARKET WORKSPACE", "Market Monitor",
        "Focus on one instrument at a time. Market values remain unavailable until a verified data provider is connected.",
        `<div class="toolbar">
          <select class="select" id="symbolSelect" aria-label="Instrument">
            <option value="EURUSD" ${state.symbol === "EURUSD" ? "selected" : ""}>EURUSD</option>
            <option value="XAUUSD" ${state.symbol === "XAUUSD" ? "selected" : ""}>XAUUSD</option>
          </select>
          <select class="select" id="timeframeSelect" aria-label="Chart timeframe">
            ${["M5","M15","M30","H1","H4","D1"].map(tf => `<option ${state.timeframe === tf ? "selected" : ""}>${tf}</option>`).join("")}
          </select>
        </div>`)}
      <div class="card chart-shell">
        <div class="card-header">
          <div><h3>${escapeHtml(state.symbol)} · ${escapeHtml(state.timeframe)}</h3><div class="card-subtitle">Price chart workspace</div></div>
          <span class="pill amber">Waiting for verified feed</span>
        </div>
        <div class="chart-placeholder">
          <div class="chart-placeholder-content">
            <strong>Chart data is not available yet</strong>
            <p>KITT will render candles here when a market-data provider is configured. No sample candles or fabricated prices are being displayed.</p>
          </div>
        </div>
        <div class="toolbar" style="justify-content:space-between;margin-top:14px">
          <span class="metric-note">Instrument: ${escapeHtml(state.symbol)} · Timeframe: ${escapeHtml(state.timeframe)}</span>
          <button class="btn" id="marketDetailsButton">${state.marketDetailsOpen ? "Hide market details" : "Show market details"}</button>
        </div>
        ${state.marketDetailsOpen ? `
          <div class="detail-panel">
            <div class="detail-grid">
              ${["Bid","Ask","Spread","Last price","Daily high","Daily low","Feed timestamp","Tick volume"].map(label => `
                <div class="detail-item"><span>${label}</span><strong>Unavailable</strong></div>`).join("")}
            </div>
            <p class="form-help">These fields will be populated only when the connected provider supplies the corresponding data. Tick volume and order-book depth will not be inferred from candle data.</p>
          </div>` : ""}
      </div>`;
  }

  function renderSetups() {
    if (state.setupDetail) {
      content.innerHTML = `
        <button class="btn back-button" id="backToSetups">← Back to setups</button>
        <div class="card">
          <div class="eyebrow">SETUP DETAILS</div>
          <h2 class="detail-title">${escapeHtml(state.setupDetail)}</h2>
          <p class="detail-description">Select a qualified research plan or a historical record in the Free Setups workspace to inspect its evidence, entry, stop, targets and lifecycle.</p>
        </div>`;
      return;
    }

    content.innerHTML = `
      ${intro("RESEARCH OUTPUT", "Free Setups",
        "Review qualified trade plans separately from the complete chronological research history. No record represents an executed position.")}`;
  }

  const analysisModules = [
    ["Trend Analysis", "Directional bias, trend strength and moving-average structure."],
    ["Market Structure", "Swing points, breaks of structure and structural changes."],
    ["Indicator Analysis", "Indicator readings with source values and calculation periods."],
    ["Liquidity Analysis", "Research observations around liquidity areas and relevant price levels."],
    ["Volatility Analysis", "ATR, volatility regime and changing market conditions."],
    ["Multi-Timeframe Analysis", "Compare higher-timeframe context with lower-timeframe conditions."],
    ["Strategy Analysis", "Evaluate the configured research strategy and its rule outcomes."],
    ["Market Report", "Consolidated market observations with timestamps and supporting evidence."]
  ];

  function renderAnalysis() {
    if (state.analysisModule) {
      content.innerHTML = `
        <button class="btn back-button" id="backToAnalysis">← All analysis modules</button>
        <div class="card">
          <div class="eyebrow">MARKET INTELLIGENCE MODULE</div>
          <h2 class="detail-title">${escapeHtml(state.analysisModule[0])}</h2>
          <p class="detail-description">${escapeHtml(state.analysisModule[1])}</p>
          <div class="toolbar" style="margin:16px 0">
            <label>Instrument <select id="analysisSymbol"><option>EURUSD</option><option>XAUUSD</option></select></label>
            <label>Timeframe <select id="analysisTimeframe">
              <option>M15</option><option>H1</option><option>H4</option><option>M5</option><option>M30</option><option>D1</option><option>M1</option><option>W1</option>
            </select></label>
            <button class="btn btn-primary" id="runModuleAnalysis" type="button">Run analysis</button>
          </div>
          <div id="analysisModuleResult" class="notice" role="status">Loading verified stored market data and calculating this module…</div>
        </div>`;
      const symbol = document.getElementById("analysisSymbol");
      const timeframe = document.getElementById("analysisTimeframe");
      if (symbol) symbol.value = state.symbol;
      if (timeframe) timeframe.value = state.timeframe;
      loadAnalysisModule();
      return;
    }

    content.innerHTML = `
      ${intro("INTELLIGENCE WORKSPACE", "Market Analysis",
        "Each module opens independently so the workspace stays focused and uncluttered.")}
      <div class="module-list">
        ${analysisModules.map((module, index) => `
          <button class="module-button" data-analysis="${index}">
            <div><strong>${escapeHtml(module[0])}</strong><small>${escapeHtml(module[1])}</small></div>
            <span class="arrow">›</span>
          </button>`).join("")}
      </div>`;
  }

  async function loadAnalysisModule() {
    const target = document.getElementById("analysisModuleResult");
    const symbol = document.getElementById("analysisSymbol")?.value || state.symbol;
    const timeframe = document.getElementById("analysisTimeframe")?.value || state.timeframe;
    if (!target) return;
    target.textContent = "Analysing verified stored candles…";
    try {
      const response = await fetch(`/intelligence/${encodeURIComponent(symbol)}/${encodeURIComponent(timeframe)}?limit=500`, {
        headers: { "Accept": "application/json" }, cache: "no-store"
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Analysis request failed (HTTP ${response.status}).`);
      if (data.status !== "analyzed") {
        const explanations = {
          no_data: "No verified candles are stored for this instrument and timeframe yet. Connect the authenticated MT5 feed and allow candle history to arrive.",
          insufficient_data: "There is not enough verified candle history to calculate this analysis.",
          data_quality_error: "The stored candle dataset failed integrity checks. KITT has stopped analysis rather than presenting unreliable results."
        };
        const detail = data.available_candles != null
          ? ` ${data.available_candles} candles available; ${data.required_candles || 100} required.`
          : "";
        const issues = Array.isArray(data.errors) && data.errors.length
          ? " Data checks: " + data.errors.slice(0, 3).join("; ")
          : "";
        target.innerHTML = '<div class="card-header"><strong>' + escapeHtml(symbol) + ' · ' +
          escapeHtml(timeframe) + ' · Analysis not ready</strong><span class="pill amber">Blocked</span></div>' +
          '<p>' + escapeHtml(data.message || explanations[data.status] || `Analysis status: ${data.status || "unavailable"}.`) +
          escapeHtml(detail + issues) + '</p><p class="form-help">No values are fabricated. Analysis will display when verified source data passes the required checks.</p>';
        return;
      }
      const moduleName = String(state.analysisModule?.[0] || "");
      let groups;
      if (moduleName.includes("Multi-Timeframe")) {
        const mtfResponse = await fetch(`/intelligence/${encodeURIComponent(symbol)}?timeframes=M15,H1,H4`, {
          headers: { "Accept": "application/json" }, cache: "no-store"
        });
        const mtf = await mtfResponse.json().catch(() => ({}));
        if (!mtfResponse.ok) throw new Error(mtf.detail || "Multi-timeframe analysis failed.");
        groups = Object.entries(mtf.analysis || {}).map(([frame, result]) => [
          frame, { trend: result.trend, structure: result.market_structure, regime: result.market_regime }
        ]);
      } else if (moduleName.includes("Strategy")) {
        const strategyResponse = await fetch(`/strategy/${encodeURIComponent(symbol)}/${encodeURIComponent(timeframe)}?limit=500`, {
          headers: { "Accept": "application/json" }, cache: "no-store"
        });
        data.strategy = await strategyResponse.json().catch(() => ({}));
        if (!strategyResponse.ok) throw new Error(data.strategy.detail || "Strategy analysis failed.");
        groups = [["Strategy evaluation", data.strategy]];
      } else if (moduleName.includes("Liquidity")) {
        const scanResponse = await fetch("/feed-api/scan", {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({ symbol, timeframe, limit: 300 })
        });
        const scan = await scanResponse.json().catch(() => ({}));
        if (!scanResponse.ok) throw new Error(scan.detail || "Liquidity research scan failed.");
        groups = [["Liquidity and price-action scan", {
          price_action: scan.price_action, liquidity: scan.liquidity,
          sweep_context: scan.price_action?.sweep_context, warnings: scan.warnings
        }]];
      } else if (moduleName.includes("Volatility")) {
        groups = [["Volatility regime", data.market_regime], ["ATR and indicator readings", data.indicators]];
      } else if (moduleName.includes("Market Structure")) {
        groups = [["Market structure", data.market_structure], ["Swing points", data.swings]];
      } else if (moduleName.includes("Indicator")) {
        groups = [["Indicator readings", data.indicators]];
      } else if (moduleName.includes("Trend")) {
        groups = [["Directional trend", data.trend], ["Moving-average and momentum indicators", data.indicators]];
      } else {
        groups = [
          ["Trend", data.trend], ["Market structure", data.market_structure],
          ["Market regime", data.market_regime], ["Indicators", data.indicators],
          ["Swing points", data.swings]
        ];
      }
      const metrics = [];
      const flatten = (label, value, depth = 0) => {
        if (value == null || depth > 2 || metrics.length >= 32) return;
        if (typeof value === "object" && !Array.isArray(value)) {
          Object.entries(value).forEach(([key, child]) => flatten(label ? label + " · " + key.replaceAll("_", " ") : key.replaceAll("_", " "), child, depth + 1));
        } else if (typeof value !== "object") {
          metrics.push(`<article class="metric-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(typeof value === "number" ? Number(value).toFixed(5) : value)}</strong></article>`);
        }
      };
      groups.forEach(([label, value]) => flatten(label, value));
      target.innerHTML = `
        <div class="card-header"><strong>${escapeHtml(symbol)} · ${escapeHtml(timeframe)} · Analysis complete</strong><span class="pill green">Measured</span></div>
        <p class="form-help">Calculated from ${escapeHtml(data.candles_analyzed)} stored candles · Latest candle: ${escapeHtml(data.latest_timestamp || "Unavailable")} · Source: ${escapeHtml(data.source || "stored market data")}</p>
        <div class="grid grid-3">${metrics.join("") || '<p>No displayable indicator values were returned.</p>'}</div>
        <p class="form-help">Research output only. Indicator alignment is not a probability of profit or an instruction to trade.</p>`;
    } catch (error) {
      target.textContent = error.message || "Market analysis failed.";
    }
  }

  const tradingTabs = [
    ["account", "Account Setup"],
    ["configuration", "Trading Configuration"],
    ["positions", "Open Positions"],
    ["pending", "Pending Orders"],
    ["history", "Account History"],
    ["risk", "Risk Controls"]
  ];

  function tradingSubnav() {
    return `<div class="subnav">
      ${tradingTabs.map(([key, label]) => `
        <button data-trading-tab="${key}" class="${state.tradingTab === key ? "active" : ""}">${label}</button>
      `).join("")}
    </div>`;
  }

  

  function updateBridgeSetupCommands() {
    const broker = document.getElementById("liveBrokerSelect")?.value || "HEADWAY";
    const accountId = document.getElementById("liveAccountId")?.value.trim() || "YOUR-MT5-LOGIN";
    const serverName = document.getElementById("liveServerName")?.value.trim() || "EXACT-MT5-SERVER-NAME";
    const target = document.getElementById("bridgeSetupCommands");
    if (!target) return;
    const lines = [
      '$env:KITT_API_URL = "https://YOUR-KITT-HOST"',
      '$env:KITT_PROFILE_ID = "default"',
      '$env:KITT_BRIDGE_SHARED_SECRET = "SET_THE_SAME_32_PLUS_CHARACTER_SECRET_LOCALLY"',
      `$env:KITT_BROKER = "${broker}"`,
      `$env:KITT_ACCOUNT_ID = "${accountId}"`,
      `$env:KITT_SERVER_NAME = "${serverName}"`,
      'python mt5_bridge.py --once',
      'python mt5_bridge.py'
    ];
    target.textContent = lines.join("\n");
  }

  async function loadLiveTradingStatus() {
    const getJson = async path => {
      const response = await fetch(path, { headers: { "Accept": "application/json" }, cache: "no-store" });
      if (!response.ok) throw new Error(`${path} returned HTTP ${response.status}`);
      return response.json();
    };
    const setText = (id, value) => {
      const node = document.getElementById(id);
      if (node) node.textContent = String(value);
    };
    const feedback = document.getElementById("liveBrokerFeedback");
    try {
      const [bindingData, integration, bridgeData, quickPermission] = await Promise.all([
        getJson("/live-api/profiles/default/broker"),
        getJson("/live-api/status"),
        getJson("/live-api/profiles/default/bridge/status"),
        getJson("/live-api/profiles/default/quick-execution/permission")
      ]);
      const binding = bindingData.binding || {};
      const pendingHost = document.getElementById("terminalPairingRequests");
      const switchHost = document.getElementById("accountSwitchControls");
      if (switchHost) {
        switchHost.innerHTML = binding.broker ? `
          <div class="notice" style="margin-top:12px">
            <strong>Currently paired: ${escapeHtml(binding.broker)} · ${escapeHtml(binding.account_trade_mode || "mode pending")}</strong>
            <div class="metric-note">Account ${escapeHtml(binding.account_id)} · ${escapeHtml(binding.server_name || "server pending")}</div>
            <p class="form-help">To switch accounts safely: close all positions, reconcile outstanding commands, disable MT5 Algo Trading, and wait for a fresh heartbeat before continuing.</p>
            <button class="btn btn-secondary" data-account-switch>Release this account for switching</button>
          </div>` : "";
      }
      if (pendingHost) {
        pendingHost.innerHTML = '<p class="form-help">MT5 terminal identity is paired automatically after authenticated discovery. No manual approval or broker credentials are required.</p>';
      }
      updateBridgeSetupCommands();
      setText("liveEnvironmentStatus", "Real Live telemetry-only profile");
      setText("liveAdapterStatus", binding.broker
        ? `${binding.broker} selected; direct MT5 EA connector`
        : "No broker selected");
      setText("liveBridgeStatus", bridgeData.bridge?.connected
        ? `Bridge connected · ${bridgeData.bridge?.account_trade_mode || "Unknown"} account`
        : bridgeData.bridge?.blocked_reason || "No bridge paired");
      const realAccountDetected = bridgeData.bridge?.account_trade_mode === "REAL" &&
        bridgeData.bridge?.connected === true && bridgeData.bridge?.authenticated === true;
      setText("liveExecutionStatus", realAccountDetected ? "REAL ACCOUNT VERIFIED" : "REAL ACCOUNT NOT VERIFIED");
      setText("liveOrderStatus", "Real-money order creation and delivery are disabled");
      if (feedback) {
        feedback.textContent = binding.broker
          ? `Paired ${binding.broker} account ${binding.account_id} on ${binding.server_name || "unknown server"} · ${binding.connection_status || "NOT_CONNECTED"} · ${binding.account_trade_mode || "mode pending"}.`
          : "No MT5 account paired yet. Sign in through MT5 and attach the KITT EA to any chart.";
      }
    } catch (error) {
      if (feedback) feedback.textContent = `LIVE status could not be loaded: ${error.message}`;
    }
  }

function renderTrading() {
    if (state.mode === "real") {
      content.innerHTML = `
        ${intro(
          "REAL LIVE · TELEMETRY ONLY",
          "Real Live Monitoring",
          "Inspect a real MT5 account's authenticated telemetry, market data and risk exposure. Real-money order creation, command delivery and execution are disabled during validation."
        )}
        <div class="grid grid-2">
          <section class="card">
            <div class="card-header"><h3>Authenticated MT5 account</h3><span class="pill amber">Monitoring only</span></div>
            <div class="notice" id="liveBrokerFeedback" role="status" aria-live="polite">Checking the authenticated MT5 account…</div>
            <div id="accountSwitchControls"></div>
            <div id="terminalPairingRequests" style="margin-top:14px"></div>
          </section>
          <section class="card">
            <div class="card-header"><h3>Real Live safety boundary</h3><span class="pill amber">Orders blocked</span></div>
            <div class="toggle-row"><div class="toggle-copy"><strong>Account verification</strong><small id="liveBridgeStatus">Checking authenticated MT5 identity</small></div><span class="pill amber">Telemetry</span></div>
            <div class="toggle-row"><div class="toggle-copy"><strong>Real-money execution</strong><small id="liveOrderStatus">Disabled during validation</small></div><span class="pill amber">Disabled</span></div>
            <p class="form-help">The Real Live profile cannot arm Quick or Long entries. Broker Demo execution testing belongs in Demo Live and remains subject to the MT5 Demo switch and server-side risk gates.</p>
          </section>
        </div>
      `;
      loadLiveTradingStatus();
      return;
    }

    const brokerDemo = state.mode === "demo-live";
    content.innerHTML = `
      ${intro(
        brokerDemo ? "BROKER DEMO · MT5 WORKSPACE" : "INTERNAL DEMO · PAPER TRADING",
        brokerDemo ? "Demo Live Trading Zone" : "Trading Zone",
        brokerDemo
          ? "Operate Quick and Long Trading against the authenticated MT5 Demo account. Account mode is verified from MT5 telemetry; the EA Demo switch and server-side risk gates control new entries."
          : "Manage the persistent internal paper-trading account. This ledger is separate from broker-connected MT5 Demo and Real Live accounts."
      )}

      <section id="kitt-trading-zone-mount">
        <div class="card">
          <h3>Loading Trading Zone</h3>
          <p class="card-subtitle">
            Connecting to KITT's local demo-account services.
          </p>
        </div>
      </section>
    `;
}

  
  function renderLearning() {
    content.innerHTML = `
      ${intro(
        "EVALUATION & FEEDBACK",
        "Learning & Performance",
        "Inspect recorded outcomes, research activity and auditable decisions."
      )}

      <div id="kitt-learning-centre-mount"></div>
    `;
  }


  content.addEventListener("click", async event => {
    if (event.target.closest("#copyBridgeSetup")) {
      const commands = document.getElementById("bridgeSetupCommands")?.textContent || "";
      try {
        await navigator.clipboard.writeText(commands);
        const button = event.target.closest("#copyBridgeSetup");
        if (button) button.textContent = "Copied";
      } catch (_) {
        const feedback = document.getElementById("liveBrokerFeedback");
        if (feedback) feedback.textContent = "Clipboard access unavailable. Select and copy the commands manually.";
      }
      return;
    }

    const switchAccount = event.target.closest("[data-account-switch]");
    if (switchAccount) {
      const feedback = document.getElementById("liveBrokerFeedback");
      switchAccount.disabled = true;
      if (feedback) feedback.textContent = "Checking the current MT5 account is flat, fully reconciled and execution-disabled…";
      try {
        const response = await fetch("/live-api/profiles/default/broker", {
          method: "DELETE", headers: { "Accept": "application/json" }
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (feedback) feedback.textContent = result.message || "Account released. Log in to the intended MT5 account; KITT will automatically pair its authenticated telemetry.";
        await loadLiveTradingStatus();
      } catch (error) {
        if (feedback) feedback.textContent = `Account switch blocked: ${error.message}`;
        switchAccount.disabled = false;
      }
      return;
    }

    const saveLiveBroker = event.target.closest("#saveLiveBroker");
    if (saveLiveBroker) {
      const broker = document.getElementById("liveBrokerSelect")?.value || "";
      const accountId = document.getElementById("liveAccountId")?.value.trim() || "";
      const replaceExisting = document.getElementById("liveReplaceBinding")?.checked === true;
      const feedback = document.getElementById("liveBrokerFeedback");
      if (!accountId) {
        if (feedback) feedback.textContent = "Enter the broker account ID. Do not enter a password or secret.";
        return;
      }
      saveLiveBroker.disabled = true;
      if (feedback) feedback.textContent = "Saving broker selection…";
      try {
        const serverName = document.getElementById("liveServerName")?.value.trim() || "";
        if (!serverName) throw new Error("Enter the exact MT5 server name shown in the terminal.");
        const response = await fetch("/live-api/profiles/default/broker", {
          method: "PUT",
          headers: { "Content-Type": "application/json", "Accept": "application/json" },
          body: JSON.stringify({
            broker,
            account_id: accountId,
            server_name: serverName,
            replace_existing: replaceExisting
          })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (feedback) feedback.textContent = result.message || "Broker selection saved. The account is not connected.";
        await loadLiveTradingStatus();
      } catch (error) {
        if (feedback) feedback.textContent = `Broker selection failed: ${error.message}`;
      } finally {
        saveLiveBroker.disabled = false;
      }
      return;
    }

    const go = event.target.closest("[data-go]");
    if (go) return navigate(go.dataset.go);

    const analysis = event.target.closest("[data-analysis]");
    if (analysis) {
      state.analysisModule = analysisModules[
        Number(analysis.dataset.analysis)
      ];
      return renderAnalysis();
    }

    if (event.target.closest("#runModuleAnalysis")) {
      loadAnalysisModule();
      return;
    }

    const tradingTab = event.target.closest("[data-trading-tab]");
    if (tradingTab) {
      state.tradingTab = tradingTab.dataset.tradingTab;
      return renderTrading();
    }

    if (event.target.closest("#marketDetailsButton")) {
      state.marketDetailsOpen = !state.marketDetailsOpen;
      return renderMonitor();
    }

    if (event.target.closest("#backToAnalysis")) {
      state.analysisModule = null;
      return renderAnalysis();
    }

    if (event.target.closest("#backToSetups")) {
      state.setupDetail = null;
      return renderSetups();
    }

    if (event.target.closest("#saveDemoSettings")) {
      const capital = Number(
        document.getElementById("virtualCapital")?.value || 0
      );

      const allocation = Number(
        document.getElementById("allocatedCapital")?.value || 0
      );

      const feedback = document.getElementById("settingsFeedback");

      if (!feedback) return;

      if (
        !Number.isFinite(capital) ||
        !Number.isFinite(allocation) ||
        capital <= 0 ||
        allocation <= 0 ||
        allocation > capital
      ) {
        feedback.textContent =
          "Enter valid positive virtual amounts. Allocation cannot exceed starting capital.";
        feedback.style.color = "var(--red)";
        return;
      }

      state.virtualCapital = String(capital);
      state.allocatedCapital = String(allocation);
      state.currency =
        document.getElementById("accountCurrency")?.value || "USD";

      state.leverageCeiling =
        document.getElementById("leverageCeiling")?.value || "10";

      feedback.textContent =
        "Settings applied to this browser session only. No persistent account has been created.";

      feedback.style.color = "var(--green)";
    }
  });

  content.addEventListener("change", event => {
    if (["liveBrokerSelect", "liveAccountId", "liveServerName"].includes(event.target.id)) {
      updateBridgeSetupCommands();
    }
    if (event.target.id === "symbolSelect") {
      state.symbol = event.target.value;
      renderMonitor();
    }
    if (event.target.id === "timeframeSelect") {
      state.timeframe = event.target.value;
      renderMonitor();
    }
    if (event.target.name === "permission") {
      state.permission = event.target.value;
      renderTrading();
    }
  });

  document.querySelectorAll(".nav-item").forEach(button => {
    button.addEventListener("click", () => navigate(button.dataset.page));
  });

  async function loadEnvironmentContract() {
    try {
      const response = await fetch("/control-api/environments", {
        headers: { "Accept": "application/json" },
        cache: "no-store"
      });
      if (!response.ok) throw new Error("Environment status unavailable");
      const data = await response.json();
      const selectedMode = data.selected_environment === "LIVE" ? "real"
        : data.selected_environment === "DEMO_LIVE" ? "demo-live" : "demo";
      state.mode = selectedMode;
      document.querySelectorAll(".mode-button").forEach(item => {
        item.classList.toggle("selected", item.dataset.mode === selectedMode);
      });
      realBanner.classList.toggle("hidden", selectedMode !== "real");
      const live = (data.environments || []).find(item => item.id === "LIVE");
      if (state.page === "trading") renderTrading();
      const realButton = document.querySelector('.mode-button[data-mode="real"]');
      if (realButton) {
        realButton.title = live?.selectable
          ? "LIVE mode is enabled; broker connection is still required"
          : "LIVE environment unavailable";
        realButton.setAttribute("aria-label", live?.selectable
          ? "LIVE account environment enabled; not connected"
          : "LIVE account environment unavailable");
      }
      realBanner.querySelector("strong").textContent =
        live?.selectable ? "LIVE MODE ENABLED — ACCOUNT NOT CONNECTED." : "LIVE MODE UNAVAILABLE.";
      realBanner.querySelector("span").textContent =
        live?.reason || "LIVE mode cannot currently be selected. Real order execution remains blocked.";
    } catch (_) {
      realBanner.querySelector("strong").textContent = "LIVE — STATUS UNAVAILABLE.";
      realBanner.querySelector("span").textContent =
        "KITT could not verify LIVE readiness. The environment remains non-executable until broker and risk checks pass.";
    }
  }

  loadEnvironmentContract();

  document.querySelectorAll(".mode-button").forEach(button => {
    button.addEventListener("click", async () => {
      const requestedMode = button.dataset.mode;
      const environment = requestedMode === "real" ? "LIVE"
        : requestedMode === "demo-live" ? "DEMO_LIVE" : "DEMO";
      button.disabled = true;
      try {
        const response = await fetch("/control-api/environments/select", {
          method: "PUT",
          headers: { "Content-Type": "application/json", "Accept": "application/json" },
          body: JSON.stringify({
            environment,
            reason: `Operator selected ${environment} environment from the KITT workspace`
          })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        state.mode = requestedMode;
        document.querySelectorAll(".mode-button").forEach(item => {
          item.classList.toggle("selected", item.dataset.mode === state.mode);
        });
        realBanner.classList.toggle("hidden", state.mode !== "real");
        if (state.page === "trading") navigate("trading");
        else render();
      } catch (error) {
        document.querySelectorAll(".mode-button").forEach(item => {
          item.classList.toggle("selected", item.dataset.mode === state.mode);
        });
        realBanner.classList.toggle("hidden", state.mode !== "real");
        realBanner.querySelector("strong").textContent = "ENVIRONMENT SWITCH FAILED.";
        realBanner.querySelector("span").textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
  });

  document.getElementById("logoutButton")?.addEventListener("click", async () => {
    const button = document.getElementById("logoutButton");
    if (button) button.disabled = true;
    try {
      const response = await fetch("/auth/logout", { method: "POST" });
      if (!response.ok) throw new Error("Could not close the dashboard session.");
      window.location.replace("/login");
    } catch (error) {
      if (button) {
        button.disabled = false;
        button.textContent = error.message;
      }
    }
  });

  document.getElementById("mobileMenu").addEventListener("click", () => {
    sidebar.classList.toggle("open");
  });

  document.addEventListener("click", event => {
    if (window.innerWidth <= 760 &&
        sidebar.classList.contains("open") &&
        !sidebar.contains(event.target) &&
        !event.target.closest("#mobileMenu")) {
      sidebar.classList.remove("open");
    }
  });

  // Pending MT5 terminal discoveries expire after ten minutes. Keep the approval
  // list fresh while the operator is viewing the LIVE Trading Zone so a request
  // arriving after the initial render is not silently missed.
  window.setInterval(() => {
    if ((state.mode === "real" || state.mode === "demo-live") &&
        state.page === "trading" && document.getElementById("terminalPairingRequests")) {
      loadLiveTradingStatus();
    }
  }, 10000);

  render();
})();
