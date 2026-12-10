
(() => {
    "use strict";

    const ROOT_ID = "kitt-trading-zone";

    const state = {
        tab: "account",
        account: null,
        metrics: null,
        control: null,
        autoBotSession: null,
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
                <button data-tab="configuration">
                    Configuration
                </button>
                <button data-tab="sizing">
                    Sizing Profile
                </button>
                <button data-tab="auto-bot">
                    Auto Bot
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
            state.autoBotSession = state.account
                ? (await api(`/auto-bot-api/accounts/${encodeURIComponent(state.account.id)}/session`)).session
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

    function autoBotView() {
        if (!state.account) {
            return "<div class=\"kitt-zone-card\"><h3>DEMO account required</h3><p>Create a virtual account before activating Auto Bot.</p></div>";
        }
        const session = state.autoBotSession;
        if (session) {
            const cfg = session.config || {};
            return `
                <div class="kitt-zone-card">
                    <h3>Auto Bot session</h3>
                    <p><strong>Status:</strong> ${escapeHTML(session.state)}</p>
                    <p><strong>Mode:</strong> ${escapeHTML(session.mode)}</p>
                    <p><strong>Instrument:</strong> ${escapeHTML(session.symbol)}</p>
                    <p><strong>Timeframe:</strong> ${escapeHTML(session.timeframe)}</p>
                    <p><strong>Session profit target:</strong> ${session.target_profit == null ? "Not configured" : escapeHTML(state.account.currency || "USD") + " " + Number(session.target_profit).toFixed(2)}</p>
                    <p><strong>New entries:</strong> ${session.can_open_new_positions ? "Allowed while all risk gates pass" : "Blocked — existing positions remain under management"}</p>
                    <p><strong>Concurrent position ceiling:</strong> ${Number(cfg.max_open_positions || 1)}</p>
                    <button id="kittStopAutoBot" type="button" ${["RUNNING","MANAGE_ONLY","STOPPING"].includes(session.state) ? "" : "disabled"}>Stop Auto Bot</button>
                    <p class="kitt-small-note">DEMO simulation only. LIVE broker execution is not enabled by this control.</p>
                </div>
            `;
        }
        const profileEnabled = Boolean(state.sizingProfile?.enabled);
        return `
            <div class="kitt-zone-card">
                <h3>Activate KITT Auto Bot</h3>
                <p>Choose the trading policy and configure the session before activation. Activation uses the selected internal DEMO account only.</p>
                <p><strong>Account:</strong> ${escapeHTML(state.account.name || state.account.id)} · ${escapeHTML(state.account.currency || "USD")}</p>
                <p><strong>Sizing profile:</strong> ${profileEnabled ? "Enabled" : "Disabled — enable it in Sizing Profile first"}</p>
                <form id="kittAutoBotForm">
                    <label>Trading style
                        <select name="mode" id="kittAutoBotMode">
                            <option value="QUICK">Quick Trading</option>
                            <option value="POSITION">Long / Position Trading</option>
                        </select>
                    </label>
                    <label>Instrument
                        <select name="symbol">
                            <option value="EURUSD">EURUSD</option>
                            <option value="XAUUSD">XAUUSD</option>
                        </select>
                    </label>
                    <label>Analysis timeframe
                        <select name="timeframe">
                            <option value="M1">M1</option>
                            <option value="M5">M5</option>
                            <option value="M15">M15</option>
                            <option value="M30">M30</option>
                            <option value="H1">H1</option>
                            <option value="H4">H4</option>
                            <option value="D1">D1</option>
                        </select>
                    </label>
                    <label>Quick Trading session profit target (${escapeHTML(state.account.currency || "USD")})
                        <input name="target_profit" type="number" min="0.01" step="0.01" placeholder="Required for Quick Trading">
                    </label>
                    <label>Maximum concurrent positions
                        <input name="max_open_positions" type="number" min="1" max="5" step="1" value="1" required>
                    </label>
                    <label>Session loss limit (${escapeHTML(state.account.currency || "USD")})
                        <input name="max_session_loss" type="number" min="0.01" step="0.01" placeholder="Optional additional stop">
                    </label>
                    <button type="submit" ${profileEnabled ? "" : "disabled"}>Activate Auto Bot</button>
                </form>
                <p class="kitt-small-note">Quick Trading locks into manage-only when its net session profit target is reached. It will not open another position until all existing positions are managed and the session completes.</p>
                <p class="kitt-small-note">LIVE remains unavailable here. Selecting or activating this DEMO bot cannot place broker orders.</p>
            </div>
        `;
    }

    function configurationView() {
        const mode = state.control?.mode || "MONITOR_ONLY";

        return `
            <div class="kitt-zone-card">
                <h3>Operating permission</h3>

                <p>
                    Monitor Only analyses and records research without
                    opening simulated positions.
                </p>

                <p>
                    Autonomous Demo permits eligible requests to pass
                    through the virtual risk gate.
                </p>

                <div class="kitt-current-mode">
                    Current mode:
                    <strong>${escapeHTML(mode)}</strong>
                </div>

                <label>
                    Select operating mode
                    <select id="kittOperatingMode">
                        <option value="MONITOR_ONLY"
                            ${mode === "MONITOR_ONLY" ? "selected" : ""}>
                            Monitor Only
                        </option>

                        <option value="AUTONOMOUS_DEMO"
                            ${mode === "AUTONOMOUS_DEMO" ? "selected" : ""}>
                            Autonomous Demo
                        </option>
                    </select>
                </label>

                <button id="kittSaveMode" type="button">
                    Save operating mode
                </button>

                <p class="kitt-small-note">
                    This switch controls virtual simulation only.
                </p>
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
                            <th>Quantity</th>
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
                                <td>${Number(position.quantity).toFixed(4)}</td>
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
                                    <td>${Number(item.quantity).toFixed(4)}</td>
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
                <p>When enabled, this account-scoped profile supplies quantity and leverage to setup dispatch and enforces per-cycle and concurrent-position ceilings. Saving it does not dispatch setups or open positions.</p>
                <form id="kittSizingProfileForm">
                    <label>Virtual quantity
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
        content.innerHTML = "<p>Loading workspace...</p>";

        try {
            let html;

            switch (state.tab) {
                case "account":
                    html = accountSetupView();
                    break;

                case "configuration":
                    html = configurationView();
                    break;

                case "sizing":
                    html = sizingProfileView();
                    break;

                case "auto-bot":
                    html = autoBotView();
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


        const autoBotForm = $("kittAutoBotForm");
        if (autoBotForm) {
            autoBotForm.addEventListener("submit", async event => {
                event.preventDefault();
                const form = new FormData(autoBotForm);
                const mode = String(form.get("mode"));
                const targetRaw = form.get("target_profit");
                const lossRaw = form.get("max_session_loss");
                const payload = {
                    account_id: state.account.id,
                    environment: "DEMO",
                    mode,
                    symbol: form.get("symbol"),
                    timeframe: form.get("timeframe"),
                    target_profit: targetRaw ? Number(targetRaw) : null,
                    max_open_positions: Number(form.get("max_open_positions")),
                    max_session_loss: lossRaw ? Number(lossRaw) : null
                };
                try {
                    await api("/auto-bot-api/activate", {
                        method: "POST",
                        body: JSON.stringify(payload)
                    });
                    state.autoBotSession = (await api(`/auto-bot-api/accounts/${encodeURIComponent(state.account.id)}/session`)).session;
                    showMessage("Auto Bot session activated in DEMO mode.");
                    renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                }
            });
        }

        const stopAutoBot = $("kittStopAutoBot");
        if (stopAutoBot) {
            stopAutoBot.addEventListener("click", async () => {
                if (!state.autoBotSession?.id) return;
                try {
                    const result = await api(`/auto-bot-api/sessions/${encodeURIComponent(state.autoBotSession.id)}/stop`, {
                        method: "POST",
                        body: JSON.stringify({reason: "USER_REQUESTED_STOP"})
                    });
                    state.autoBotSession = result.session;
                    showMessage("Auto Bot is stopping new entries and managing remaining DEMO positions.");
                    renderTab();
                } catch (error) {
                    showMessage(error.message, true);
                }
            });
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
