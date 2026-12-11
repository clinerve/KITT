
(() => {
    "use strict";

    const ROOT_ID = "kitt-trading-zone";

    const state = {
        tab: "account",
        account: null,
        metrics: null,
        control: null,
        quickSession: null,
        quickCountdownTimer: null,
        quickRefreshTimer: null,
        loading: false
    };

    const $ = id => document.getElementById(id);

    function escapeHTML(value) {
        return String(value ?? "").replace(
            /[&<>"']/g,
            char => ({
                "&": "&amp;",
                "<": "&lt;",
                ">": "&gt;",
                '"': "&quot;",
                "'": "&#039;"
            })[char]
        );
    }
    
    async function api(url, options = {}) {
        const client = window.KITTApi;

        if (!client || typeof client.request !== "function") {
            throw new Error(
                "KITT API client is unavailable. Reload the dashboard."
            );
        }

        return client.request(url, options);
    }

    function createWorkspace() {
        const root = document.createElement("section");

        root.id = ROOT_ID;
        root.className = "kitt-trading-zone";

        root.innerHTML = `
            <header class="kitt-zone-header">
                <div>
                    <span class="kitt-zone-eyebrow">
                        SIMULATION CONTROL CENTRE
                    </span>
                    <h2>Trading Zone</h2>
                    <p>
                        Configure and inspect KITT's virtual demo environment.
                    </p>
                </div>

                <span class="kitt-demo-tag">
                    VIRTUAL DEMO
                </span>
            </header>

            <nav class="kitt-zone-tabs">
                <button data-tab="account" class="active">
                    Account Setup
                </button>
                <button data-tab="quick">
                    Quick Trading
                </button>
                <button data-tab="configuration">
                    Long Trading
                </button>
                <button data-tab="sizing">
                    Sizing Profile
                </button>
                <button data-tab="positions">
                    Open Positions
                </button>
                <button data-tab="queue">
                    Pending Queue
                </button>
                <button data-tab="history">
                    Account History
                </button>
                <button data-tab="risk">
                    Risk Controls
                </button>
            </nav>

            <div class="kitt-zone-content" id="kittZoneContent">
                Loading Trading Zone...
            </div>

            <div
                class="kitt-zone-message"
                id="kittZoneMessage"
                hidden
            ></div>
        `;

        return root;
    }

        function isTradingPage() {
        const mount = $("kitt-trading-zone-mount");
        const heading = $("pageHeading");

        return Boolean(
            mount &&
            /trading zone/i.test(heading?.textContent || "")
        );
    }

       function inject() {
        const mount = $("kitt-trading-zone-mount");

        if (!mount || !isTradingPage()) return;
        if ($(ROOT_ID)) return;

        mount.innerHTML = "";
        mount.appendChild(createWorkspace());

        attachTabs();
        loadAccount();
    }

    function attachTabs() {
        const root = $(ROOT_ID);

        if (!root) return;

        root.querySelectorAll("[data-tab]").forEach(button => {
            button.addEventListener("click", () => {
                state.tab = button.dataset.tab;

                root.querySelectorAll("[data-tab]").forEach(tab => {
                    tab.classList.toggle(
                        "active",
                        tab.dataset.tab === state.tab
                    );
                });

                renderTab();
            });
        });
    }

    function showMessage(message, isError = false) {
        const element = $("kittZoneMessage");

        if (!element) return;

        element.hidden = false;
        element.textContent = message;
        element.classList.toggle("error", isError);
    }

    function hideMessage() {
        const element = $("kittZoneMessage");

        if (element) {
            element.hidden = true;
            element.textContent = "";
        }
    }

    async function loadAccount() {
        if (state.loading) return;

        state.loading = true;
        hideMessage();

        try {
            const [accountResult, controlResult] = await Promise.all([
                window.KITTApi.getCurrentDemoAccount({ noCache: true }),
                window.KITTApi.getControlMode({ noCache: true })
            ]);

            state.account = accountResult.account || null;
            state.metrics = accountResult.metrics || null;
            state.control = controlResult.control || null;
            state.sizingProfile = state.account
                ? (await api(`/control-api/demo-sizing-profile/${encodeURIComponent(state.account.id)}`)).profile
                : null;

            await renderTab();

        } catch (error) {
            showMessage(
                error.message || "Unable to load the virtual account.",
                true
            );
        } finally {
            state.loading = false;
        }
    }

    function accountSetupView() {
        if (!state.account) {
            return `
                <div class="kitt-zone-card">
                    <h3>Create a virtual demo account</h3>
                    <p>
                        This account uses fictional capital and a local
                        simulation ledger. It is not a broker account.
                    </p>

                    <form id="kittCreateAccount">
                        <label>
                            Account name
                            <input
                                name="name"
                                value="KITT Demo Account"
                                minlength="2"
                                maxlength="60"
                                required
                            >
                        </label>

                        <label>
                            Starting virtual capital
                            <input
                                name="starting_balance"
                                type="number"
                                min="1"
                                max="100000000"
                                step="0.01"
                                value="10000"
                                required
                            >
                        </label>

                        <label>
                            Account currency
                            <select name="currency">
                                <option>USD</option>
                                <option>EUR</option>
                                <option>GBP</option>
                                <option>NGN</option>
                            </select>
                        </label>

                        <label>
                            Simulated leverage ceiling
                            <select name="leverage_ceiling">
                                <option value="1">1:1</option>
                                <option value="2">1:2</option>
                                <option value="5">1:5</option>
                                <option value="10" selected>1:10</option>
                                <option value="20">1:20</option>
                                <option value="50">1:50</option>
                                <option value="100">1:100</option>
                            </select>
                        </label>

                        <button type="submit">
                            Create demo account
                        </button>
                    </form>
                </div>
            `;
        }

        const metrics = state.metrics || {};
        const currency = escapeHTML(
            metrics.currency || state.account.currency || "USD"
        );

        return `
           
<div class="kitt-account-summary">
    <div>
        <span>Virtual balance</span>
        <strong>${currency} ${Number(metrics.balance || 0).toFixed(2)}</strong>
    </div>

    <div>
        <span>Equity</span>
        <strong>${currency} ${Number(metrics.equity || 0).toFixed(2)}</strong>
    </div>

    <div>
        <span>Used margin</span>
        <strong>${currency} ${Number(metrics.used_margin || 0).toFixed(2)}</strong>
    </div>

    <div>
        <span>Free margin</span>
        <strong>${currency} ${Number(metrics.free_margin || 0).toFixed(2)}</strong>
    </div>

    <div>
        <span>Unrealised P&L</span>
        <strong>${currency} ${Number(metrics.unrealised_pnl || 0).toFixed(2)}</strong>
    </div>

    <div>
        <span>Open positions</span>
        <strong>${Number(metrics.open_positions || 0)}</strong>
    </div>
</div>
        `;
    }

    async function quickTradingView() {
        let binding = null;
        let bridge = null;
        let permission = null;
        let brokerSession = null;
        let brokerLatest = null;
        let brokerError = "";
        try {
            const brokerResult = await api("/live-api/profiles/default/broker");
            binding = brokerResult.binding || null;
            if (binding && binding.broker && binding.account_id) {
                const bridgeResult = await api("/live-api/profiles/default/bridge/status");
                bridge = bridgeResult.bridge || null;
                const permissionResult = await api("/live-api/profiles/default/quick-execution/permission");
                permission = permissionResult;
                const activeResult = await api("/quick-api/profiles/default/sessions/active");
                brokerSession = activeResult.session || null;
                if (!brokerSession) {
                    const latestResult = await api("/quick-api/profiles/default/sessions/latest");
                    brokerLatest = latestResult.session || null;
                }
            }
        } catch (error) {
            brokerError = error.message || "Broker Quick status is unavailable.";
        }

        state.brokerBinding = binding;
        state.brokerBridge = bridge;
        state.liveQuickPermission = permission;
        const brokerBound = Boolean(binding && binding.broker && binding.account_id);
        const accountMode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerReady = Boolean(
            brokerBound && bridge?.connected === true && bridge?.authenticated === true &&
            bridge?.trading_allowed === true && bridge?.account_snapshot_usable === true &&
            String(bridge?.account_currency || "").toUpperCase() === "USD" &&
            ["DEMO", "REAL"].includes(accountMode)
        );
        const liveArmed = permission?.armed === true;
        const displayedBrokerSession = brokerSession || brokerLatest;
        const brokerSessionPanel = displayedBrokerSession ? `
            <div class="kitt-quick-session">
                <div class="kitt-quick-session-heading">
                    <strong>MT5 Quick session ${escapeHTML(displayedBrokerSession.status)}</strong>
                    <span>${escapeHTML(displayedBrokerSession.close_reason || "No close request")}</span>
                </div>
                <div class="kitt-quick-metrics">
                    <div><span>Net session P/L</span><strong>USD ${Number(displayedBrokerSession.net_session_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Profit target</span><strong>USD ${Number(displayedBrokerSession.profit_target || 0).toFixed(2)}</strong></div>
                    <div><span>Realised P/L</span><strong>USD ${Number(displayedBrokerSession.realised_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Floating P/L</span><strong>USD ${Number(displayedBrokerSession.floating_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Costs</span><strong>USD ${Number(displayedBrokerSession.costs || 0).toFixed(2)}</strong></div>
                    <div><span>Time remaining</span><strong>${Math.floor(Number(displayedBrokerSession.remaining_seconds || 0) / 60).toString().padStart(2, "0")}:${(Number(displayedBrokerSession.remaining_seconds || 0) % 60).toString().padStart(2, "0")}</strong></div>
                    <div><span>Deadline</span><strong>${escapeHTML(new Date(displayedBrokerSession.deadline_at).toLocaleString())}</strong></div>
                </div>
                <p class="kitt-small-note">MT5 account: ${escapeHTML(binding?.broker || "")} / ${escapeHTML(binding?.account_id || "")} / ${escapeHTML(bridge?.server || "")}. Session ownership is restricted to its own MT5 positions.</p>
            </div>
        ` : `<div class="kitt-quick-session-empty">No active broker-bound Quick session for this MT5 account.</div>`;

        const brokerPanel = brokerBound ? `
            <div class="kitt-zone-card">
                <h3>MT5 Quick Trading — ${escapeHTML(accountMode)}</h3>
                <p>Run the same Quick Trading engine on the selected Headway or Exness MT5 account. KITT uses the live broker feed, broker contract sizing, stop-loss checks and session-scoped position management.</p>
                <div class="kitt-current-mode">
                    Broker connection:
                    <strong>${brokerReady ? "CONNECTED" : "NOT READY"}</strong>
                    <span>${escapeHTML(bridge?.server || binding.server_name || "")}</span>
                </div>
                ${brokerError ? `<p class="kitt-small-note">${escapeHTML(brokerError)}</p>` : ""}
                ${accountMode === "REAL" ? `
                    <form id="kittLiveQuickArmForm">
                        <label>Live Quick risk per position (%)
                            <input name="risk_percent" type="number" min="0.01" max="0.25" step="0.01" value="${Number(permission?.risk_percent || 0.25)}" required ${liveArmed ? "disabled" : ""}>
                        </label>
                        <p class="kitt-quick-target-note">Live risk is capped at 0.25% per position. Arming authorizes Quick Trading only for this exact Real account; it does not enable generic Live auto-trading.</p>
                        <button type="submit" ${(!brokerReady || liveArmed) ? "disabled" : ""}>Arm Live Quick Trading</button>
                        <button type="button" id="kittLiveQuickDisarm" ${liveArmed ? "" : "disabled"}>Disarm new Live entries</button>
                    </form>
                    <p class="kitt-small-note">Server permission: <strong>${liveArmed ? "ARMED" : "DISARMED"}</strong>. The MT5 EA must also have EnableLiveOrderExecution set to true. Disarming blocks new entries but leaves protective position closures available.</p>
                ` : `
                    <p class="kitt-small-note">Demo execution is available when the MT5 EA is attached to this exact Demo account with EnableDemoOrderExecution enabled.</p>
                `}
                <form id="kittBrokerQuickSessionForm">
                    <label>Net profit target (USD)
                        <input name="profit_target" type="number" min="10" max="500000" step="0.01" value="10" required ${(brokerSession && ["RUNNING","CLOSING"].includes(brokerSession.status)) ? "disabled" : ""}>
                    </label>
                    <div class="kitt-quick-target-note">Maximum session duration: 30 minutes. Net P/L includes realised and floating profit, commissions, fees and swaps.</div>
                    <button type="submit" ${(!brokerReady || (accountMode === "REAL" && !liveArmed) || (brokerSession && ["RUNNING","CLOSING"].includes(brokerSession.status))) ? "disabled" : ""}>Start MT5 ${accountMode === "REAL" ? "Live" : "Demo"} Quick session</button>
                    <button type="button" id="kittBrokerQuickRefresh">Refresh MT5 session</button>
                </form>
            </div>
            ${brokerSessionPanel}
        ` : `
            <div class="kitt-zone-card">
                <h3>MT5 Quick Trading</h3>
                <p>Bind a Headway or Exness MT5 account in the Real/Demo connection area to enable broker-connected Quick Trading here.</p>
            </div>
        `;

        let virtualPanel = "";
        if (state.account && String(state.account.currency || "").toUpperCase() === "USD") {
            const result = await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/active`);
            const virtualSession = result.session || null;
            const latest = virtualSession ? null : await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/latest`);
            const displaySession = virtualSession || latest?.session || null;
            const panel = displaySession ? `
                <div class="kitt-quick-session">
                    <div class="kitt-quick-session-heading"><strong>Virtual Demo session ${escapeHTML(displaySession.status)}</strong><span>${escapeHTML(displaySession.close_reason || "No close request")}</span></div>
                    <div class="kitt-quick-metrics">
                        <div><span>Net session P/L</span><strong>USD ${Number(displaySession.net_session_pnl || 0).toFixed(2)}</strong></div>
                        <div><span>Profit target</span><strong>USD ${Number(displaySession.profit_target || 0).toFixed(2)}</strong></div>
                        <div><span>Time remaining</span><strong>${Math.floor(Number(displaySession.remaining_seconds || 0) / 60).toString().padStart(2, "0")}:${(Number(displaySession.remaining_seconds || 0) % 60).toString().padStart(2, "0")}</strong></div>
                    </div>
                </div>` : `<div class="kitt-quick-session-empty">No active virtual Demo Quick session.</div>`;
            virtualPanel = `
                <div class="kitt-zone-card">
                    <h3>Virtual Demo Quick Trading</h3>
                    <p>Run the paper-ledger version independently of your connected MT5 account.</p>
                    <form id="kittQuickSessionForm">
                        <label>Net profit target (USD)
                            <input name="profit_target" type="number" min="10" max="500000" step="0.01" value="10" required ${virtualSession ? "disabled" : ""}>
                        </label>
                        <div class="kitt-quick-target-note">Maximum session duration: 30 minutes. Targets are not guaranteed returns.</div>
                        <button type="submit" ${virtualSession ? "disabled" : ""}>Create Virtual Demo session</button>
                        <button type="button" id="kittQuickRefresh">Refresh virtual session</button>
                    </form>
                </div>
                ${panel}
            `;
        } else if (!brokerBound) {
            virtualPanel = `<div class="kitt-zone-card"><h3>Virtual Demo account required</h3><p>Create a USD virtual Demo account or connect an MT5 account to use Quick Trading.</p></div>`;
        }

        return `
            ${brokerPanel}
            ${virtualPanel}
            <div class="kitt-quick-safety-note"><strong>Execution safeguards:</strong> only EURUSD and XAUUSD are eligible. New entries stop when the target or 30-minute deadline is reached. KITT closes only positions carrying the session's exact magic number and comment identity. Live entries require explicit account-bound arming; position management remains available after disarming new entries.</div>
        `;
    }

    async function configurationView() {
        const mode = state.control?.mode || "MONITOR_ONLY";
        let activeSession = null;
        if (state.account) {
            try {
                const active = await api(
                    `/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/active`
                );
                activeSession = active.session || null;
                state.quickSession = activeSession;
            } catch (error) {
                // Keep the permission controls visible; report session status as unknown.
                activeSession = { status: "UNKNOWN", error: error.message };
            }
        }
        const sessionActive = Boolean(
            activeSession && ["RUNNING", "CLOSING"].includes(activeSession.status)
        );
        const quickActive = Boolean(
            sessionActive && activeSession.execution_mode === "VIRTUAL_DEMO"
        );
        const brokerMonitorActive = Boolean(
            sessionActive && activeSession.execution_mode === "BROKER_MONITOR_ONLY"
        );
        const profileEnabled = Boolean(state.sizingProfile?.enabled);
        const longActive = mode === "AUTONOMOUS_DEMO" && profileEnabled && !sessionActive;
        const status = quickActive
            ? "QUICK TRADING HAS PRIORITY"
            : brokerMonitorActive
                ? "BROKER MONITOR SESSION ACTIVE"
                : activeSession?.status === "UNKNOWN"
                    ? "SESSION STATUS UNKNOWN"
                    : longActive
                        ? "LONG TRADING ACTIVE"
                        : mode !== "AUTONOMOUS_DEMO"
                            ? "MONITOR ONLY"
                            : !profileEnabled
                                ? "SIZING PROFILE REQUIRED"
                                : "LONG TRADING READY";
        const sessionNotice = quickActive
            ? `<p class="kitt-small-note">Quick Trading session ${escapeHTML(activeSession.status)} is active. Eligible setups are assigned to that session; Long Trading does not create separate positions until the Quick session ends.</p>`
            : brokerMonitorActive
                ? `<p class="kitt-small-note">A broker-monitor session is active and blocks virtual setup dispatch. It remains read-only; no broker orders or position closures are available.</p>`
                : activeSession?.status === "UNKNOWN"
                    ? `<p class="kitt-small-note">Active session status could not be verified. New setup dispatch remains subject to the server-side session guard.</p>`
                    : "";
        return `
            <div class="kitt-zone-card">
                <h3>Long Trading — unattended setup mode</h3>
                <p>Long Trading monitors eligible buy and sell research setups for EURUSD and XAUUSD and routes approved setups into the internal virtual Demo ledger. It can operate without a fixed profit target or 30-minute session window.</p>
                <div class="kitt-current-mode">
                    Long Trading status:
                    <strong>${escapeHTML(status)}</strong>
                </div>
                <p>To run unattended, enable Autonomous Demo and save an enabled account sizing profile. KITT still applies its risk checks and manages simulated stop-loss/take-profit levels from fresh market data. No broker orders are submitted.</p>
                <p class="kitt-small-note">Saved sizing profile: ${profileEnabled ? "ENABLED" : "DISABLED"}. ${quickActive ? "Quick Trading currently takes priority." : "A running Quick Trading session, when created, takes priority over Long Trading."}</p>
                ${sessionNotice}
                <label>
                    Long Trading permission
                    <select id="kittOperatingMode">
                        <option value="MONITOR_ONLY"
                            ${mode === "MONITOR_ONLY" ? "selected" : ""}>
                            Monitor Only — do not open virtual positions
                        </option>
                        <option value="AUTONOMOUS_DEMO"
                            ${mode === "AUTONOMOUS_DEMO" ? "selected" : ""}>
                            Autonomous Demo — allow setup-based virtual entries
                        </option>
                    </select>
                </label>
                <button id="kittSaveMode" type="button">
                    Save Long Trading permission
                </button>
                <p class="kitt-small-note">This permission controls KITT's internal simulation only. Live broker execution remains disabled.</p>
            </div>
        `;
    }

    
async function positionsView() {
    if (!state.account) {
        return "<p>Create a virtual demo account first.</p>";
    }

    const result = await window.KITTApi.getDemoPositions(
        state.account.id,
        "OPEN",
        { noCache: true }
    );

    const positions = result.positions || [];
    const currency = escapeHTML(state.account.currency || "USD");

    if (!positions.length) {
        return `
            <div class="kitt-zone-card">
                <h3>No open virtual positions</h3>
                <p>
                    The account ledger currently has no open
                    simulated positions.
                </p>
            </div>
        `;
    }

    return `
        <div class="kitt-zone-card">
            <h3>Open simulated positions</h3>
            <p>${positions.length} open position(s)</p>

            <div class="kitt-table-wrap">
                <table class="kitt-zone-table">
                    <thead>
                        <tr>
                            <th>Instrument</th>
                            <th>Direction</th>
                            <th>Volume</th>
                            <th>Entry</th>
                            <th>Current</th>
                            <th>Stop</th>
                            <th>Target</th>
                            <th>Virtual P&L</th>
                            <th>Margin</th>
                            <th>Leverage</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${positions.map(position => `
                            <tr>
                                <td>${escapeHTML(position.symbol)}</td>
                                <td>${escapeHTML(position.direction)}</td>
                                <td>${Number(position.quantity).toFixed(2)} ${escapeHTML(position.quantity_unit || "UNITS")}${position.quantity_unit === "LOTS" ? ` · contract ${Number(position.contract_size || 0).toLocaleString()}` : ""}</td>
                                <td>${Number(position.entry_price).toFixed(5)}</td>
                                <td>${Number(position.current_price).toFixed(5)}</td>
                                <td>${position.stop_loss == null ? "—" : Number(position.stop_loss).toFixed(5)}</td>
                                <td>${position.target_price == null ? "—" : Number(position.target_price).toFixed(5)}</td>
                                <td>${currency} ${Number(position.unrealised_pnl || 0).toFixed(2)}</td>
                                <td>${currency} ${Number(position.margin_used || 0).toFixed(2)}</td>
                                <td>1:${Number(position.leverage)}</td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        </div>
    `;
}


async function queueView() {
    if (!state.account) {
        return "<p>Create a virtual demo account first.</p>";
    }

    const result = await window.KITTApi.getDemoQueue(
        state.account.id,
        100,
        { noCache: true }
    );

    const queue = result.queue || [];

    return `
        <div class="kitt-zone-card">
            <h3>Simulation request history</h3>

            ${queue.length ? `
                <div class="kitt-table-wrap">
                    <table class="kitt-zone-table">
                        <thead>
                            <tr>
                                <th>Instrument</th>
                                <th>Direction</th>
                                <th>Quantity</th>
                                <th>Status</th>
                                <th>Reason</th>
                                <th>Created</th>
                            </tr>
                        </thead>

                        <tbody>
                            ${queue.map(item => `
                                <tr>
                                    <td>${escapeHTML(item.symbol)}</td>
                                    <td>${escapeHTML(item.direction)}</td>
                                    <td>${Number(item.quantity).toFixed(2)} ${escapeHTML(item.quantity_unit || "UNITS")}</td>
                                    <td>${escapeHTML(item.status)}</td>
                                    <td>${escapeHTML(item.rejection_reason || "—")}</td>
                                    <td>${escapeHTML(item.created_at)}</td>
                                </tr>
                            `).join("")}
                        </tbody>
                    </table>
                </div>
            ` : "<p>No simulation requests recorded.</p>"}
        </div>
    `;
}

    
    
async function historyView() {
    if (!state.account) {
        return "<p>Create a virtual demo account first.</p>";
    }

    const result = await window.KITTApi.getDemoHistory(
        state.account.id,
        200,
        { noCache: true }
    );

    const history = result.history || [];
    const currency = escapeHTML(state.account.currency || "USD");

    return `
        <div class="kitt-zone-card">
            <h3>Persistent account ledger</h3>
            <p>${history.length} ledger record(s)</p>

            ${history.length ? `
                <div class="kitt-table-wrap">
                    <table class="kitt-zone-table">
                        <thead>
                            <tr>
                                <th>Event</th>
                                <th>Amount</th>
                                <th>Balance after</th>
                                <th>Description</th>
                                <th>Reference</th>
                                <th>Timestamp</th>
                            </tr>
                        </thead>

                        <tbody>
                            ${history.map(item => `
                                <tr>
                                    <td>${escapeHTML(item.event_type)}</td>
                                    <td>${currency} ${Number(item.amount).toFixed(2)}</td>
                                    <td>${currency} ${Number(item.balance_after).toFixed(2)}</td>
                                    <td>${escapeHTML(item.description)}</td>
                                    <td>${escapeHTML(item.reference_id || "—")}</td>
                                    <td>${escapeHTML(item.created_at)}</td>
                                </tr>
                            `).join("")}
                        </tbody>
                    </table>
                </div>
            ` : "<p>No ledger entries found.</p>"}
        </div>
    `;
}



    function sizingProfileView() {
        if (!state.account) {
            return "<p>Create a virtual demo account before configuring its sizing profile.</p>";
        }
        const profile = state.sizingProfile || {};
        const leverageCeiling = Math.min(10, Number(state.account.leverage_ceiling || 1));
        return `
            <div class="kitt-zone-card">
                <h3>Persistent DEMO sizing profile</h3>
                <p>When enabled, this account-scoped profile supplies lot size and leverage to setup dispatch and enforces per-cycle and concurrent-position ceilings. EURUSD and XAUUSD P/L, margin and stop risk use authenticated broker contract metadata when available, with documented standard contract-size fallbacks. Saving it does not dispatch setups or open positions.</p>
                <form id="kittSizingProfileForm">
                    <label>Virtual lot size
                        <input name="quantity" type="number" min="0.01" max="1" step="0.01" value="${Number(profile.quantity || 0.01)}" required>
                    </label>
                    <label>Simulated leverage
                        <select name="leverage">
                            ${Array.from({length: leverageCeiling}, (_, i) => i + 1).map(value => `<option value="${value}" ${Number(profile.leverage || 1) === value ? "selected" : ""}>1:${value}</option>`).join("")}
                        </select>
                    </label>
                    <label>Maximum concurrent virtual positions
                        <input name="max_concurrent_positions" type="number" min="1" max="5" step="1" value="${Number(profile.max_concurrent_positions || 1)}" required>
                    </label>
                    <label>Maximum setups considered per cycle
                        <input name="max_setups_per_cycle" type="number" min="1" max="20" step="1" value="${Number(profile.max_setups_per_cycle || 5)}" required>
                    </label>
                    <label class="kitt-checkbox-label">
                        <input name="enabled" type="checkbox" ${profile.enabled ? "checked" : ""}>
                        Enable this profile as the account's saved sizing preset
                    </label>
                    <button type="submit">Save sizing profile</button>
                </form>
                <div class="kitt-small-note">
                    <strong>Unattended dispatch: disabled.</strong>
                    This profile is configuration only. Every simulated request still requires the existing permission and risk-validation path.
                </div>
            </div>
        `;
    }

    function riskView() {
        if (!state.account) {
            return "<p>Create a virtual demo account first.</p>";
        }

        return `
            <div class="kitt-zone-card">
                <h3>Account risk controls</h3>

                <div class="kitt-risk-row">
                    <span>Maximum risk per position</span>
                    <strong>
                        ${Number(state.account.max_position_risk_percent)}%
                    </strong>
                </div>

                <div class="kitt-risk-row">
                    <span>Maximum drawdown setting</span>
                    <strong>
                        ${Number(state.account.max_drawdown_percent)}%
                    </strong>
                </div>

                <div class="kitt-risk-row">
                    <span>Simulated leverage ceiling</span>
                    <strong>
                        1:${Number(state.account.leverage_ceiling)}
                    </strong>
                </div>

                <div class="kitt-risk-row">
                    <span>Live broker execution</span>
                    <strong>Disabled</strong>
                </div>

                <p class="kitt-small-note">
                    These controls apply to the virtual account.
                    They are not real-account trading instructions.
                </p>
            </div>
        `;
    }

    async function renderTab() {
        const content = $("kittZoneContent");

        if (!content) return;

        hideMessage();
        if (state.quickCountdownTimer) {
            window.clearInterval(state.quickCountdownTimer);
            state.quickCountdownTimer = null;
        }
        if (state.quickRefreshTimer) {
            window.clearInterval(state.quickRefreshTimer);
            state.quickRefreshTimer = null;
        }
        content.innerHTML = "<p>Loading workspace...</p>";

        try {
            let html;

            switch (state.tab) {
                case "account":
                    html = accountSetupView();
                    break;

                case "quick":
                    html = await quickTradingView();
                    break;

                case "configuration":
                    html = await configurationView();
                    break;

                case "sizing":
                    html = sizingProfileView();
                    break;

                case "positions":
                    html = await positionsView();
                    break;

                case "queue":
                    html = await queueView();
                    break;

                case "history":
                    html = await historyView();
                    break;

                case "risk":
                    html = riskView();
                    break;

                default:
                    html = "<p>Workspace unavailable.</p>";
            }

            content.innerHTML = html;
            attachFormEvents();

        } catch (error) {
            content.innerHTML = "";
            showMessage(error.message, true);
        }
    }

    function attachFormEvents() {
        const quickRemaining = $("kittQuickRemaining");
        if (quickRemaining) {
            let remaining = Math.max(0, Number(quickRemaining.dataset.remaining || 0));
            const updateClock = () => {
                const minutes = Math.floor(remaining / 60).toString().padStart(2, "0");
                const seconds = (remaining % 60).toString().padStart(2, "0");
                quickRemaining.textContent = minutes + ":" + seconds;
                if (remaining <= 0) {
                    if (state.quickCountdownTimer) {
                        window.clearInterval(state.quickCountdownTimer);
                        state.quickCountdownTimer = null;
                    }
                    if (quickRemaining.dataset.status === "RUNNING") {
                        quickRemaining.dataset.status = "REFRESHING";
                        window.setTimeout(() => renderTab(), 0);
                    }
                    return;
                }
                remaining = Math.max(0, remaining - 1);
            };
            updateClock();
            if (remaining > 0) state.quickCountdownTimer = window.setInterval(updateClock, 1000);
            if (["RUNNING", "CLOSING"].includes(quickRemaining.dataset.status)) {
                state.quickRefreshTimer = window.setInterval(() => {
                    if (state.tab === "quick") renderTab();
                }, 15000);
            }
        }

        const createForm = $("kittCreateAccount");

        if (createForm) {
            createForm.addEventListener("submit", async event => {
                event.preventDefault();

                const form = new FormData(createForm);

                const payload = {
                    name: form.get("name"),
                    starting_balance: Number(
                        form.get("starting_balance")
                    ),
                    currency: form.get("currency"),
                    leverage_ceiling: Number(
                        form.get("leverage_ceiling")
                    )
                };

                try {
                    await api("/demo-api/accounts", {
                        method: "POST",
                        body: JSON.stringify(payload)
                    });

                    await loadAccount();
                    showMessage("Virtual demo account created.");

                } catch (error) {
                    showMessage(error.message, true);
                }
            });
        }


        const quickForm = $("kittQuickSessionForm");
        if (quickForm) {
            quickForm.addEventListener("submit", async event => {
                event.preventDefault();
                const submit = quickForm.querySelector('button[type="submit"]');
                if (submit) submit.disabled = true;
                try {
                    const target = Number(new FormData(quickForm).get("profit_target"));
                    await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions`, {
                        method: "POST",
                        body: JSON.stringify({ profit_target: target })
                    });
                    showMessage("Virtual Quick Trading session created. Broker execution remains disabled.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    if (submit) submit.disabled = false;
                }
            });
        }

        const liveArmForm = $("kittLiveQuickArmForm");
        if (liveArmForm) {
            liveArmForm.addEventListener("submit", async event => {
                event.preventDefault();
                const submit = liveArmForm.querySelector('button[type="submit"]');
                if (submit) submit.disabled = true;
                try {
                    const riskPercent = Number(new FormData(liveArmForm).get("risk_percent"));
                    await api("/live-api/profiles/default/quick-execution/permission", {
                        method: "PUT",
                        body: JSON.stringify({ confirm_live_risk: true, risk_percent: riskPercent })
                    });
                    showMessage("Live Quick permission armed for the selected Real MT5 account. The EA Live switch must also be enabled.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    if (submit) submit.disabled = false;
                }
            });
        }

        const liveDisarm = $("kittLiveQuickDisarm");
        if (liveDisarm) {
            liveDisarm.addEventListener("click", async () => {
                liveDisarm.disabled = true;
                try {
                    await api("/live-api/profiles/default/quick-execution/permission", { method: "DELETE" });
                    showMessage("New Live entries disarmed. Existing session positions remain eligible for protective management.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    liveDisarm.disabled = false;
                }
            });
        }

        const brokerQuickForm = $("kittBrokerQuickSessionForm");
        if (brokerQuickForm) {
            brokerQuickForm.addEventListener("submit", async event => {
                event.preventDefault();
                const submit = brokerQuickForm.querySelector('button[type="submit"]');
                if (submit) submit.disabled = true;
                try {
                    const target = Number(new FormData(brokerQuickForm).get("profit_target"));
                    const accountId = state.brokerBinding?.account_id;
                    if (!accountId) throw new Error("No broker account is bound to this profile.");
                    await api(`/quick-api/accounts/${encodeURIComponent(accountId)}/sessions`, {
                        method: "POST",
                        body: JSON.stringify({
                            profit_target: target,
                            execution_mode: "BROKER_MONITOR_ONLY",
                            profile_id: "default"
                        })
                    });
                    showMessage("MT5 Quick Trading session created. Approved signals will be routed through the account-specific execution gates.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    if (submit) submit.disabled = false;
                }
            });
        }

        const brokerQuickRefresh = $("kittBrokerQuickRefresh");
        if (brokerQuickRefresh) {
            brokerQuickRefresh.addEventListener("click", renderTab);
        }

        const quickRefresh = $("kittQuickRefresh");
        if (quickRefresh) {
            quickRefresh.addEventListener("click", renderTab);
        }

        const sizingForm = $("kittSizingProfileForm");
        if (sizingForm) {
            sizingForm.addEventListener("submit", async event => {
                event.preventDefault();
                const form = new FormData(sizingForm);
                const payload = {
                    account_id: state.account.id,
                    quantity: Number(form.get("quantity")),
                    leverage: Number(form.get("leverage")),
                    max_concurrent_positions: Number(form.get("max_concurrent_positions")),
                    max_setups_per_cycle: Number(form.get("max_setups_per_cycle")),
                    enabled: form.get("enabled") === "on"
                };
                try {
                    const result = await api("/control-api/demo-sizing-profile", {
                        method: "PUT",
                        body: JSON.stringify(payload)
                    });
                    state.sizingProfile = result.profile;
                    showMessage("DEMO sizing profile saved. Automatic dispatch remains disabled.");
                    renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                }
            });
        }

        const refresh = $("kittReloadAccount");

        if (refresh) {
            refresh.addEventListener("click", loadAccount);
        }

        const saveMode = $("kittSaveMode");

        if (saveMode) {
            saveMode.addEventListener("click", async () => {
                const mode = $("kittOperatingMode").value;

                try {
                    const result = await api(
                        "/control-api/mode",
                        {
                            method: "PUT",
                            body: JSON.stringify({
                                mode,
                                reason: "Changed from Trading Zone"
                            })
                        }
                    );

                    state.control = result.control;

                    showMessage(
                        `Operating mode changed to ${mode}.`
                    );

                    renderTab();

                } catch (error) {
                    showMessage(error.message, true);
                }
            });
        }
    }

        function observeNavigation() {
        const page = $("pageContent");

        if (!page) return;

        let scheduled = false;

        const observer = new MutationObserver(() => {
            if (scheduled) return;
            scheduled = true;

            queueMicrotask(() => {
                scheduled = false;

                if (isTradingPage()) {
                    inject();
                } else {
                    const root = $(ROOT_ID);
                    if (root) root.remove();
                }
            });
        });

        observer.observe(page, {
            childList: true,
            subtree: true,
            characterData: true
        });

        inject();
    }

    function start() {
        observeNavigation();
    }

    if (document.readyState === "loading") {
        document.addEventListener(
            "DOMContentLoaded",
            start,
            { once: true }
        );
    } else {
        start();
    }
})();
