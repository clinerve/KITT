
(() => {
    "use strict";

    const ROOT_ID = "kitt-learning-centre";

    const state = {
        tab: "performance",
        accountId: null,
        category: "",
        severity: "",
        search: "",
        limit: 100,
        loading: false
    };

    const $ = id => document.getElementById(id);

    const escapeHTML = value =>
        String(value ?? "").replace(/[&<>"']/g, char => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#039;"
        })[char]);

    const number = (value, decimals = 2) => {
        const parsed = Number(value);
        return Number.isFinite(parsed)
            ? parsed.toFixed(decimals)
            : "—";
    };

    function formatDate(value) {
        if (!value) return "Timestamp unavailable";

        const date = new Date(value);

        if (Number.isNaN(date.getTime())) {
            return String(value);
        }

        return new Intl.DateTimeFormat(undefined, {
            dateStyle: "medium",
            timeStyle: "medium"
        }).format(date);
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

    function isLearningPage() {
        const page = $("pageContent");

        return Boolean(
            page &&
            /learning\s*&\s*performance/i.test(
                page.innerText || ""
            )
        );
    }

    function createWorkspace() {
        const root = document.createElement("section");

        root.id = ROOT_ID;
        root.className = "kitt-learning-centre";

        root.innerHTML = `
            <div class="kitt-learning-toolbar">
                <div>
                    <span class="kitt-zone-eyebrow">
                        RESEARCH EVALUATION
                    </span>
                    <p class="kitt-learning-description">
                        Auditable performance, research activity
                        and recorded decision history.
                    </p>
                </div>

                <button
                    type="button"
                    class="kitt-learning-refresh"
                    data-learning-action="refresh"
                >
                    Refresh records
                </button>
            </div>

            <nav class="kitt-learning-tabs"
                aria-label="Learning centre sections">

                <button
                    type="button"
                    data-kitt-learning-tab="performance"
                    class="active"
                >
                    Performance
                </button>

                <button
                    type="button"
                    data-kitt-learning-tab="backtests"
                >
                    Backtest History
                </button>

                <button
                    type="button"
                    data-kitt-learning-tab="activity"
                >
                    Activity Log
                </button>

                <button
                    type="button"
                    data-kitt-learning-tab="decisions"
                >
                    Decision Records
                </button>
            </nav>

            <div
                id="kittLearningMessage"
                class="kitt-learning-message"
                role="status"
                hidden
            ></div>

            <div id="kittLearningContent">
                Loading learning centre...
            </div>
        `;

        return root;
    }

    function inject() {
        const page = $("pageContent");

        if (!page || !isLearningPage()) return;
        if ($(ROOT_ID)) return;

        page.appendChild(createWorkspace());
        attachEvents();
        loadAccount();
    }

    function showMessage(message, type = "error") {
        const element = $("kittLearningMessage");

        if (!element) return;

        element.hidden = !message;
        element.textContent = message || "";
        element.dataset.type = type;
    }

    function setActiveTab() {
        const root = $(ROOT_ID);
        if (!root) return;

        root.querySelectorAll("[data-kitt-learning-tab]")
            .forEach(button => {
                button.classList.toggle(
                    "active",
                    button.dataset.kittLearningTab === state.tab
                );
            });
    }

    function attachEvents() {
        const root = $(ROOT_ID);
        if (!root) return;

        root.addEventListener("click", event => {
            const tab = event.target.closest(
                "[data-kitt-learning-tab]"
            );

            if (tab) {
                state.tab = tab.dataset.kittLearningTab;
                setActiveTab();
                render();
                return;
            }

            const action = event.target.closest(
                "[data-learning-action]"
            );

            if (action?.dataset.learningAction === "refresh") {
                refresh();
            }

            const backtestButton = event.target.closest("[data-backtest-id]");
            if (backtestButton) {
                loadBacktestDetails(backtestButton.dataset.backtestId);
            }

        });

        root.addEventListener("change", event => {
            if (event.target.id === "learningCategory") {
                state.category = event.target.value;
                render();
            }

            if (event.target.id === "learningSeverity") {
                state.severity = event.target.value;
                render();
            }
        });

        root.addEventListener("input", event => {
            if (event.target.id === "learningSearch") {
                state.search = event.target.value;
                filterVisibleEvents();
            }
        });
    }

        async function loadAccount() {
        try {
            const result = await window.KITTApi.getCurrentDemoAccount({
                noCache: true
            });

            state.accountId = result.account?.id || null;
            await render();

        } catch (error) {
            showMessage(
                error.message || "Unable to load demo account details."
            );
        }
    }

    async function refresh() {
        showMessage("Refreshing records...", "info");

        try {
            await render();
            showMessage("Records refreshed.", "success");
        } catch (error) {
            showMessage(error.message);
        }
    }

    function metricCard(label, value, note) {
        return `
            <article class="kitt-learning-metric">
                <span>${escapeHTML(label)}</span>
                <strong>${escapeHTML(value)}</strong>
                <small>${escapeHTML(note)}</small>
            </article>
        `;
    }

        async function performanceView() {
        if (!state.accountId) {
            return `
                <section class="kitt-learning-panel">
                    <h3>No virtual demo account</h3>
                    <p>
                        Create a virtual account in Trading Zone
                        before performance statistics can be calculated.
                    </p>
                    <p class="kitt-learning-muted">
                        No sample performance figures are displayed.
                    </p>
                </section>
            `;
        }

        const result = await window.KITTApi.getDemoPerformance(
            state.accountId,
            { noCache: true }
        );

        const report = result.report || {};
        const metrics = report.metrics || {};

        const displayRatio = value =>
            value == null ? "—" : number(value, 3);

        const cards = [
            metricCard(
                "Closed positions",
                String(report.trade_count ?? 0),
                "Recorded virtual positions"
            ),
            metricCard(
                "Win rate",
                `${number(metrics.win_rate_percent)}%`,
                "Winning positions / all closed positions"
            ),
            metricCard(
                "Net simulated P&L",
                number(metrics.net_pnl),
                "Account currency"
            ),
            metricCard(
                "Profit factor",
                displayRatio(metrics.profit_factor),
                "Gross profit / gross loss"
            ),
            metricCard(
                "Expectancy",
                number(metrics.expectancy),
                "Average realised result per position"
            ),
            metricCard(
                "Average winning result",
                number(metrics.average_win),
                "Mean result of winning positions"
            ),
            metricCard(
                "Average losing result",
                number(metrics.average_loss),
                "Mean result of losing positions"
            ),
            metricCard(
                "Payoff ratio",
                displayRatio(metrics.payoff_ratio),
                "Average win / absolute average loss"
            ),
            metricCard(
                "Maximum drawdown",
                number(metrics.maximum_closed_trade_drawdown),
                "Closed-trade cumulative P&L drawdown"
            ),
            metricCard(
                "Longest winning streak",
                String(metrics.longest_winning_streak ?? 0),
                "Consecutive profitable closes"
            ),
            metricCard(
                "Longest losing streak",
                String(metrics.longest_losing_streak ?? 0),
                "Consecutive unprofitable closes"
            ),
            metricCard(
                "Breakeven positions",
                String(metrics.breakeven_trades ?? 0),
                "Closed positions with zero realised result"
            )
        ].join("");

        const symbols = Object.entries(report.by_symbol || {});
        const directions = Object.entries(report.by_direction || {});

        const renderBreakdown = (title, rows, firstColumn) => `
            <section class="kitt-learning-panel">
                <div class="kitt-learning-panel-heading">
                    <div>
                        <h3>${title}</h3>
                        <p>Historical results from closed virtual positions.</p>
                    </div>
                    <span class="kitt-learning-tag">DEMO DATA</span>
                </div>

                ${rows.length ? `
                    <div class="kitt-learning-table-wrap">
                        <table class="kitt-learning-table">
                            <thead>
                                <tr>
                                    <th>${firstColumn}</th>
                                    <th>Trades</th>
                                    <th>Wins</th>
                                    <th>Losses</th>
                                    <th>Win rate</th>
                                    <th>Net P&amp;L</th>
                                    <th>Average</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${rows.map(([key, item]) => `
                                    <tr>
                                        <td>${escapeHTML(key)}</td>
                                        <td>${Number(item.trades || 0)}</td>
                                        <td>${Number(item.wins || 0)}</td>
                                        <td>${Number(item.losses || 0)}</td>
                                        <td>${number(item.win_rate_percent)}%</td>
                                        <td>${number(item.net_pnl)}</td>
                                        <td>${number(item.average_trade)}</td>
                                    </tr>
                                `).join("")}
                            </tbody>
                        </table>
                    </div>
                ` : `
                    <div class="kitt-learning-empty">
                        No closed positions are available for this breakdown.
                    </div>
                `}
            </section>
        `;

        return `
            <div class="kitt-learning-metrics">
                ${cards}
            </div>

            ${renderBreakdown(
                "Performance by instrument",
                symbols,
                "Instrument"
            )}

            ${renderBreakdown(
                "Performance by direction",
                directions,
                "Direction"
            )}

            <section class="kitt-learning-panel">
                <h3>Metric methodology</h3>

                <div class="kitt-learning-definitions">
                    <p>
                        <strong>Expectancy:</strong>
                        average realised result per closed position.
                    </p>
                    <p>
                        <strong>Profit factor:</strong>
                        gross realised gains divided by absolute gross losses.
                        It is unavailable when there are no losing positions.
                    </p>
                    <p>
                        <strong>Payoff ratio:</strong>
                        average winning result divided by the absolute
                        average losing result.
                    </p>
                    <p>
                        <strong>Maximum drawdown:</strong>
                        peak-to-trough decline in cumulative closed-trade
                        realised P&amp;L. It is not intratrade equity drawdown.
                    </p>
                </div>
            </section>

            <p class="kitt-learning-disclaimer">
                ${escapeHTML(
                    report.methodology?.costs_included === false
                        ? "Reported results do not include separately modelled costs."
                        : "Reported results use the available virtual account records."
                )}
                These are historical simulated measurements, not forecasts.
            </p>
        `;
    }

    function eventCard(event) {
        const details = event.details || {};
        const detailsText = JSON.stringify(details, null, 2);

        return `
            <article class="kitt-learning-event"
                data-event-search="${
                    escapeHTML([
                        event.event,
                        event.category,
                        event.severity,
                        event.symbol,
                        event.message,
                        event.reference_id
                    ].join(" ").toLowerCase())
                }">

                <div class="kitt-learning-event-top">
                    <div>
                        <strong>
                            ${escapeHTML(event.event || "Unknown event")}
                        </strong>

                        <div class="kitt-learning-event-meta">
                            <span>${escapeHTML(event.category || "SYSTEM")}</span>
                            <span>${escapeHTML(event.symbol || "No symbol")}</span>
                            <span>${escapeHTML(event.timeframe || "No timeframe")}</span>
                        </div>
                    </div>

                    <span class="kitt-learning-severity"
                        data-severity="${escapeHTML(
                            String(event.severity || "INFO").toUpperCase()
                        )}">
                        ${escapeHTML(event.severity || "INFO")}
                    </span>
                </div>

                <p>${escapeHTML(event.message || "")}</p>

                <div class="kitt-learning-event-footer">
                    <time>${escapeHTML(formatDate(event.created_at))}</time>
                    <span>
                        Ref: ${escapeHTML(event.reference_id || "—")}
                    </span>
                </div>

                <details class="kitt-learning-details">
                    <summary>Inspect event payload</summary>
                    <pre>${escapeHTML(detailsText)}</pre>
                </details>
            </article>
        `;
    }

    function eventFilters() {
        return `
            <div class="kitt-learning-filters">
                <input
                    id="learningSearch"
                    type="search"
                    placeholder="Search event, symbol, message or reference..."
                    value="${escapeHTML(state.search)}"
                    aria-label="Search activity records"
                >

                <select id="learningCategory"
                    aria-label="Filter by category">
                    <option value="">All categories</option>
                    ${[
                        "SYSTEM",
                        "MARKET",
                        "RESEARCH",
                        "SETUP",
                        "DEMO",
                        "RISK",
                        "FEED",
                        "LEARNING",
                        "STRATEGY",
                        "BACKTEST",
                        "QUEUE",
                        "CONTROL",
                        "EXECUTION"
                    ].map(value => `
                        <option value="${value}"
                            ${state.category === value ? "selected" : ""}>
                            ${value}
                        </option>
                    `).join("")}
                </select>

                <select id="learningSeverity"
                    aria-label="Filter by severity">
                    <option value="">All severities</option>
                    ${["INFO","SUCCESS","WARNING","ERROR"].map(value => `
                        <option value="${value}"
                            ${state.severity === value ? "selected" : ""}>
                            ${value}
                        </option>
                    `).join("")}
                </select>
            </div>
        `;
    }

       async function loadEvents(categoryOverride = null) {
        const category = categoryOverride !== null
            ? categoryOverride
            : state.category;

        return window.KITTApi.getActivity(
            {
                category,
                severity: state.severity,
                limit: state.limit
            },
            { noCache: true }
        );
    }

    async function activityView() {
        const result = await loadEvents();
        const events = result.activity || [];
        const summary = result.summary || {};

        const visible = events.length
            ? events.map(eventCard).join("")
            : `
                <div class="kitt-learning-empty">
                    No matching activity records were returned.
                    This does not imply that the system is live
                    or that the market has no activity.
                </div>
            `;

        return `
            <section class="kitt-learning-summary">
                ${metricCard(
                    "Total returned",
                    String(result.count ?? events.length),
                    "Records matching server-side filters"
                )}
                ${metricCard(
                    "Errors",
                    String(summary.error || 0),
                    "Recorded error events"
                )}
                ${metricCard(
                    "Warnings",
                    String(summary.warning || 0),
                    "Recorded warning events"
                )}
                ${metricCard(
                    "Successful events",
                    String(summary.success || 0),
                    "Recorded success events"
                )}
            </section>

            <section class="kitt-learning-panel">
                <div class="kitt-learning-panel-heading">
                    <div>
                        <h3>System activity</h3>
                        <p>
                            Timestamped records from KITT services.
                        </p>
                    </div>
                    <span class="kitt-learning-tag">
                        AUDIT TRAIL
                    </span>
                </div>

                ${eventFilters()}

                <div id="kittLearningEvents"
                    class="kitt-learning-events">
                    ${visible}
                </div>

                <p class="kitt-learning-muted">
                    Display limit: ${state.limit} records.
                    Timestamps are rendered in your device's local timezone.
                </p>
            </section>
        `;
    }

    async function decisionsView() {
        const result = await loadEvents("RISK");
        const events = result.activity || [];

        return `
            <section class="kitt-learning-panel">
                <div class="kitt-learning-panel-heading">
                    <div>
                        <h3>Risk decision records</h3>
                        <p>
                            Approvals, rejections and recorded
                            risk-control events.
                        </p>
                    </div>
                    <span class="kitt-learning-tag">
                        RISK AUDIT
                    </span>
                </div>

                ${eventFilters()}

                <div id="kittLearningEvents"
                    class="kitt-learning-events">
                    ${
                        events.length
                        ? events.map(eventCard).join("")
                        : `
                            <div class="kitt-learning-empty">
                                No risk events are recorded yet.
                            </div>
                        `
                    }
                </div>
            </section>
        `;
    }

    function filterVisibleEvents() {
        const container = $("kittLearningEvents");
        if (!container) return;

        const query = state.search.trim().toLowerCase();

        container.querySelectorAll("[data-event-search]")
            .forEach(item => {
                const matches = !query ||
                    item.dataset.eventSearch.includes(query);

                item.hidden = !matches;
            });
    }

    async function backtestsView() {
        const result = await window.KITTApi.getBacktestHistory(100, { noCache: true });
        const runs = Array.isArray(result.backtests) ? result.backtests : [];
        if (!runs.length) {
            return `
                <section class="kitt-learning-panel">
                    <h3>No historical backtests recorded</h3>
                    <p>Run a research backtest after importing or configuring a verified historical dataset. KITT will list the persisted results here.</p>
                    <p class="kitt-learning-muted">No sample metrics or synthetic results are displayed.</p>
                </section>
            `;
        }
        const rows = runs.map(run => {
            const metrics = run.metrics || {};
            const dataset = run.dataset || {};
            return `
                <tr>
                    <td>
                        <strong>${escapeHTML(run.symbol || "—")}</strong>
                        <small>${escapeHTML(run.timeframe || "—")} · ${escapeHTML(run.source || "Source unavailable")}</small>
                    </td>
                    <td>${Number(dataset.candles || 0).toLocaleString()}</td>
                    <td>${Number(metrics.trade_count || 0).toLocaleString()}</td>
                    <td>${number(metrics.win_rate)}%</td>
                    <td>${number(metrics.net_pnl)}</td>
                    <td>${metrics.profit_factor == null ? "—" : number(metrics.profit_factor, 3)}</td>
                    <td>${escapeHTML(run.status || "unknown")}</td>
                    <td><button type="button" data-backtest-id="${escapeHTML(run.backtest_id)}">Inspect</button></td>
                </tr>
            `;
        }).join("");
        return `
            <section class="kitt-learning-panel">
                <div class="kitt-learning-panel-heading">
                    <div>
                        <h3>Historical backtest registry</h3>
                        <p>Persisted research runs with their dataset and engine-reported metrics.</p>
                    </div>
                    <span class="kitt-learning-tag">RESEARCH ONLY</span>
                </div>
                <div class="kitt-learning-table-wrap">
                    <table class="kitt-learning-table">
                        <thead><tr>
                            <th>Instrument</th><th>Candles</th><th>Trades</th>
                            <th>Win rate</th><th>Net P&amp;L</th><th>Profit factor</th>
                            <th>Status</th><th>Details</th>
                        </tr></thead>
                        <tbody>${rows}</tbody>
                    </table>
                </div>
                <p class="kitt-learning-muted">Historical results are sensitive to dataset quality and modelling assumptions. They are not forecasts.</p>
                <div id="kittBacktestDetail" aria-live="polite"></div>
            </section>
        `;
    }

    async function loadBacktestDetails(backtestId) {
        const target = $("kittBacktestDetail");
        if (!target) return;
        target.textContent = "Loading persisted backtest details...";
        try {
            const result = await window.KITTApi.getBacktestDetails(backtestId, { noCache: true });
            const costs = result.cost_assumptions || {};
            const dataset = result.dataset || {};
            const parameters = result.parameters || {};
            target.innerHTML = `
                <div class="kitt-learning-panel">
                    <h3>Backtest details</h3>
                    <p><strong>ID:</strong> ${escapeHTML(result.backtest_id)}</p>
                    <p><strong>Dataset period:</strong> ${escapeHTML(dataset.period_start || "—")} to ${escapeHTML(dataset.period_end || "—")}</p>
                    <p><strong>Engine:</strong> ${escapeHTML(result.engine_version || "—")}</p>
                    <p><strong>Cost assumptions:</strong> spread ${escapeHTML(costs.spread ?? "not recorded")}, slippage ${escapeHTML(costs.slippage ?? "not recorded")}, quantity ${escapeHTML(costs.quantity ?? "not recorded")}</p>
                    <p><strong>Parameters:</strong></p>
                    <pre>${escapeHTML(JSON.stringify(parameters, null, 2))}</pre>
                </div>
            `;
        } catch (error) {
            target.textContent = error.message || "Unable to load backtest details.";
        }
    }

    async function render() {
        const content = $("kittLearningContent");
        if (!content || state.loading) return;

        state.loading = true;
        content.innerHTML =
            '<div class="kitt-learning-loading">Loading records...</div>';

        try {
            if (state.tab === "performance") {
                content.innerHTML = await performanceView();
            } else if (state.tab === "backtests") {
                content.innerHTML = await backtestsView();
            } else if (state.tab === "activity") {
                content.innerHTML = await activityView();
            } else {
                content.innerHTML = await decisionsView();
            }

            filterVisibleEvents();
            showMessage("");

        } catch (error) {
            content.innerHTML = `
                <div class="kitt-learning-error">
                    <strong>Unable to load this workspace.</strong>
                    <p>${escapeHTML(error.message)}</p>
                </div>
            `;
        } finally {
            state.loading = false;
        }
    }

    function observeNavigation() {
        const page = $("pageContent");
        if (!page) return;

        const observer = new MutationObserver(() => {
            if (isLearningPage()) {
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

    if (document.readyState === "loading") {
        document.addEventListener(
            "DOMContentLoaded",
            observeNavigation,
            { once: true }
        );
    } else {
        observeNavigation();
    }
})();
