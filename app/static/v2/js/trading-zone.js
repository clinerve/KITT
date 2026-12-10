
(() => {
    "use strict";

    const ROOT_ID = "kitt-trading-zone";

    const state = {
        tab: "account",
        account: null,
        metrics: null,
        control: null,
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
        const response = await fetch(url, {
            headers: {
                "Accept": "application/json",
                "Content-Type": "application/json"
            },
            ...options
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.detail || "KITT request failed."
            );
        }

        return data;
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
                <button data-tab="auto-bot">
                    Auto Bot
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
        const page = $("pageContent");

        return Boolean(
            page &&
            /trading zone/i.test(page.innerText || "")
        );
    }

    function inject() {
        const page = $("pageContent");

        if (!page || !isTradingPage()) return;

        if ($ (ROOT_ID)) return;

        page.appendChild(createWorkspace());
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
        try {
            const result = await api(
                "/demo-api/accounts/current"
            );

            if (result.account) {
                state.account = result.account;
                state.metrics = result.metrics;
            } else {
                state.account = null;
                state.metrics = null;
            }

            const control = await api("/control-api/mode");
            state.control = control.control;

            renderTab();

        } catch (error) {
            showMessage(error.message, true);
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
                    <span>Free margin</span>
                    <strong>${currency} ${Number(metrics.free_margin || 0).toFixed(2)}</strong>
                </div>

                <div>
                    <span>Unrealised P&L</span>
                    <strong>${currency} ${Number(metrics.unrealised_pnl || 0).toFixed(2)}</strong>
                </div>
            </div>

            <div class="kitt-zone-card">
                <h3>${escapeHTML(state.account.name)}</h3>
                <p>
                    Account ID:
                    <code>${escapeHTML(state.account.id)}</code>
                </p>

                <p>
                    Currency: ${currency}
                    · Simulated leverage ceiling:
                    1:${Number(state.account.leverage_ceiling)}
                </p>

                <p>
                    This account is isolated from external broker accounts.
                </p>

                <button id="kittReloadAccount" type="button">
                    Refresh account
                </button>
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

        const result = await api(
            `/demo-api/accounts/${encodeURIComponent(state.account.id)}/positions`
        );

        const positions = result.positions || [];

        if (!positions.length) {
            return `
                <div class="kitt-zone-card">
                    <h3>No open virtual positions</h3>
                    <p>
                        Positions will appear here when a valid
                        demo simulation request is accepted.
                    </p>
                </div>
            `;
        }

        return `
            <div class="kitt-zone-card">
                <h3>Open virtual positions</h3>

                <div class="kitt-table-wrap">
                    <table class="kitt-zone-table">
                        <thead>
                            <tr>
                                <th>Symbol</th>
                                <th>Direction</th>
                                <th>Entry</th>
                                <th>Current</th>
                                <th>Virtual P&L</th>
                                <th>Leverage</th>
                            </tr>
                        </thead>

                        <tbody>
                            ${positions.map(position => `
                                <tr>
                                    <td>${escapeHTML(position.symbol)}</td>
                                    <td>${escapeHTML(position.direction)}</td>
                                    <td>${Number(position.entry_price).toFixed(5)}</td>
                                    <td>${Number(position.current_price).toFixed(5)}</td>
                                    <td>${Number(position.unrealised_pnl).toFixed(2)}</td>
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

        const result = await api(
            `/control-api/demo-queue?account_id=${encodeURIComponent(state.account.id)}`
        );

        const queue = result.queue || [];

        return `
            <div class="kitt-zone-card">
                <h3>Demo request queue</h3>

                ${queue.length ? `
                    <div class="kitt-table-wrap">
                        <table class="kitt-zone-table">
                            <thead>
                                <tr>
                                    <th>Instrument</th>
                                    <th>Direction</th>
                                    <th>Status</th>
                                    <th>Created</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${queue.map(item => `
                                    <tr>
                                        <td>${escapeHTML(item.symbol)}</td>
                                        <td>${escapeHTML(item.direction)}</td>
                                        <td>${escapeHTML(item.status)}</td>
                                        <td>${escapeHTML(item.created_at)}</td>
                                    </tr>
                                `).join("")}
                            </tbody>
                        </table>
                    </div>
                ` : "<p>No requests in the queue.</p>"}
            </div>
        `;
    }

    async function historyView() {
        if (!state.account) {
            return "<p>Create a virtual demo account first.</p>";
        }

        const result = await api(
            `/demo-api/accounts/${encodeURIComponent(state.account.id)}/history`
        );

        const history = result.history || [];

        return `
            <div class="kitt-zone-card">
                <h3>Account ledger</h3>

                ${history.length ? `
                    <div class="kitt-table-wrap">
                        <table class="kitt-zone-table">
                            <thead>
                                <tr>
                                    <th>Event</th>
                                    <th>Amount</th>
                                    <th>Balance after</th>
                                    <th>Time</th>
                                </tr>
                            </thead>

                            <tbody>
                                ${history.map(item => `
                                    <tr>
                                        <td>${escapeHTML(item.event_type)}</td>
                                        <td>${Number(item.amount).toFixed(2)}</td>
                                        <td>${Number(item.balance_after).toFixed(2)}</td>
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

    async function autoBotView() {
        const result = await api("/auto-bot-api/status");
        const config = result.config || {};
        const session = result.active_session;
        const cycles = result.recent_cycles || [];
        const selectedSection = config.section || "QUICK_TRADING";
        const cycleRows = cycles.length ? cycles.map(cycle =>
            '<div class="kitt-risk-row"><span>' + escapeHTML(cycle.section) + ' · ' + escapeHTML(cycle.status) + '</span><strong>' + escapeHTML(cycle.completed_at || cycle.started_at) + '</strong></div>'
        ).join("") : "<p>No monitoring cycles recorded yet.</p>";
        return `
            <div class="kitt-zone-card">
                <h3>Auto Bot control centre</h3>
                <p>One monitoring worker with three operating sections. This release evaluates stored market research only; it does not open or close simulated positions automatically.</p>
                <div class="kitt-risk-row"><span>Worker configuration</span><strong>${config.enabled ? "Enabled" : "Disabled"}</strong></div>
                <div class="kitt-risk-row"><span>Operating mode</span><strong>MONITOR ONLY</strong></div>
                <div class="kitt-risk-row"><span>Active session</span><strong>${session ? escapeHTML(session.section) : "None"}</strong></div>
                <label>Operating section<select id="kittAutoSection">
                    <option value="QUICK_TRADING" ${selectedSection === "QUICK_TRADING" ? "selected" : ""}>Quick Trading</option>
                    <option value="POSITION_TRADING" ${selectedSection === "POSITION_TRADING" ? "selected" : ""}>Position Trading</option>
                    <option value="PORTFOLIO" ${selectedSection === "PORTFOLIO" ? "selected" : ""}>Portfolio Management</option>
                </select></label>
                <div class="kitt-zone-actions"><button type="button" id="kittAutoStart">Start monitoring session</button><button type="button" id="kittAutoStop">Stop monitoring</button><button type="button" id="kittAutoRunCycle">Run one research cycle</button></div>
                <p class="kitt-small-note">Starting a session enables the background research worker. The worker fetches fresh candles from the configured HTTPS market-data provider at the configured interval, validates feed quality, and only then runs research. Without a healthy provider connection, analysis is withheld.</p>
            </div>
            <div class="kitt-zone-card"><h3>Recent monitoring cycles</h3>${cycleRows}</div>
            <div class="kitt-zone-card"><h3>Section responsibilities</h3>
                <div class="kitt-risk-row"><span>Quick Trading</span><strong>Short-timeframe research</strong></div>
                <div class="kitt-risk-row"><span>Position Trading</span><strong>Higher-timeframe research</strong></div>
                <div class="kitt-risk-row"><span>Portfolio Management</span><strong>Virtual account monitoring</strong></div>
                <p class="kitt-small-note">Automated entries, position exits, session profit/loss enforcement and portfolio aggregation are not yet connected. They must be implemented and tested before this control centre is described as autonomous trading.</p>
            </div>`;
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

                case "auto-bot":
                    html = await autoBotView();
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
        const autoStart = $("kittAutoStart");
        if (autoStart) autoStart.addEventListener("click", async () => {
            try { await api("/auto-bot-api/sessions/start", { method: "POST", body: JSON.stringify({ section: $("kittAutoSection").value }) }); showMessage("Auto Bot monitoring started in MONITOR_ONLY mode."); renderTab(); }
            catch (error) { showMessage(error.message, true); }
        });
        const autoStop = $("kittAutoStop");
        if (autoStop) autoStop.addEventListener("click", async () => {
            try { await api("/auto-bot-api/sessions/stop", { method: "POST", body: JSON.stringify({ reason: "Stopped from Trading Zone" }) }); showMessage("Auto Bot monitoring stopped."); renderTab(); }
            catch (error) { showMessage(error.message, true); }
        });
        const autoRun = $("kittAutoRunCycle");
        if (autoRun) autoRun.addEventListener("click", async () => {
            try { const result = await api("/auto-bot-api/cycles/run", { method: "POST" }); showMessage("Research cycle: " + result.cycle.status); renderTab(); }
            catch (error) { showMessage(error.message, true); }
        });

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

        const observer = new MutationObserver(() => {
            if (isTradingPage()) {
                inject();
            } else {
                const root = $(ROOT_ID);

                if (root) root.remove();
            }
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
