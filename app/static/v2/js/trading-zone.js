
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

    function brokerProfileId() {
        return "default";
    }

    function liveProfilePath(route) {
        return `/live-api/profiles/${brokerProfileId()}/${route}`;
    }

    function quickProfilePath(route) {
        return `/quick-api/profiles/${brokerProfileId()}/${route}`;
    }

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

        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        const brokerWorkspace = selectedMode === "live";
        const initialAccountMode = String(state.bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerDemo = brokerWorkspace && initialAccountMode === "DEMO";
        const realLive = brokerWorkspace && initialAccountMode === "REAL";
        root.innerHTML = `
            <header class="kitt-zone-header">
                <div>
                    <span class="kitt-zone-eyebrow">
                        TRADING CONTROL CENTRE
                    </span>
                    <h2>Trading Zone</h2>
                    <p>
                        ${brokerWorkspace ? "MT5-connected KITT Live workspace. The terminal-reported account mode (DEMO or REAL) controls broker execution permissions." : "Internal KITT Demo paper-trading workspace, isolated from broker-connected MT5 accounts."}
                    </p>
                </div>

                <span class="kitt-demo-tag">${brokerWorkspace ? "KITT LIVE · MT5 ACCOUNT" : "KITT DEMO · VIRTUAL ACCOUNT"}</span>
            </header>

            <nav class="kitt-zone-tabs">
                <button data-tab="account" class="active">Account Overview</button>
                <button data-tab="quick">Quick Trading</button>
                <button data-tab="configuration">Long Trading</button>
                ${brokerWorkspace ? "" : '<button data-tab="sizing">Sizing Profile</button>'}
                <button data-tab="positions">Open Positions</button>
                ${brokerWorkspace ? "" : '<button data-tab="queue">Pending Queue</button>'}
                <button data-tab="history">Account History</button>
                <button data-tab="risk">Risk Controls</button>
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

        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        return Boolean(
            mount &&
            (/trading zone|real live monitoring/i.test(heading?.textContent || "") || selectedMode === "live")
        );
    }

       function inject() {
        const mount = $("kitt-trading-zone-mount");

        if (!mount || !isTradingPage()) return;
        if ($(ROOT_ID)) return;
        const workspaceMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        if (state.workspaceMode !== workspaceMode) {
            state.workspaceMode = workspaceMode;
            state.tab = "account";
            state.quickSession = null;
        }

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
            const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
            const controlResult = await window.KITTApi.getControlMode({ noCache: true });
            state.control = controlResult.control || null;
            if (selectedMode === "live") {
                const bridgeResult = await api(liveProfilePath("bridge/status"), { noCache: true });
                state.bridge = bridgeResult.bridge || null;
                state.account = null;
                state.metrics = null;
                state.sizingProfile = null;
            } else {
                const accountResult = await window.KITTApi.getCurrentDemoAccount({ noCache: true });
                state.account = accountResult.account || null;
                state.metrics = accountResult.metrics || null;
                state.bridge = null;
                state.sizingProfile = state.account
                    ? (await api(`/control-api/demo-sizing-profile/${encodeURIComponent(state.account.id)}`)).profile
                    : null;
            }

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
        const [bindingResult, bridgeResult] = await Promise.allSettled([
            api(liveProfilePath("broker")),
            api(liveProfilePath("bridge/status"))
        ]);
        const binding = bindingResult.status === "fulfilled"
            ? (bindingResult.value.binding || null) : null;
        const bridge = bridgeResult.status === "fulfilled"
            ? (bridgeResult.value.bridge || null) : null;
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
                ? "The signed MT5 heartbeat matches the automatically paired broker, account, server and terminal identity. Broker orders additionally require the EA account-mode switch, strategy permission and server-side risk checks."
                : bridgeUnavailable
                    ? "The broker binding is known, but current MT5 connection health could not be checked. Treat the terminal as unavailable; new entries remain blocked until a fresh authenticated heartbeat is confirmed."
                    : escapeHTML(bridge?.blocked_reason || "The account is paired, but a fresh authenticated MT5 heartbeat is not available. New entries remain blocked; existing positions must be reconciled after reconnect.")}</p>
        ` : `
            <div class="kitt-risk-row"><span>Broker account</span><strong>Not paired</strong></div>
            <div class="kitt-risk-row"><span>Connection source</span><strong>Automatic authenticated MT5 pairing</strong></div>
            <p class="kitt-small-note">Open MT5, sign in to Headway or Exness, attach the KITT EA and allow its signed discovery request. KITT does not collect or store your broker password.</p>
        `;
        return `
            <section class="kitt-zone-card" id="kittBrokerAccountPanel">
                <h3>MT5 broker account</h3>
                <p>One automatically paired MT5 account per KITT profile. KITT reads broker identity and Demo/Real mode from signed terminal discovery; no dashboard approval or manual account entry is required.</p>
                ${accountDetails}
                ${paired && !bindingUnavailable ? `<div class="kitt-zone-actions"><button type="button" class="btn btn-secondary" data-kitt-release-account>Release this account for switching</button></div>
                    <p class="kitt-small-note">Release is permitted only after MT5 reports a fresh complete flat-position snapshot, Algo Trading is disabled and all execution commands are reconciled. A blocked release protects open positions and unresolved orders.</p>` : ""}
                <p class="kitt-small-note">Automatic pairing completes when authenticated MT5 discovery matches the selected broker account and terminal. A different account or terminal is never substituted automatically; use the guarded release process above before switching.</p>
                <p class="kitt-small-note">MT5 DEMO and REAL are account modes inside the same KITT Live workspace. REAL mode never auto-arms new entries; Quick and Long require their own explicit account-bound permissions.</p>
            </section>`;
    }

    async function accountSetupView() {
        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        const brokerWorkspace = selectedMode === "live";
        const brokerPanel = brokerWorkspace ? await brokerConnectionView() : "";
        let brokerDemo = false;
        let realLive = false;
        if (brokerWorkspace) {
            const bridgeResult = await api(liveProfilePath("bridge/status"), { noCache: true });
            const bridge = bridgeResult.bridge || {};
            state.bridge = bridge;
            brokerDemo = String(bridge.account_trade_mode || "").toUpperCase() === "DEMO";
            realLive = String(bridge.account_trade_mode || "").toUpperCase() === "REAL";
            const currency = escapeHTML(bridge.account_currency || "—");
            const positions = Array.isArray(bridge.positions) ? bridge.positions : [];
            const status = bridge.connected === true && bridge.authenticated === true ? "AUTHENTICATED" : "OFFLINE / STALE";
            let quickPermission = { armed: false }, longPermission = { armed: false };
            if (realLive) {
                try {
                    const permissions = await Promise.all([
                        api(liveProfilePath("quick-execution/permission"), { noCache: true }),
                        api(liveProfilePath("long-execution/permission"), { noCache: true })
                    ]);
                    quickPermission = permissions[0] || quickPermission;
                    longPermission = permissions[1]?.permission || longPermission;
                } catch (_) {}
            }
            return `
                ${brokerPanel}
                <div class="kitt-account-summary">
                    <div><span>Broker balance</span><strong>${currency} ${bridge.balance == null ? "—" : Number(bridge.balance).toFixed(2)}</strong></div>
                    <div><span>Equity</span><strong>${currency} ${bridge.equity == null ? "—" : Number(bridge.equity).toFixed(2)}</strong></div>
                    <div><span>Free margin</span><strong>${currency} ${bridge.free_margin == null ? "—" : Number(bridge.free_margin).toFixed(2)}</strong></div>
                    <div><span>Used margin</span><strong>${currency} ${bridge.used_margin == null ? "—" : Number(bridge.used_margin).toFixed(2)}</strong></div>
                    <div><span>Open MT5 positions</span><strong>${positions.length}</strong></div>
                    <div><span>${realLive ? "REAL Quick permission" : "EA DEMO entry gate"}</span><strong>${realLive ? (quickPermission.armed ? "ARMED" : "NOT ARMED") : bridge.demo_entry_armed === true ? "ARMED" : "DISARMED"}</strong></div>
                    ${realLive ? `<div><span>REAL Long permission</span><strong>${longPermission.armed ? "ARMED" : "NOT ARMED"}</strong></div>` : ""}
                </div>
                <div class="kitt-zone-card">
                    <h3>MT5 account state</h3>
                    <div class="kitt-risk-row"><span>Terminal status</span><strong>${status}</strong></div>
                    <div class="kitt-risk-row"><span>MT5 account mode</span><strong>${escapeHTML(bridge.account_trade_mode || "UNKNOWN")}</strong></div>
                    <div class="kitt-risk-row"><span>Heartbeat age</span><strong>${bridge.heartbeat_age_seconds == null ? "—" : Number(bridge.heartbeat_age_seconds).toFixed(1) + " s"}</strong></div>
                    <div class="kitt-risk-row"><span>Trading allowed by terminal</span><strong>${bridge.trading_allowed === true ? "YES" : "NO"}</strong></div>
                    <div class="kitt-risk-row"><span>Broker execution capability</span><strong>AVAILABLE · ACCOUNT PERMISSIONS APPLY</strong></div>
                    <p class="kitt-small-note">Figures come from the authenticated MT5 account snapshot. Missing or stale fields remain unavailable rather than being estimated.</p>
                </div>
            `;
        }
        if (!state.account) {
            return `
                <div class="kitt-zone-card">
                    <h3>Create your KITT Demo paper account</h3>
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
                                <option value="10">1:10</option>
                                <option value="20">1:20</option>
                                <option value="50">1:50</option>
                                <option value="100">1:100</option>
                                <option value="200">1:200</option>
                                <option value="500">1:500</option>
                                <option value="1000" selected>1:1000</option>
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
        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        const environment = selectedMode === "live" ? "LIVE" : "DEMO";
        let binding = null;
        let bridge = null;
        if (environment === "LIVE") {
            try {
                const [bindingResult, bridgeResult] = await Promise.all([
                    api(liveProfilePath("broker")),
                    api(liveProfilePath("bridge/status"))
                ]);
                binding = bindingResult.binding || null;
                bridge = bridgeResult.bridge || null;
            } catch (_) {
                // A missing MT5 pairing keeps KITT Live visible but blocks broker entries.
            }
        }

        const brokerIdentityVerified = Boolean(
            binding?.broker && binding?.account_id && binding?.server_name &&
            bridge?.connected === true && bridge?.authenticated === true &&
            String(bridge?.server || "").toLowerCase() === String(binding?.server_name || "").toLowerCase()
        );
        const brokerReady = brokerIdentityVerified &&
            bridge?.trading_allowed === true && bridge?.account_snapshot_usable === true &&
            String(bridge?.account_currency || "").toUpperCase() === "USD";
        const bridgeMode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerModeMatches = brokerReady &&
            environment === "LIVE" && ["DEMO", "REAL"].includes(bridgeMode);
        const brokerAvailable = brokerModeMatches;
        const virtualAvailable = environment === "DEMO" && Boolean(state.account) &&
            String(state.account.currency || "").toUpperCase() === "USD";

        if (state.quickEnvironment !== environment) {
            state.quickEnvironment = environment;
            state.quickSource = environment === "DEMO" ? "VIRTUAL_DEMO" : "BROKER_EXECUTION";
        }
        if (environment !== "DEMO") state.quickSource = "BROKER_EXECUTION";
        if (state.quickSource === "VIRTUAL_DEMO" && !virtualAvailable && brokerAvailable) {
            state.quickSource = "BROKER_EXECUTION";
        }

        let activeResult = { session: null };
        if (environment === "LIVE" && state.quickSource === "BROKER_EXECUTION" && binding?.account_id) {
            activeResult = await api(quickProfilePath("sessions/active"));
        } else if (state.quickSource === "VIRTUAL_DEMO" && state.account) {
            activeResult = await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/active`);
        }
        state.quickSession = activeResult.session || null;
        const session = state.quickSession;
        let quickRuntimeSession = null;
        let quickRuntimeLastAt = null;
        if (session && state.quickSource === "BROKER_EXECUTION") {
            try {
                const worker = await api("/scheduler-api/worker", { noCache: true });
                const results = worker.last_broker_quick_result?.results || [];
                quickRuntimeSession = results.find(item =>
                    item.session?.id === session.id || item.session_id === session.id
                ) || null;
                quickRuntimeLastAt = quickRuntimeSession ? (worker.last_broker_quick_at || null) : null;
            } catch (_) {
                // Keep the session visible if runtime diagnostics are temporarily unavailable.
            }
        }
        let displaySession = session;
        if (!displaySession && state.quickSource === "VIRTUAL_DEMO" && state.account) {
            const latest = await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions/latest`);
            displaySession = latest.session || null;
        } else if (!displaySession && environment === "LIVE" && state.quickSource === "BROKER_EXECUTION" && binding?.account_id) {
            const latest = await api(quickProfilePath("sessions/latest"));
            displaySession = latest.session || null;
        }
        const quickOpportunity = quickRuntimeSession?.quick_opportunity || null;
        const quickEntryCommands = quickRuntimeSession?.entry_commands || [];
        const quickEntryRejections = quickRuntimeSession?.entry_rejections || [];
        const positionExitManagement = quickRuntimeSession?.position_exit_management || null;
        const positionExitDecisions = positionExitManagement?.decisions || [];
        const positionExitBlockers = positionExitManagement?.blocked_positions || [];
        const positionCloseCommands = positionExitManagement?.close_commands || [];
        const quickScanSummary = quickOpportunity
            ? (quickOpportunity.status === "published"
                ? `Published ${quickOpportunity.direction || "approved"} ${quickOpportunity.symbol || "Quick"} signal`
                : quickOpportunity.reason || quickOpportunity.error || quickOpportunity.status || "No scanner detail")
            : "Waiting for first broker Quick processing cycle";
        const quickExecutionBlockers = quickRuntimeSession?.entry_gate_blockers || [];
        const quickExecutionBlocker = quickRuntimeSession?.execution_blocker ||
            (activeResult.entry_gate_ready === true ? null : "ENTRY_GATE_NOT_READY");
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
                    <div><span>Session window</span><strong>${Math.floor(Number(displaySession.session_duration_seconds || 0) / 60)}m ${Number(displaySession.session_duration_seconds || 0) % 60}s</strong></div>
                    <div><span>Deadline</span><strong>${escapeHTML(new Date(displaySession.deadline_at).toLocaleString())}</strong></div>
                    <div><span>30% peak-profit protection</span><strong>${displaySession.profit_trailing_enabled === true ? "ON — session-specific" : "OFF"}</strong></div>
                </div>
                <p class="kitt-small-note">Execution mode: ${escapeHTML(displaySession.execution_mode || "VIRTUAL_DEMO")}. Broker sessions submit approved orders and manage only positions tagged to this session's immutable MT5 identity.</p>
                ${displaySession.execution_mode === "BROKER_EXECUTION" ? `
                    <div class="kitt-quick-runtime">
                        <strong>Broker Quick execution monitor</strong>
                        <p>Entry gate: ${activeResult.entry_gate_ready === true ? "READY" : "BLOCKED"} · Position-management terminal: ${activeResult.terminal_ready === true ? "READY" : "NOT READY"}</p>
                        <p>Demo entry switch: ${quickRuntimeSession ? (quickRuntimeSession.demo_entry_armed === true ? "ARMED" : "NOT ARMED") : (activeResult.demo_entry_armed === true ? "ARMED" : "NOT REPORTED")}</p>
                        <p>Execution blocker: ${escapeHTML(quickExecutionBlocker || "None")}</p>
                        ${quickExecutionBlockers.length ? `<ul>${quickExecutionBlockers.map(item => `<li>${escapeHTML(item)}</li>`).join("")}</ul>` : ""}
                        <p>Scanner: ${escapeHTML(quickScanSummary)}</p>
                        <p>Position manager: ${escapeHTML(positionExitManagement?.status || "WAITING")} · Positions checked: ${Number(positionExitManagement?.positions_considered || 0)} · Close requests: ${positionCloseCommands.length} · DEMO accounts only · REAL management OFF</p>
                        ${positionExitDecisions.length ? `<ul>${positionExitDecisions.slice(0, 5).map(item => `<li>${escapeHTML(item.symbol || "Position")} ${escapeHTML(item.direction || "")} · ${escapeHTML(item.decision || "UNKNOWN")} ${escapeHTML(item.reason || "")} · net USD ${Number(item.net_profit || 0).toFixed(2)} · ${escapeHTML(item.execution_status || "not queued")}</li>`).join("")}</ul>` : ""}
                        ${positionExitBlockers.length ? `<ul>${positionExitBlockers.slice(0, 5).map(item => `<li>Position ${escapeHTML(item.position_identifier || "")}: ${escapeHTML(item.reason || "management blocked")}</li>`).join("")}</ul>` : ""}
                        ${positionExitManagement?.error ? `<p class="kitt-small-note">${escapeHTML(positionExitManagement.error)}</p>` : ""}
                        <p>Signals queued: ${quickEntryCommands.length} · Entry rejections: ${quickEntryRejections.length} · Acknowledged signals: ${Number(quickRuntimeSession?.entry_candidates_seen || 0)}</p>
                        ${quickEntryRejections.length ? `<ul>${quickEntryRejections.slice(0, 3).map(item => `<li>${escapeHTML(item.reason || "Entry rejected")}</li>`).join("")}</ul>` : ""}
                        <p class="kitt-small-note">Last processing cycle: ${escapeHTML(quickRuntimeLastAt || "not yet reported")}. A valid setup is not forced; no order is sent unless every broker and risk gate passes.</p>
                    </div>
                ` : ""}
            </div>
        ` : `<div class="kitt-quick-session-empty">No active Quick Trading session for this account.</div>`;

        let sourceOptions = "";
        if (environment === "LIVE") {
            sourceOptions = brokerAvailable
                ? `<option value="BROKER_EXECUTION" selected>MT5 ${bridgeMode} · ${escapeHTML(binding.broker)} ${escapeHTML(binding.account_id)}</option>`
                : `<option value="BROKER_EXECUTION" selected disabled>MT5 account · waiting for authenticated terminal</option>`;
        } else {
            sourceOptions = virtualAvailable
                ? `<option value="VIRTUAL_DEMO" selected>Internal KITT paper account</option>`
                : `<option value="" disabled selected>Create an internal Demo account first</option>`;
        }
        const realAccountReady = brokerReady && bridgeMode === "REAL";
        let livePermission = { armed: false, configured_armed: false };
        if (realAccountReady) {
            try {
                livePermission = await api(liveProfilePath("quick-execution/permission"), { noCache: true });
            } catch (_) {}
        }
        const liveArmPanel = realAccountReady && !livePermission.configured_armed ? `
            <div class="kitt-zone-card">
                <h3>REAL account — Quick entry permission</h3>
                <p>REAL mode is supported in this KITT Live workspace. New Quick entries require the EA REAL Quick switch and explicit account-bound permission.</p>
                <p class="kitt-small-note">EA REAL Quick switch: ${bridge?.live_entry_capable === true ? "CAPABLE" : "OFF — enable EnableLiveOrderExecution in the EA"}.</p>
                <label>Risk per position (%) <input id="kittLiveQuickRisk" type="number" min="0.01" max="0.25" step="0.01" value="0.25"></label>
                <label><input id="kittLiveQuickConfirm" type="checkbox"> I explicitly authorize Quick entries on this verified REAL account.</label>
                <button id="kittArmLiveQuick" type="button" ${bridge?.live_entry_capable === true ? "" : "disabled"}>Arm REAL Quick entries</button>
            </div>` : "";
        const liveDisarmPanel = realAccountReady && livePermission.configured_armed ? `
            <div class="kitt-zone-card">
                <h3>REAL account — Quick entry permission</h3>
                <p>Quick permission is configured for this exact broker account. Effective entry readiness also requires the EA REAL Quick switch.</p>
                <button id="kittLiveQuickDisarm" type="button">Disarm new REAL Quick entries</button>
            </div>` : "";
        const accountVisible = environment === "LIVE" ? brokerIdentityVerified : virtualAvailable;
        const brokerUnavailable = environment === "LIVE" && !brokerAvailable ? `
            <div class="kitt-zone-card">
                <h3>Authenticated MT5 terminal required</h3>
                <p>Connect the matching MT5 terminal. KITT discovers DEMO or REAL mode from signed telemetry. Execution becomes available when account identity, EA switch, strategy permission and risk checks are satisfied.</p>
            </div>
        ` : "";
        const sourceSelect = environment === "DEMO" ? `
            <label>Quick Trading account
                <select name="quick_source" id="kittQuickSource">${sourceOptions}</select>
            </label>
        ` : `<input type="hidden" name="quick_source" value="BROKER_EXECUTION">`;
        const canStart = state.quickSource === "VIRTUAL_DEMO"
            ? virtualAvailable
            : environment === "LIVE" && brokerAvailable;
        const createLabel = state.quickSource === "VIRTUAL_DEMO"
            ? "Create KITT Demo session" : "Start KITT Live Quick session";

        return `
            <div class="kitt-zone-card">
                <h3>Quick Trading</h3>
                <p>Set a net-profit target from USD 10 to USD 500,000. The maximum session window scales with the target: USD 1,000 = 5 minutes, USD 10,000 = 15 minutes, and USD 50,000 or more = 60 minutes. KITT stops new entries at the target or deadline, then manages only positions owned by this Quick session. KITT Demo uses its internal virtual ledger; KITT Live uses the verified MT5 DEMO or REAL account and its matching permissions.</p>
                <div class="kitt-quick-account-state">
                    <strong>${environment === "LIVE" ? `KITT LIVE · MT5 ${bridgeMode}` : "KITT DEMO · VIRTUAL ACCOUNT"}</strong>
                    <span>${accountVisible ? `${escapeHTML(binding.broker)} · ${escapeHTML(binding.account_id)} · ${escapeHTML(bridge.server)}` : environment === "LIVE" ? "No verified MT5 account" : virtualAvailable ? "Internal paper account available" : "Create an internal Demo account or pair an MT5 Demo account."}</span>
                    ${environment === "LIVE" ? (bridgeMode === "DEMO" ? `<span>EA DEMO entry switch: ${bridge?.demo_entry_armed === true ? "ARMED" : "DISARMED — new entries blocked"}</span>` : `<span>EA REAL Quick switch: ${bridge?.live_entry_capable === true ? "ON" : "OFF"}</span><span>REAL Quick permission: ${livePermission.armed ? "ARMED" : "NOT ARMED — new entries blocked"}</span>`) : ""}
                </div>
                ${sourceSelect}
                <form id="kittQuickSessionForm">
                    <label>Net profit target (USD)
                        <input name="profit_target" type="number" min="10" max="500000" step="0.01" value="10" required ${session ? "disabled" : ""}>
                    </label>
                    <div class="kitt-quick-target-note">Allowed target: USD 10 to USD 500,000. Targets are not guaranteed returns. Session duration is calculated separately for each session from its target.</div>
                    <label class="kitt-quick-trailing-option">
                        <input name="profit_trailing_enabled" type="checkbox" value="true" ${session ? "disabled" : ""}>
                        Enable 30% per-position peak-profit protection
                    </label>
                    <div class="kitt-quick-target-note">Optional and OFF by default. The setting is captured when this session starts. When enabled, KITT evaluates each position net-profit peak only with a fresh authenticated DEMO snapshot, complete deal history and verified remaining exit-cost estimate.</div>
                    <button type="submit" ${session || !canStart ? "disabled" : ""}>${createLabel}</button>
                    <button type="button" id="kittQuickRefresh">Refresh session</button>
                </form>
            </div>
            ${brokerUnavailable}
            ${liveArmPanel}
            ${liveDisarmPanel}
            ${sessionPanel}
            <div class="kitt-quick-safety-note"><strong>${environment === "LIVE" ? `KITT LIVE · MT5 ${bridgeMode} EXECUTION` : "KITT DEMO · VIRTUAL EXECUTION"}</strong> KITT Live entries require a fresh authenticated MT5 heartbeat, the matching EA account-mode switch, approved KITT signals, broker-calculated volume, session ownership and account-wide risk checks. REAL Quick entries additionally require explicit account-bound permission. KITT Demo never submits MT5 orders.</div>
        `;
    }

    async function configurationView() {
        const mode = state.control?.mode || "MONITOR_ONLY";
        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        let brokerDemo = false;
        let realLive = false;
        const brokerWorkspace = selectedMode === "live";
        let activeSession = null;
        try {
            const active = brokerWorkspace
                ? await api(quickProfilePath("sessions/active"), { noCache: true })
                : state.account
                    ? await api("/quick-api/accounts/" + encodeURIComponent(state.account.id) + "/sessions/active")
                    : { session: null };
            activeSession = active.session || null;
            state.quickSession = activeSession;
        } catch (error) {
            activeSession = { status: "UNKNOWN", error: error.message };
        }
        const sessionActive = Boolean(activeSession && ["RUNNING", "CLOSING"].includes(activeSession.status));
        const quickActive = Boolean(sessionActive && activeSession.execution_mode === "VIRTUAL_DEMO");
        const brokerExecutionActive = Boolean(sessionActive && activeSession.execution_mode === "BROKER_EXECUTION");
        const profileEnabled = Boolean(state.sizingProfile?.enabled);
        const longActive = brokerWorkspace ? false : mode === "AUTONOMOUS_DEMO" && profileEnabled && !sessionActive;
        let status = quickActive ? "INTERNAL QUICK SESSION ACTIVE"
            : brokerExecutionActive ? "KITT LIVE QUICK SESSION ACTIVE"
            : activeSession?.status === "UNKNOWN" ? "SESSION STATUS UNKNOWN"
             : brokerWorkspace ? "KITT LIVE LONG TRADING"
            : longActive ? "VIRTUAL LONG TRADING ACTIVE"
            : mode !== "AUTONOMOUS_DEMO" ? "MONITOR ONLY"
            : !profileEnabled ? "SIZING PROFILE REQUIRED" : "VIRTUAL LONG TRADING READY";
        const sessionNotice = quickActive
            ? '<p class="kitt-small-note">Quick Trading session ' + escapeHTML(activeSession.status) + ' is active. Virtual Long Trading waits until the Quick session ends.</p>'
            : brokerExecutionActive
                ? '<p class="kitt-small-note">A broker-bound Quick session is active. Its MT5 entries and protective closures remain isolated from Long Trading.</p>'
                : activeSession?.status === "UNKNOWN"
                    ? '<p class="kitt-small-note">Active session status could not be verified. New virtual entries remain subject to the server-side session guard.</p>'
                    : "";

        let binding = null, bridge = null, ownership = null;
        let activation = { enabled: false, reason: "Long Trading has not been activated." };
        if (brokerWorkspace) {
            try {
                const results = await Promise.all([
                    api(liveProfilePath("broker"), { noCache: true }),
                    api(liveProfilePath("bridge/status"), { noCache: true }),
                    api(liveProfilePath("long-execution/ownership"), { noCache: true }),
                    api(liveProfilePath("long-execution/activation"), { noCache: true })
                ]);
                binding = results[0].binding || null;
                bridge = results[1].bridge || null;
                brokerDemo = String(bridge?.account_trade_mode || "").toUpperCase() === "DEMO";
                realLive = String(bridge?.account_trade_mode || "").toUpperCase() === "REAL";
                ownership = results[2].ownership || null;
                activation = results[3].activation || activation;
                status = quickActive ? "BROKER QUICK SESSION ACTIVE"
                    : activeSession?.status === "UNKNOWN" ? "SESSION STATUS UNKNOWN"
                     : brokerWorkspace ? "KITT LIVE LONG TRADING"
                    : "MT5 ACCOUNT MODE UNAVAILABLE";
            } catch (error) {
                activation = { ...activation, reason: error.message || "Broker status is unavailable." };
            }
        }
        const brokerReady = Boolean(binding?.broker && binding?.account_id && binding?.server_name &&
            bridge?.connected === true && bridge?.authenticated === true &&
            bridge?.trading_allowed === true && bridge?.account_snapshot_usable === true &&
            String(bridge?.server || "").toLowerCase() === String(binding?.server_name || "").toLowerCase());
        const accountMode = String(bridge?.account_trade_mode || "UNKNOWN").toUpperCase();
        const brokerEntryReady = brokerReady && (
            (accountMode === "DEMO" && bridge?.demo_entry_armed === true) ||
            (accountMode === "REAL" && bridge?.live_long_entry_capable === true)
        );
        const brokerLabel = binding
            ? escapeHTML(binding.broker) + " · " + escapeHTML(binding.account_id) + " · " + escapeHTML(binding.server_name)
            : "No broker account paired";
        const runtimeLabel = activation.enabled ? "ACTIVE — " + escapeHTML(accountMode)
            : activation.configured_enabled ? "PAUSED — account or permission check failed" : "OFF";
        const runtimeConfigured = activation.configured_enabled === true;
        const canToggleLong = runtimeConfigured || brokerEntryReady;
        const runtimeAction = runtimeConfigured ? "Disable broker Long Trading" : "Enable broker Long Trading";
        const ownershipLabel = ownership
            ? "Bound · Magic " + escapeHTML(ownership.magic_number) + " · " + escapeHTML(ownership.comment_tag)
            : "Not yet bound to this MT5 account";
        let liveLongPermission = { armed: false, configured_armed: false };
        if (realLive && brokerReady) {
            try {
                const permissionResult = await api(liveProfilePath("long-execution/permission"), { noCache: true });
                liveLongPermission = permissionResult.permission || liveLongPermission;
            } catch (_) {}
        }
        let riskLimits = { risk_percent: 0.25, max_positions: 3, max_total_risk_percent: 1.0 };
        if (ownership) {
            try {
                const riskResult = await api(liveProfilePath("long-execution/risk-limits"), { noCache: true });
                riskLimits = riskResult.risk_limits || riskLimits;
            } catch (_) {}
        }
        if (brokerDemo || realLive) {
            return `
                <div class="kitt-zone-card">
                    <h3>KITT Live Long Trading</h3>
                    <p>Independent MT5 Long engine. It scans approved setups and manages only positions tagged to its immutable account ownership. Quick and Long retain separate ownership and risk limits; REAL entries require their own account-bound permission.</p>
                    <div class="kitt-current-mode">Broker account: <strong>${brokerLabel}</strong></div>
                    <div class="kitt-risk-row"><span>Terminal identity</span><strong>${brokerReady ? "Authenticated and matched" : "Not ready"}</strong></div>
                    <div class="kitt-risk-row"><span>MT5 account mode</span><strong>${escapeHTML(accountMode)}</strong></div>
                    <div class="kitt-risk-row"><span>EA account-mode entry switch</span><strong>${accountMode === "DEMO" ? (bridge?.demo_entry_armed === true ? "DEMO ARMED" : "DEMO DISARMED") : (bridge?.live_long_entry_capable === true ? "REAL LONG SWITCH ON" : "REAL LONG SWITCH OFF")}</strong></div>
                    ${realLive ? `<div class="kitt-risk-row"><span>REAL Long permission</span><strong>${liveLongPermission.armed ? "ARMED" : "NOT ARMED"}</strong></div>` : ""}
                    <div class="kitt-risk-row"><span>Long ownership</span><strong>${ownershipLabel}</strong></div>
                    <div class="kitt-risk-row"><span>Runtime</span><strong>${runtimeLabel}</strong></div>
                    <p class="kitt-small-note">${escapeHTML(activation.reason || "New entries require a fresh authenticated MT5 heartbeat, the matching EA switch and all server-side risk gates.")}</p>
                    <div class="kitt-zone-actions">
                        <button id="kittLongBind" type="button" ${brokerReady ? "" : "disabled"}>${ownership ? "Refresh Long ownership" : "Bind Long ownership"}</button>
                        <button id="kittLongActivation" type="button" ${canToggleLong ? "" : "disabled"}>${runtimeAction}</button>
                    </div>
                    ${realLive ? (liveLongPermission.configured_armed ? `
                        <div class="kitt-zone-actions"><button id="kittLongLiveDisarm" type="button">Disarm REAL Long entries</button></div>
                    ` : `
                        <div class="kitt-zone-card">
                            <h3>REAL Long entry permission</h3>
                            <label>Risk per position (%) <input id="kittLongLiveRisk" type="number" min="0.01" max="0.25" step="0.01" value="0.25"></label>
                            <label><input id="kittLongLiveConfirm" type="checkbox"> I explicitly authorize Long entries on this verified REAL account.</label>
                            <button id="kittLongLiveArm" type="button" ${bridge?.live_long_entry_capable === true ? "" : "disabled"}>Arm REAL Long entries</button>
                            <p class="kitt-small-note">${bridge?.live_long_entry_capable === true ? "EA REAL Long switch is available." : "Enable EnableLiveLongExecution in the MT5 EA before arming this permission."}</p>
                        </div>
                    `) : ""}
                </div>
                <div class="kitt-zone-card">
                    <h3>Long-specific risk limits</h3>
                    <p>These limits are account-bound and independent of Quick Trading. Per-position risk remains capped at 0.25% across DEMO and REAL account modes.</p>
                    <form id="kittLongRiskForm">
                        <label>Risk per position (%)<input id="kittLongRiskPercent" type="number" min="0.01" max="0.25" step="0.01" value="${Number(riskLimits.risk_percent || 0.25)}" required></label>
                        <label>Maximum concurrent Long positions<input id="kittLongMaxPositions" type="number" min="1" max="10" step="1" value="${Number(riskLimits.max_positions || 3)}" required></label>
                        <label>Maximum aggregate Long risk (%)<input id="kittLongMaxTotalRisk" type="number" min="${Number(riskLimits.risk_percent || 0.25)}" max="1" step="0.01" value="${Number(riskLimits.max_total_risk_percent || 1)}" required></label>
                        <button type="submit" ${ownership ? "" : "disabled"}>Save Long risk limits</button>
                    </form>
                    <p class="kitt-small-note">Risk limits are separate from execution permission. REAL Long entries require the explicit permission above; DEMO entries require the EA DEMO switch. Per-position risk remains capped at 0.25%.</p>
                </div>
            `;
        }
        return '<div class="kitt-zone-card">' +
            '<h3>Long Trading — unattended setup mode</h3>' +
            '<p>Virtual Long Trading monitors eligible buy and sell research setups for EURUSD and XAUUSD in the internal Demo ledger. MT5-connected Long ownership and controls are available in KITT Live; MT5 account mode and account-bound permissions govern execution.</p>' +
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
            '</div>';
    }
    
async function positionsView() {
    const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
    const brokerWorkspace = selectedMode === "live";
    if (brokerWorkspace) {
        const result = await api(liveProfilePath("bridge/status"), { noCache: true });
        const bridge = result.bridge || {};
        const positions = Array.isArray(bridge.positions) ? bridge.positions : [];
        const currency = escapeHTML(bridge.account_currency || "—");
        return `
            <div class="kitt-zone-card">
                <h3>Authenticated MT5 open positions</h3>
                <p>${positions.length} broker position(s) in the latest terminal snapshot.</p>
                ${positions.length ? `<div class="kitt-table-wrap"><table class="kitt-zone-table"><thead><tr><th>Ticket</th><th>Symbol</th><th>Side</th><th>Volume</th><th>Entry</th><th>Current</th><th>Stop</th><th>Target</th><th>Floating P/L</th></tr></thead><tbody>${positions.map(p => `<tr><td>${escapeHTML(p.ticket)}</td><td>${escapeHTML(p.symbol)}</td><td>${escapeHTML(p.direction)}</td><td>${Number(p.volume).toFixed(2)}</td><td>${Number(p.price_open).toFixed(5)}</td><td>${Number(p.price_current).toFixed(5)}</td><td>${p.stop_loss == null ? "—" : Number(p.stop_loss).toFixed(5)}</td><td>${p.take_profit == null ? "—" : Number(p.take_profit).toFixed(5)}</td><td>${currency} ${Number(p.profit || 0).toFixed(2)}</td></tr>`).join("")}</tbody></table></div>` : "<p>No open MT5 positions reported.</p>"}
                <p class="kitt-small-note">Position data is read-only here. Do not infer a flat account from a stale or incomplete snapshot.</p>
            </div>`;
    }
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
    const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
    const brokerWorkspace = selectedMode === "live";
    if (brokerWorkspace) {
        const result = await api(liveProfilePath("bridge/deals?limit=200"), { noCache: true });
        const history = result.history?.deals || result.history?.items || [];
        return `
            <div class="kitt-zone-card">
                <h3>MT5 broker deal history</h3>
                <p>${history.length} broker deal record(s) returned by the authenticated terminal audit.</p>
                ${history.length ? `<div class="kitt-table-wrap"><table class="kitt-zone-table"><thead><tr><th>Ticket</th><th>Position</th><th>Symbol</th><th>Entry</th><th>Side</th><th>Volume</th><th>Price</th><th>Net result</th><th>Time</th></tr></thead><tbody>${history.map(d => `<tr><td>${escapeHTML(d.ticket)}</td><td>${escapeHTML(d.position_id)}</td><td>${escapeHTML(d.symbol)}</td><td>${escapeHTML(d.entry)}</td><td>${escapeHTML(d.direction)}</td><td>${Number(d.volume).toFixed(2)}</td><td>${Number(d.price).toFixed(5)}</td><td>${Number(d.profit || 0) + Number(d.commission || 0) + Number(d.swap || 0) + Number(d.fee || 0)}</td><td>${d.time_msc ? new Date(d.time_msc).toLocaleString() : "—"}</td></tr>`).join("")}</tbody></table></div>` : "<p>No broker deal records were returned.</p>"}
                <p class="kitt-small-note">The display reflects available audited MT5 deal records; completeness and reconciliation status are determined by the backend.</p>
            </div>`;
    }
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
        const leverageCeiling = Math.min(1000, Number(state.account.leverage_ceiling || 1));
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
                            ${[1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].filter(value => value <= leverageCeiling).map(value => `<option value="${value}" ${Number(profile.leverage || 1) === value ? "selected" : ""}>1:${value}</option>`).join("")}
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

    async function riskView() {
        const selectedMode = document.querySelector(".mode-button.selected")?.dataset.mode || "demo";
        if (selectedMode === "live") {
            const result = await api(liveProfilePath("bridge/status"), { noCache: true });
            const bridge = result.bridge || {};
            const currency = escapeHTML(bridge.account_currency || "—");
            const realLive = selectedMode === "live" && String(bridge?.account_trade_mode || "").toUpperCase() === "REAL";
            const positions = Array.isArray(bridge.positions) ? bridge.positions : [];
            let quickPermission = { armed: false }, longPermission = { armed: false };
            if (realLive) {
                try {
                    const permissions = await Promise.all([
                        api(liveProfilePath("quick-execution/permission"), { noCache: true }),
                        api(liveProfilePath("long-execution/permission"), { noCache: true })
                    ]);
                    quickPermission = permissions[0] || quickPermission;
                    longPermission = permissions[1]?.permission || longPermission;
                } catch (_) {}
            }
            return `
                <div class="kitt-zone-card">
                    <h3>MT5 account exposure monitor</h3>
                    <div class="kitt-risk-row"><span>Account mode</span><strong>${escapeHTML(bridge.account_trade_mode || "UNKNOWN")}</strong></div>
                    <div class="kitt-risk-row"><span>Balance</span><strong>${bridge.balance == null ? "—" : currency + " " + Number(bridge.balance).toFixed(2)}</strong></div>
                    <div class="kitt-risk-row"><span>Equity</span><strong>${bridge.equity == null ? "—" : currency + " " + Number(bridge.equity).toFixed(2)}</strong></div>
                    <div class="kitt-risk-row"><span>Free margin</span><strong>${bridge.free_margin == null ? "—" : currency + " " + Number(bridge.free_margin).toFixed(2)}</strong></div>
                    <div class="kitt-risk-row"><span>Used margin</span><strong>${bridge.used_margin == null ? "—" : currency + " " + Number(bridge.used_margin).toFixed(2)}</strong></div>
                    <div class="kitt-risk-row"><span>Open positions</span><strong>${positions.length}</strong></div>
                    <div class="kitt-risk-row"><span>MT5 heartbeat</span><strong>${bridge.heartbeat_age_seconds == null ? "Unavailable" : Number(bridge.heartbeat_age_seconds).toFixed(1) + " s"}</strong></div>
                    ${realLive ? `
                        <div class="kitt-risk-row"><span>Quick new-entry permission</span><strong>${quickPermission.armed ? "ARMED" : "NOT ARMED"}</strong></div>
                        <div class="kitt-risk-row"><span>Long new-entry permission</span><strong>${longPermission.armed ? "ARMED" : "NOT ARMED"}</strong></div>
                    ` : `<div class="kitt-risk-row"><span>New order permission</span><strong>${bridge.demo_entry_armed === true ? "EA SWITCH ARMED · SERVER GATES APPLY" : "BLOCKED · EA SWITCH DISARMED"}</strong></div>`}
                    <p class="kitt-small-note">Exposure is displayed from the authenticated MT5 snapshot. If the terminal is stale, disconnected or incomplete, values must not be used to authorize new entries.</p>
                </div>
            `;
        }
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
                    html = await riskView();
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

        const releaseAccount = document.querySelector("[data-kitt-release-account]");
        if (releaseAccount) {
            releaseAccount.addEventListener("click", async () => {
                if (!window.confirm("Release this MT5 account binding? KITT will block the switch unless the terminal is freshly reconciled, flat, Algo Trading is disabled and no execution commands remain unresolved.")) return;
                releaseAccount.disabled = true;
                try {
                    await api(liveProfilePath("broker"), { method: "DELETE" });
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
                    const profitTrailingEnabled = form.get("profit_trailing_enabled") === "true";
                    const source = String(form.get("quick_source") || state.quickSource || "VIRTUAL_DEMO");
                    if (source === "BROKER_EXECUTION") {
                        const bindingResult = await api(liveProfilePath("broker"));
                        const accountId = bindingResult.binding?.account_id;
                        if (!accountId) throw new Error("No broker account is bound to this profile.");
                        await api(`/quick-api/accounts/${encodeURIComponent(accountId)}/sessions`, {
                            method: "POST",
                            body: JSON.stringify({
                                profit_target: target,
                                profit_trailing_enabled: profitTrailingEnabled,
                                execution_mode: "BROKER_EXECUTION",
                                profile_id: brokerProfileId()
                            })
                        });
                        showMessage("KITT Live Quick execution session started. Approved signals are queued for the authenticated MT5 terminal and remain subject to account-specific execution gates.");
                    } else {
                        if (!state.account?.id) throw new Error("Create a USD virtual Demo account first.");
                        await api(`/quick-api/accounts/${encodeURIComponent(state.account.id)}/sessions`, {
                            method: "POST",
                            body: JSON.stringify({
                                profit_target: target,
                                profit_trailing_enabled: profitTrailingEnabled,
                                execution_mode: "VIRTUAL_DEMO"
                            })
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
                    await api(liveProfilePath("quick-execution/permission"), {
                        method: "PUT",
                        body: JSON.stringify({ confirm_live_risk: true, risk_percent: risk })
                    });
                    showMessage("REAL Quick permission armed for this exact MT5 account. The EA REAL Quick switch must remain enabled.");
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
                    await api(liveProfilePath("quick-execution/permission"), { method: "DELETE" });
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

        const longRiskForm = $("kittLongRiskForm");
        if (longRiskForm) {
            longRiskForm.addEventListener("submit", async event => {
                event.preventDefault();
                const payload = {
                    risk_percent: Number($("kittLongRiskPercent")?.value),
                    max_positions: Number($("kittLongMaxPositions")?.value),
                    max_total_risk_percent: Number($("kittLongMaxTotalRisk")?.value)
                };
                try {
                    await api(liveProfilePath("long-execution/risk-limits"), {
                        method: "PUT",
                        body: JSON.stringify(payload)
                    });
                    showMessage("Long-specific risk limits saved. The Long engine remains separately permissioned.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                }
            });
        }

        const bindLong = $("kittLongBind");
        if (bindLong) {
            bindLong.addEventListener("click", async () => {
                bindLong.disabled = true;
                try {
                    const result = await api(liveProfilePath("long-execution/ownership/bind"), { method: "POST" });
                    showMessage("Long ownership bound to " + result.ownership.broker + " " + result.ownership.broker_account_id + ".");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                } finally {
                    bindLong.disabled = false;
                }
            });
        }

        const longLiveArm = $("kittLongLiveArm");
        if (longLiveArm) {
            longLiveArm.addEventListener("click", async () => {
                const confirmed = $("kittLongLiveConfirm")?.checked === true;
                const risk = Number($("kittLongLiveRisk")?.value || 0.25);
                if (!confirmed) {
                    showMessage("Confirm the REAL Long risk acknowledgement before arming.", true);
                    return;
                }
                longLiveArm.disabled = true;
                try {
                    await api(liveProfilePath("long-execution/permission"), {
                        method: "POST",
                        body: JSON.stringify({ confirm_live_risk: true, risk_percent: risk })
                    });
                    showMessage("REAL Long permission armed for this exact MT5 account.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    longLiveArm.disabled = false;
                }
            });
        }
        const longLiveDisarm = $("kittLongLiveDisarm");
        if (longLiveDisarm) {
            longLiveDisarm.addEventListener("click", async () => {
                longLiveDisarm.disabled = true;
                try {
                    await api(liveProfilePath("long-execution/permission"), { method: "DELETE" });
                    showMessage("New REAL Long entries disarmed; protective management remains available.");
                    await renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                    longLiveDisarm.disabled = false;
                }
            });
        }

        const longActivation = $("kittLongActivation");
        if (longActivation) {
            longActivation.addEventListener("click", async () => {
                longActivation.disabled = true;
                try {
                    const current = await api(liveProfilePath("long-execution/activation"), { noCache: true });
                    const enabled = current.activation?.configured_enabled === true;
                    if (!enabled) {
                        const ownership = await api(liveProfilePath("long-execution/ownership"), { noCache: true });
                        if (!ownership.ownership) {
                            await api(liveProfilePath("long-execution/ownership/bind"), { method: "POST" });
                        }
                    }
                    const result = await api(liveProfilePath("long-execution/activation"), {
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
