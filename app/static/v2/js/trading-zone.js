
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
        brokerRefreshTimer: null,
        rendering: false,
        renderToken: 0,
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
                        TRADING CONTROL CENTRE
                    </span>
                    <h2>Trading Zone</h2>
                    <p>
                        Configure KITT's virtual Demo and broker-connected MT5 trading modes.
                    </p>
                </div>

                <span class="kitt-demo-tag">
                    DEMO / LIVE QUICK + LONG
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

    async function brokerConnectionView() {
        const [bindingResult, bridgeResult, discoveryResult] = await Promise.allSettled([
            api("/live-api/profiles/default/broker"),
            api("/live-api/profiles/default/bridge/status"),
            api("/live-api/profiles/default/bridge/discovery/pending")
        ]);
        const binding = bindingResult.status === "fulfilled"
            ? (bindingResult.value.binding || null) : null;
        const bridge = bridgeResult.status === "fulfilled"
            ? (bridgeResult.value.bridge || null) : null;
        const discoveries = discoveryResult.status === "fulfilled"
            ? (discoveryResult.value.discoveries || []) : [];
        const bindingUnavailable = bindingResult.status === "rejected";
        const bridgeUnavailable = bridgeResult.status === "rejected";
        const paired = Boolean(binding?.broker && binding?.account_id);
        const connected = bridge?.connected === true && bridge?.authenticated === true;
        const mode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const modeLabel = bridgeUnavailable ? "MODE UNAVAILABLE"
            : mode === "DEMO" ? "BROKER DEMO"
            : mode === "REAL" ? "REAL ACCOUNT"
            : mode === "CONTEST" ? "CONTEST ACCOUNT" : "MODE UNKNOWN";
        const status = bindingUnavailable ? "BINDING STATUS UNAVAILABLE"
            : !paired ? "NOT PAIRED"
            : bridgeUnavailable ? "BRIDGE STATUS UNAVAILABLE"
            : connected ? "CONNECTED" : bridge?.status === "PROFILE_BINDING_MISMATCH"
                ? "IDENTITY MISMATCH" : "MT5 OFFLINE / HEARTBEAT STALE";
        const sameBinding = item => paired &&
            String(binding.broker || "") === String(item.broker || "") &&
            String(binding.account_id || "") === String(item.account_id || "") &&
            String(binding.server_name || "").toLowerCase() === String(item.server_name || "").toLowerCase() &&
            String(binding.terminal_id || "") === String(item.terminal_id || "");
        const pendingCards = discoveries.length ? discoveries.map(item => {
            const alreadyCurrent = sameBinding(item);
            const approvalBlocked = bindingUnavailable || (paired && !alreadyCurrent);
            return `
                <div class="kitt-zone-card">
                    <div class="kitt-risk-row"><span>Discovered account</span><strong>${escapeHTML(item.broker)} · ${escapeHTML(item.account_id)}</strong></div>
                    <div class="kitt-risk-row"><span>MT5 server</span><strong>${escapeHTML(item.server_name)}</strong></div>
                    <div class="kitt-risk-row"><span>Account mode reported by MT5</span><strong>${escapeHTML(item.account_trade_mode || "UNKNOWN")}</strong></div>
                    <p class="kitt-small-note">${approvalBlocked
                        ? bindingUnavailable
                            ? "The current account binding could not be verified. Approval is disabled until KITT can confirm whether another account is already paired."
                            : "A different account or terminal is currently paired. Safely release that binding after its positions and commands are reconciled, then approve this discovery."
                        : alreadyCurrent ? "This terminal identity is already paired." : "Approve only if this is the MT5 terminal and account you intend KITT to monitor."}</p>
                    <div class="kitt-zone-actions">
                        <button type="button" data-kitt-approve-discovery="${escapeHTML(item.request_id)}" ${approvalBlocked || alreadyCurrent ? "disabled" : ""}>Approve this MT5 account</button>
                        <button type="button" class="btn btn-secondary" data-kitt-reject-discovery="${escapeHTML(item.request_id)}">Reject</button>
                    </div>
                </div>`;
        }).join("") : `<p class="kitt-small-note">${discoveryResult.status === "fulfilled"
            ? "No pending MT5 account discovery. Log in to Headway or Exness inside MT5; KITT will request approval when the EA reports the terminal identity."
            : "Pending discovery status is temporarily unavailable. Refresh the Account Setup tab after the dashboard API recovers."}</p>`;
        const accountDetails = bindingUnavailable ? `
            <div class="kitt-risk-row"><span>Broker account</span><strong>Unable to verify</strong></div>
            <div class="kitt-risk-row"><span>Terminal link</span><strong>BINDING STATUS UNAVAILABLE</strong></div>
            <p class="kitt-small-note">KITT could not confirm the saved broker binding. This is not evidence that the profile is unpaired. Do not switch MT5 accounts or approve a new discovery until the dashboard API can verify the current binding.</p>
        ` : paired ? `
            <div class="kitt-risk-row"><span>Broker</span><strong>${escapeHTML(binding.broker)}</strong></div>
            <div class="kitt-risk-row"><span>MT5 account</span><strong>${escapeHTML(binding.account_id)}</strong></div>
            <div class="kitt-risk-row"><span>Server</span><strong>${escapeHTML(binding.server_name || "Not recorded")}</strong></div>
            <div class="kitt-risk-row"><span>Terminal link</span><strong>${escapeHTML(status)}</strong></div>
            <div class="kitt-risk-row"><span>Account type</span><strong>${escapeHTML(modeLabel)}${connected ? "" : " · last reported"}</strong></div>
            <div class="kitt-risk-row"><span>Trading permission in MT5</span><strong>${bridge?.trading_allowed === true ? "Enabled" : "Disabled / unavailable"}</strong></div>
            <p class="kitt-small-note">${connected
                ? "The signed MT5 heartbeat currently matches the approved broker, account, server and terminal identity. This confirms telemetry only; it does not authorize broker orders."
                : bridgeUnavailable
                    ? "The broker binding is known, but current MT5 connection health could not be checked. Treat the terminal as unavailable; new entries remain blocked until a fresh authenticated heartbeat is confirmed."
                    : escapeHTML(bridge?.blocked_reason || "The account binding is saved, but a fresh authenticated MT5 heartbeat is not available. New entries remain blocked; existing positions must be reconciled after reconnect.")}</p>
        ` : `
            <div class="kitt-risk-row"><span>Broker account</span><strong>Not paired</strong></div>
            <div class="kitt-risk-row"><span>Connection source</span><strong>Authenticated MT5 EA discovery</strong></div>
            <p class="kitt-small-note">Open MT5, sign in to Headway or Exness, attach the KITT EA and allow its signed discovery request. KITT does not collect or store your broker password.</p>
        `;
        return `
            <section class="kitt-zone-card" id="kittBrokerAccountPanel">
                <h3>MT5 broker account</h3>
                <p>One approved MT5 account per KITT profile. Broker identity and Demo/Real mode are read from the authenticated terminal, not typed into this dashboard.</p>
                ${accountDetails}
                ${paired && !bindingUnavailable ? `<div class="kitt-zone-actions"><button type="button" class="btn btn-secondary" data-kitt-release-account>Release this account for switching</button></div>
                    <p class="kitt-small-note">Release is permitted only after MT5 reports a fresh complete flat-position snapshot, Algo Trading is disabled and all execution commands are reconciled. A blocked release protects open positions and unresolved orders.</p>` : ""}
                <h4>Pending MT5 account approvals</h4>
                ${pendingCards}
                <p class="kitt-small-note">DEMO here means the broker's MT5 Demo account. It is separate from the internal Virtual Demo ledger shown above. REAL account detection never arms Live execution.</p>
            </section>`;
    }

    async function accountSetupView() {
        const brokerPanel = await brokerConnectionView();
        if (!state.account) {
            return `
                ${brokerPanel}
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
            ${brokerPanel}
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
        const environment = document.querySelector(".mode-button.selected")?.dataset.mode === "real"
            ? "REAL" : "DEMO";
        let binding = null;
        let bridge = null;
        let livePermission = { armed: false, risk_percent: 0.25 };
        try {
            const [bindingResult, bridgeResult, permissionResult] = await Promise.all([
                api("/live-api/profiles/default/broker"),
                api("/live-api/profiles/default/bridge/status"),
                api("/live-api/profiles/default/quick-execution/permission")
            ]);
            binding = bindingResult.binding || null;
            bridge = bridgeResult.bridge || null;
            livePermission = permissionResult || livePermission;
        } catch (_) {
            // A missing broker pairing must not block Virtual Demo Quick Trading.
        }

        const brokerReady = Boolean(
            binding?.broker && binding?.account_id && binding?.server_name &&
            bridge?.connected === true && bridge?.authenticated === true &&
            bridge?.trading_allowed === true && bridge?.account_snapshot_usable === true &&
            String(bridge?.account_currency || "").toUpperCase() === "USD"
        );
        const bridgeMode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerModeMatches = brokerReady &&
            ((environment === "REAL" && bridgeMode === "REAL") ||
             (environment === "DEMO" && bridgeMode === "DEMO"));
        const brokerAvailable = brokerModeMatches;
        const virtualAvailable = environment === "DEMO" && Boolean(state.account) &&
            String(state.account.currency || "").toUpperCase() === "USD";

        if (state.quickEnvironment !== environment) {
            state.quickEnvironment = environment;
            state.quickSource = environment === "REAL" ? "BROKER_MONITOR_ONLY" : "VIRTUAL_DEMO";
        }
        if (environment === "REAL") state.quickSource = "BROKER_MONITOR_ONLY";
        if (state.quickSource === "VIRTUAL_DEMO" && !virtualAvailable && brokerAvailable) {
            state.quickSource = "BROKER_MONITOR_ONLY";
        }

        let activeResult = { session: null };
        if (state.quickSource === "BROKER_MONITOR_ONLY" && binding?.account_id) {
            activeResult = await api("/quick-api/profiles/default/sessions/active");
        } else if (state.quickSource === "VIRTUAL_DEMO" && state.account) {
            activeResult = await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/active`);
        }
        state.quickSession = activeResult.session || null;
        const session = state.quickSession;
        let displaySession = session;
        if (!displaySession && state.quickSource === "VIRTUAL_DEMO" && state.account) {
            const latest = await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/latest`);
            displaySession = latest.session || null;
        } else if (!displaySession && state.quickSource === "BROKER_MONITOR_ONLY" && binding?.account_id) {
            const latest = await api("/quick-api/profiles/default/sessions/latest");
            displaySession = latest.session || null;
        } else if (!displaySession && state.quickSource === "BROKER_MONITOR_ONLY" && binding?.account_id) {
            const latest = await api("/quick-api/profiles/default/sessions/latest");
            displaySession = latest.session || null;
        }
        const sessionPanel = displaySession ? `
            <div class="kitt-quick-session">
                <div class="kitt-quick-session-heading">
                    <strong>Session ${escapeHTML(displaySession.status)}</strong>
                    <span>${escapeHTML(displaySession.close_reason || "No close request")}</span>
                </div>
                <div class="kitt-quick-metrics">
                    <div><span>Net session P/L</span><strong>USD ${Number(displaySession.net_session_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Profit target</span><strong>USD ${Number(displaySession.profit_target).toFixed(2)}</strong></div>
                    <div><span>Realised P/L</span><strong>USD ${Number(displaySession.realised_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Floating P/L</span><strong>USD ${Number(displaySession.floating_pnl || 0).toFixed(2)}</strong></div>
                    <div><span>Costs</span><strong>USD ${Number(displaySession.costs || 0).toFixed(2)}</strong></div>
                    <div><span>Time remaining</span><strong id="kittQuickRemaining" data-status="${escapeHTML(displaySession.status)}" data-remaining="${Number(displaySession.remaining_seconds || 0)}">${Math.floor(Number(displaySession.remaining_seconds || 0) / 60).toString().padStart(2, "0")}:${(Number(displaySession.remaining_seconds || 0) % 60).toString().padStart(2, "0")}</strong></div>
                    <div><span>Deadline</span><strong>${escapeHTML(new Date(displaySession.deadline_at).toLocaleString())}</strong></div>
                </div>
                <p class="kitt-small-note">Execution mode: ${escapeHTML(displaySession.execution_mode || "VIRTUAL_DEMO")}. Broker sessions track only positions tagged to this session's immutable MT5 identity.</p>
            </div>
        ` : `<div class="kitt-quick-session-empty">No active Quick Trading session for this account.</div>`;

        let sourceOptions = "";
        if (environment === "REAL") {
            sourceOptions = `<option value="BROKER_MONITOR_ONLY">Connected MT5 Live account</option>`;
        } else {
            if (virtualAvailable) {
                sourceOptions += `<option value="VIRTUAL_DEMO" ${state.quickSource === "VIRTUAL_DEMO" ? "selected" : ""}>Virtual Demo account</option>`;
            }
            if (brokerAvailable) {
                sourceOptions += `<option value="BROKER_MONITOR_ONLY" ${state.quickSource === "BROKER_MONITOR_ONLY" ? "selected" : ""}>MT5 Demo account (${escapeHTML(binding.broker)} ${escapeHTML(binding.account_id)})</option>`;
            } else if (state.quickSource === "BROKER_MONITOR_ONLY") {
                sourceOptions += `<option value="BROKER_MONITOR_ONLY" selected disabled>MT5 Demo account · terminal unavailable</option>`;
            }
            if (!sourceOptions) sourceOptions = `<option value="" disabled selected>No Demo account available</option>`;
        }
        const liveArmPanel = environment === "REAL" && brokerAvailable &&
            livePermission.configured_armed !== true ? `
            <div class="kitt-zone-card">
                <h3>Arm Live Quick Trading</h3>
                <p>Live entries require a separate explicit permission. Risk is capped at 0.25% of equity per position. The MT5 EA must also have EnableLiveOrderExecution set to true.</p>
                <label>Risk per position (%)
                    <input id="kittLiveQuickRisk" type="number" min="0.01" max="0.25" step="0.01" value="0.10">
                </label>
                <label class="kitt-quick-confirm"><input id="kittLiveQuickConfirm" type="checkbox"> I understand this authorizes real-money Quick Trading orders on the selected account.</label>
                <button type="button" id="kittArmLiveQuick">Arm Live Quick Trading</button>
            </div>
        ` : "";
        const liveDisarmPanel = environment === "REAL" && livePermission.configured_armed === true ? `
            <div class="kitt-zone-card">
                <h3>Live Quick permission is configured</h3>
                <p>${livePermission.armed === true ? `New entries are permitted at ${Number(livePermission.risk_percent || 0.25).toFixed(2)}% risk per position.` : "The account or terminal is not currently ready, so new entries are blocked."} Disarming removes the stored permission while leaving protective position management available when the MT5 terminal reconnects.</p>
                <button type="button" id="kittLiveQuickDisarm">Disarm new Live entries</button>
            </div>
        ` : "";
        const brokerUnavailable = environment === "REAL" && !brokerAvailable ? `
            <div class="kitt-zone-card">
                <h3>Live broker connection required</h3>
                <p>Choose and bind your Headway or Exness account in the Live section, log in through MT5, and pair the authenticated connector. Quick Trading will remain unavailable until the bridge confirms the matching REAL account and trading permissions.</p>
            </div>
        ` : "";
        const sourceSelect = environment === "DEMO" ? `
            <label>Quick Trading account
                <select name="quick_source" id="kittQuickSource">${sourceOptions}</select>
            </label>
        ` : `<input type="hidden" name="quick_source" value="BROKER_MONITOR_ONLY">`;
        const canStart = state.quickSource === "VIRTUAL_DEMO"
            ? virtualAvailable : brokerAvailable && (environment !== "REAL" || livePermission.armed === true);
        const createLabel = state.quickSource === "VIRTUAL_DEMO"
            ? "Create Virtual Demo session" : environment === "REAL"
                ? "Start Live Quick session" : "Start MT5 Demo Quick session";

        return `
            <div class="kitt-zone-card">
                <h3>Quick Trading</h3>
                <p>Set a net-profit target and a maximum 30-minute window. KITT stops new entries at the target or deadline, then manages only positions owned by this Quick session. Demo and Live use the same signal intelligence, but Live entries require explicit arming.</p>
                <div class="kitt-quick-account-state">
                    <strong>${environment === "REAL" ? "LIVE ACCOUNT" : "DEMO ENVIRONMENT"}</strong>
                    <span>${brokerAvailable ? `${escapeHTML(binding.broker)} · ${escapeHTML(binding.account_id)} · ${escapeHTML(bridge.server)}` : environment === "REAL" ? "No verified Live account" : virtualAvailable ? "Virtual Demo available" : "Create a USD Virtual Demo account or pair an MT5 Demo account."}</span>
                    ${environment === "REAL" ? `<span>Live Quick permission: ${livePermission.armed === true ? "ARMED" : livePermission.configured_armed === true ? "STORED · TERMINAL NOT READY" : "NOT ARMED"}</span>` : ""}
                </div>
                ${sourceSelect}
                <form id="kittQuickSessionForm">
                    <label>Net profit target (USD)
                        <input name="profit_target" type="number" min="10" max="500000" step="0.01" value="10" required ${session ? "disabled" : ""}>
                    </label>
                    <div class="kitt-quick-target-note">Allowed target: USD 10 to USD 500,000. Targets are not guaranteed returns.</div>
                    <button type="submit" ${session || !canStart ? "disabled" : ""}>${createLabel}</button>
                    <button type="button" id="kittQuickRefresh">Refresh session</button>
                </form>
            </div>
            ${brokerUnavailable}
            ${liveArmPanel}
            ${liveDisarmPanel}
            ${sessionPanel}
            <div class="kitt-quick-safety-note"><strong>${environment === "REAL" ? "LIVE EXECUTION IS RISK-GATED." : "DEMO EXECUTION AVAILABLE."}</strong> Broker entries are limited to fresh approved KITT signals, broker-calculated volume and this session's unique MT5 magic/comment identity. Live risk is capped at 0.25% per position. Protective closes remain available if Live entry permission is later disarmed.</div>
        `;
    }

    async function configurationView() {
        const mode = state.control?.mode || "MONITOR_ONLY";
        let activeSession = null;
        if (state.account) {
            try {
                const active = await api("/quick-api/accounts/" + encodeURIComponent(state.account.id) + "/sessions/active");
                activeSession = active.session || null;
                state.quickSession = activeSession;
            } catch (error) {
                activeSession = { status: "UNKNOWN", error: error.message };
            }
        }
        const sessionActive = Boolean(activeSession && ["RUNNING", "CLOSING"].includes(activeSession.status));
        const quickActive = Boolean(sessionActive && activeSession.execution_mode === "VIRTUAL_DEMO");
        const brokerMonitorActive = Boolean(sessionActive && activeSession.execution_mode === "BROKER_MONITOR_ONLY");
        const profileEnabled = Boolean(state.sizingProfile?.enabled);
        const longActive = mode === "AUTONOMOUS_DEMO" && profileEnabled && !sessionActive;
        const status = quickActive ? "QUICK TRADING HAS PRIORITY"
            : brokerMonitorActive ? "BROKER MONITOR SESSION ACTIVE"
            : activeSession?.status === "UNKNOWN" ? "SESSION STATUS UNKNOWN"
            : longActive ? "VIRTUAL LONG TRADING ACTIVE"
            : mode !== "AUTONOMOUS_DEMO" ? "MONITOR ONLY"
            : !profileEnabled ? "SIZING PROFILE REQUIRED" : "VIRTUAL LONG TRADING READY";
        const sessionNotice = quickActive
            ? '<p class="kitt-small-note">Quick Trading session ' + escapeHTML(activeSession.status) + ' is active. Virtual Long Trading waits until the Quick session ends.</p>'
            : brokerMonitorActive
                ? '<p class="kitt-small-note">A broker-bound Quick session is active. Its MT5 entries and protective closures remain isolated from Long Trading.</p>'
                : activeSession?.status === "UNKNOWN"
                    ? '<p class="kitt-small-note">Active session status could not be verified. New virtual entries remain subject to the server-side session guard.</p>'
                    : "";

        let binding = null, bridge = null, ownership = null;
        let activation = { enabled: false, reason: "Long Trading has not been activated." };
        try {
            const results = await Promise.all([
                api("/live-api/profiles/default/broker", { noCache: true }),
                api("/live-api/profiles/default/bridge/status", { noCache: true }),
                api("/live-api/profiles/default/long-execution/ownership", { noCache: true }),
                api("/live-api/profiles/default/long-execution/activation", { noCache: true })
            ]);
            binding = results[0].binding || null;
            bridge = results[1].bridge || null;
            ownership = results[2].ownership || null;
            activation = results[3].activation || activation;
        } catch (error) {
            activation = { ...activation, reason: error.message || "Broker status is unavailable." };
        }
        const brokerReady = Boolean(binding?.broker && binding?.account_id && binding?.server_name &&
            bridge?.connected === true && bridge?.authenticated === true &&
            bridge?.trading_allowed === true && bridge?.account_snapshot_usable === true &&
            String(bridge?.server || "").toLowerCase() === String(binding?.server_name || "").toLowerCase());
        const accountMode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerLabel = binding
            ? escapeHTML(binding.broker) + " · " + escapeHTML(binding.account_id) + " · " + escapeHTML(binding.server_name)
            : "No broker account paired";
        const runtimeLabel = activation.enabled ? "ACTIVE — " + escapeHTML(accountMode)
            : activation.configured_enabled ? "PAUSED — account or permission check failed" : "OFF";
        const runtimeConfigured = activation.configured_enabled === true;
        const runtimeAction = runtimeConfigured ? "Disable broker Long Trading" : "Enable broker Long Trading";
        const ownershipLabel = ownership
            ? "Bound · Magic " + escapeHTML(ownership.magic_number) + " · " + escapeHTML(ownership.comment_tag)
            : "Not yet bound to this MT5 account";
        return '<div class="kitt-zone-card">' +
            '<h3>Long Trading — unattended setup mode</h3>' +
            '<p>Virtual Long Trading monitors eligible buy and sell research setups for EURUSD and XAUUSD in the internal Demo ledger. It remains separate from the broker-connected Long engine below.</p>' +
            '<div class="kitt-current-mode">Virtual Long Trading status: <strong>' + escapeHTML(status) + '</strong></div>' +
            '<p>Enable Autonomous Demo and save an enabled sizing profile to run the internal simulation. This mode does not submit MT5 orders.</p>' +
            '<p class="kitt-small-note">Saved virtual sizing profile: ' + (profileEnabled ? "ENABLED" : "DISABLED") + '. ' +
            (quickActive ? "Quick Trading currently takes priority." : "A running Quick Trading session, when created, takes priority over Virtual Long Trading.") + '</p>' +
            sessionNotice +
            '<label>Virtual Long Trading permission<select id="kittOperatingMode">' +
            '<option value="MONITOR_ONLY" ' + (mode === "MONITOR_ONLY" ? "selected" : "") + '>Monitor Only — do not open virtual positions</option>' +
            '<option value="AUTONOMOUS_DEMO" ' + (mode === "AUTONOMOUS_DEMO" ? "selected" : "") + '>Autonomous Demo — allow setup-based virtual entries</option>' +
            '</select></label>' +
            '<button id="kittSaveMode" type="button">Save Virtual Long Trading permission</button>' +
            '</div>' +
            '<div class="kitt-zone-card">' +
            '<h3>Broker-connected Long Trading — MQL5</h3>' +
            '<p>The scheduler scans approved setups, publishes them to the terminal, and queues an entry only after the terminal acknowledges the setup and KITT Long risk checks pass.</p>' +
            '<div class="kitt-current-mode">Broker account: <strong>' + brokerLabel + '</strong></div>' +
            '<p class="kitt-small-note">Terminal: ' + (brokerReady ? "Authenticated and account-matched" : "Not ready — pair the selected broker and connect its matching MT5 terminal.") + '</p>' +
            '<p class="kitt-small-note">Ownership: ' + ownershipLabel + '</p>' +
            '<p class="kitt-small-note">Runtime: <strong>' + runtimeLabel + '</strong>' +
            (activation.reason ? " · " + escapeHTML(activation.reason) : "") + '</p>' +
            '<p class="kitt-small-note">Account mode: ' + escapeHTML(accountMode) + '. Long Live requires its own separate permission and the MQL5 Live Long switch. Quick permission is never reused.</p>' +
            '<div class="kitt-zone-actions">' +
            '<button id="kittLongBind" type="button" ' + (brokerReady ? "" : "disabled") + '>Bind Long ownership</button>' +
            '<button id="kittLongActivation" type="button" ' + (brokerReady ? "" : "disabled") + '>' + runtimeAction + '</button>' +
            '</div>' +
            '<p class="kitt-small-note">Disabling Long pauses new entries and quarantines pending commands. Existing positions remain identifiable for protective management and reconciliation.</p>' +
            '</div>';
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

        const renderToken = ++state.renderToken;
        const requestedTab = state.tab;
        state.rendering = true;
        hideMessage();
        if (state.quickCountdownTimer) {
            window.clearInterval(state.quickCountdownTimer);
            state.quickCountdownTimer = null;
        }
        if (state.quickRefreshTimer) {
            window.clearInterval(state.quickRefreshTimer);
            state.quickRefreshTimer = null;
        }
        if (state.brokerRefreshTimer) {
            window.clearInterval(state.brokerRefreshTimer);
            state.brokerRefreshTimer = null;
        }
        content.innerHTML = "<p>Loading workspace...</p>";

        try {
            let html;

            switch (requestedTab) {
                case "account":
                    html = await accountSetupView();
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

            if (renderToken !== state.renderToken || requestedTab !== state.tab) return;
            content.innerHTML = html;
            attachFormEvents();

        } catch (error) {
            if (renderToken !== state.renderToken || requestedTab !== state.tab) return;
            content.innerHTML = "";
            showMessage(error.message, true);
        } finally {
            if (renderToken === state.renderToken) state.rendering = false;
        }
    }

    function attachFormEvents() {
        if (state.tab === "account") {
            state.brokerRefreshTimer = window.setInterval(() => {
                if (state.tab === "account" && !state.loading && !state.rendering) renderTab();
            }, 15000);
        }

        document.querySelectorAll("[data-kitt-approve-discovery]").forEach(button => {
            button.addEventListener("click", async () => {
                const requestId = button.dataset.kittApproveDiscovery;
                button.disabled = true;
                try {
                    await api("/live-api/profiles/default/bridge/discovery/approve", {
                        method: "POST", body: JSON.stringify({ request_id: requestId })
                    });
                    showMessage("MT5 account approved and paired. Waiting for its next authenticated heartbeat.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message || "MT5 account approval failed.", true);
                    button.disabled = false;
                }
            });
        });

        document.querySelectorAll("[data-kitt-reject-discovery]").forEach(button => {
            button.addEventListener("click", async () => {
                const requestId = button.dataset.kittRejectDiscovery;
                button.disabled = true;
                try {
                    await api("/live-api/profiles/default/bridge/discovery/reject", {
                        method: "POST", body: JSON.stringify({ request_id: requestId })
                    });
                    showMessage("MT5 account discovery rejected.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message || "MT5 account rejection failed.", true);
                    button.disabled = false;
                }
            });
        });

        const releaseAccount = document.querySelector("[data-kitt-release-account]");
        if (releaseAccount) {
            releaseAccount.addEventListener("click", async () => {
                if (!window.confirm("Release this MT5 account binding? KITT will block the switch unless the terminal is freshly reconciled, flat, Algo Trading is disabled and no execution commands remain unresolved.")) return;
                releaseAccount.disabled = true;
                try {
                    await api("/live-api/profiles/default/broker", { method: "DELETE" });
                    showMessage("MT5 account binding released. Log in to the new account in MT5 and approve its signed discovery.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message || "Account release was blocked by a safety check.", true);
                    releaseAccount.disabled = false;
                }
            });
        }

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
                    if (state.tab === "quick" && !state.rendering) renderTab();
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
                    const form = new FormData(quickForm);
                    const target = Number(form.get("profit_target"));
                    const source = String(form.get("quick_source") || state.quickSource || "VIRTUAL_DEMO");
                    if (source === "BROKER_MONITOR_ONLY") {
                        const bindingResult = await api("/live-api/profiles/default/broker");
                        const accountId = bindingResult.binding?.account_id;
                        if (!accountId) throw new Error("No broker account is bound to this profile.");
                        await api(`/quick-api/accounts/${encodeURIComponent(accountId)}/sessions`, {
                            method: "POST",
                            body: JSON.stringify({
                                profit_target: target,
                                execution_mode: "BROKER_MONITOR_ONLY",
                                profile_id: "default"
                            })
                        });
                        showMessage("Broker Quick Trading session started. New entries require approved KITT signals and the account-specific execution gates.");
                    } else {
                        if (!state.account?.id) throw new Error("Create a USD virtual Demo account first.");
                        await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions`, {
                            method: "POST",
                            body: JSON.stringify({ profit_target: target, execution_mode: "VIRTUAL_DEMO" })
                        });
                        showMessage("Virtual Demo Quick Trading session created.");
                    }
                    state.quickSource = source;
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    if (submit) submit.disabled = false;
                }
            });
        }

        const quickSource = $("kittQuickSource");
        if (quickSource) {
            quickSource.addEventListener("change", () => {
                state.quickSource = quickSource.value;
                renderTab();
            });
        }

        const armLiveQuick = $("kittArmLiveQuick");
        if (armLiveQuick) {
            armLiveQuick.addEventListener("click", async () => {
                const confirmed = $("kittLiveQuickConfirm")?.checked === true;
                const risk = Number($("kittLiveQuickRisk")?.value || 0.10);
                if (!confirmed) {
                    showMessage("Confirm the real-money risk acknowledgement before arming Live Quick Trading.", true);
                    return;
                }
                armLiveQuick.disabled = true;
                try {
                    await api("/live-api/profiles/default/quick-execution/permission", {
                        method: "PUT",
                        body: JSON.stringify({ confirm_live_risk: true, risk_percent: risk })
                    });
                    showMessage("Live Quick permission armed. EnableLiveOrderExecution must also be true in the MT5 EA.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    armLiveQuick.disabled = false;
                }
            });
        }

        const disarmLiveQuick = $("kittLiveQuickDisarm");
        if (disarmLiveQuick) {
            disarmLiveQuick.addEventListener("click", async () => {
                disarmLiveQuick.disabled = true;
                try {
                    await api("/live-api/profiles/default/quick-execution/permission", { method: "DELETE" });
                    showMessage("New Live entries disarmed. Existing Quick positions remain eligible for protective management.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    disarmLiveQuick.disabled = false;
                }
            });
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

        const bindLong = $("kittLongBind");
        if (bindLong) {
            bindLong.addEventListener("click", async () => {
                bindLong.disabled = true;
                try {
                    const result = await api("/live-api/profiles/default/long-execution/ownership/bind", { method: "POST" });
                    showMessage("Long ownership bound to " + result.ownership.broker + " " + result.ownership.broker_account_id + ".");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                } finally {
                    bindLong.disabled = false;
                }
            });
        }

        const longActivation = $("kittLongActivation");
        if (longActivation) {
            longActivation.addEventListener("click", async () => {
                longActivation.disabled = true;
                try {
                    const current = await api("/live-api/profiles/default/long-execution/activation", { noCache: true });
                    const enabled = current.activation?.configured_enabled === true;
                    if (!enabled) {
                        const ownership = await api("/live-api/profiles/default/long-execution/ownership", { noCache: true });
                        if (!ownership.ownership) {
                            await api("/live-api/profiles/default/long-execution/ownership/bind", { method: "POST" });
                        }
                    }
                    const result = await api("/live-api/profiles/default/long-execution/activation", {
                        method: "PUT",
                        body: JSON.stringify({ enabled: !enabled })
                    });
                    showMessage(result.activation.enabled
                        ? "Broker-connected Long Trading is active. Approved setups will be scanned automatically."
                        : "Broker-connected Long Trading is disabled. New entries are paused.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                } finally {
                    longActivation.disabled = false;
                }
            });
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
