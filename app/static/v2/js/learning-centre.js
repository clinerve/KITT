
(() => {
    "use strict";

    const ROOT_ID = "kitt-learning-centre";

    const state = {
        tab: "performance",
        accountId: null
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

    async function api(url) {
        const response = await fetch(url, {
            headers: { "Accept": "application/json" }
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.detail || "Unable to load learning data."
            );
        }

        return data;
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
            <header class="kitt-zone-header">
                <div>
                    <span class="kitt-zone-eyebrow">
                        RESEARCH AND EVALUATION
                    </span>
                    <h2>Learning & Performance</h2>
                    <p>
                        Measure simulated outcomes and inspect
                        KITT's recorded decisions.
                    </p>
                </div>
            </header>

            <nav class="kitt-zone-tabs">
                <button data-learning-tab="performance"
                    class="active">
                    Performance
                </button>

                <button data-learning-tab="activity">
                    Activity Log
                </button>

                <button data-learning-tab="decisions">
                    Decision Records
                </button>
            </nav>

            <div id="kittLearningContent">
                Loading learning centre...
            </div>

            <div
                id="kittLearningMessage"
                class="kitt-zone-message"
                hidden
            ></div>
        `;

        return root;
    }

    function inject() {
        const page = $("pageContent");

        if (!page || !isLearningPage()) return;
        if ($(ROOT_ID)) return;

        page.appendChild(createWorkspace());
        attachTabs();
        loadAccount();
    }

    function attachTabs() {
        const root = $(ROOT_ID);

        root.querySelectorAll("[data-learning-tab]").forEach(button => {
            button.addEventListener("click", () => {
                state.tab = button.dataset.learningTab;

                root.querySelectorAll("[data-learning-tab]")
                    .forEach(item => {
                        item.classList.toggle(
                            "active",
                            item.dataset.learningTab === state.tab
                        );
                    });

                render();
            });
        });
    }

    function showMessage(message) {
        const element = $("kittLearningMessage");

        if (element) {
            element.hidden = false;
            element.textContent = message;
        }
    }

    async function loadAccount() {
        try {
            const result = await api(
                "/demo-api/accounts/current"
            );

            state.accountId = result.account?.id || null;

            render();

        } catch (error) {
            showMessage(error.message);
        }
    }

    async function performanceView() {
        if (!state.accountId) {
            return `
                <div class="kitt-zone-card">
                    <h3>No demo account available</h3>
                    <p>
                        Create a virtual demo account in Trading Zone
                        to see completed simulation statistics.
                    </p>
                </div>
            `;
        }

        const result = await api(
            `/control-api/performance/${encodeURIComponent(state.accountId)}`
        );

        const report = result.report;
        const metrics = report.metrics || {};

        return `
            <div class="kitt-performance-grid">
                <article>
                    <span>Closed demo positions</span>
                    <strong>${Number(report.trade_count || 0)}</strong>
                </article>

                <article>
                    <span>Win rate</span>
                    <strong>${Number(metrics.win_rate_percent || 0).toFixed(2)}%</strong>
                </article>

                <article>
                    <span>Net simulated P&L</span>
                    <strong>${Number(metrics.net_pnl || 0).toFixed(2)}</strong>
                </article>

                <article>
                    <span>Profit factor</span>
                    <strong>
                        ${metrics.profit_factor == null
                            ? "—"
                            : Number(metrics.profit_factor).toFixed(2)}
                    </strong>
                </article>

                <article>
                    <span>Average trade</span>
                    <strong>${Number(metrics.average_trade || 0).toFixed(2)}</strong>
                </article>

                <article>
                    <span>Maximum closed-trade drawdown</span>
                    <strong>${Number(metrics.maximum_closed_trade_drawdown || 0).toFixed(2)}</strong>
                </article>
            </div>

            <div class="kitt-zone-card">
                <h3>Performance by instrument</h3>

                ${
                    Object.keys(report.by_symbol || {}).length
                    ? `
                        <div class="kitt-table-wrap">
                            <table class="kitt-zone-table">
                                <thead>
                                    <tr>
                                        <th>Instrument</th>
                                        <th>Trades</th>
                                        <th>Wins</th>
                                        <th>Losses</th>
                                        <th>Net P&L</th>
                                    </tr>
                                </thead>

                                <tbody>
                                    ${Object.entries(report.by_symbol)
                                        .map(([symbol, data]) => `
                                            <tr>
                                                <td>${escapeHTML(symbol)}</td>
                                                <td>${Number(data.trades)}</td>
                                                <td>${Number(data.wins)}</td>
                                                <td>${Number(data.losses)}</td>
                                                <td>${Number(data.net_pnl).toFixed(2)}</td>
                                            </tr>
                                        `).join("")}
                                </tbody>
                            </table>
                        </div>
                    `
                    : "<p>No closed-position statistics yet.</p>"
                }
            </div>

            <p class="kitt-small-note">
                Statistics describe virtual demo outcomes.
                They do not establish future performance.
            </p>
        `;
    }

    async function activityView() {
        const result = await api(
            "/control-api/activity?limit=100"
        );

        const events = result.activity || [];

        return `
            <div class="kitt-zone-card">
                <h3>System activity</h3>

                ${
                    events.length
                    ? `
                        <div class="kitt-activity-list">
                            ${events.map(event => `
                                <article class="kitt-activity-item">
                                    <div>
                                        <strong>
                                            ${escapeHTML(event.event)}
                                        </strong>

                                        <span class="kitt-severity">
                                            ${escapeHTML(event.severity)}
                                        </span>
                                    </div>

                                    <p>${escapeHTML(event.message)}</p>

                                    <small>
                                        ${escapeHTML(event.created_at)}
                                    </small>
                                </article>
                            `).join("")}
                        </div>
                    `
                    : "<p>No activity records available.</p>"
                }
            </div>
        `;
    }

    async function decisionsView() {
        const result = await api(
            "/control-api/activity?category=RISK&limit=100"
        );

        const events = result.activity || [];

        return `
            <div class="kitt-zone-card">
                <h3>Risk and decision records</h3>

                ${
                    events.length
                    ? `
                        <div class="kitt-activity-list">
                            ${events.map(event => `
                                <article class="kitt-activity-item">
                                    <div>
                                        <strong>${escapeHTML(event.event)}</strong>
                                        <span class="kitt-severity">
                                            ${escapeHTML(event.severity)}
                                        </span>
                                    </div>

                                    <p>${escapeHTML(event.message)}</p>

                                    <small>
                                        Reference:
                                        ${escapeHTML(event.reference_id || "—")}
                                    </small>

                                    <small>
                                        ${escapeHTML(event.created_at)}
                                    </small>

                                    <details>
                                        <summary>Decision details</summary>
                                        <pre>${escapeHTML(
                                            JSON.stringify(event.details, null, 2)
                                        )}</pre>
                                    </details>
                                </article>
                            `).join("")}
                        </div>
                    `
                    : "<p>No risk decision records available.</p>"
                }
            </div>
        `;
    }

    async function render() {
        const content = $("kittLearningContent");

        if (!content) return;

        content.innerHTML = "<p>Loading records...</p>";

        try {
            if (state.tab === "performance") {
                content.innerHTML = await performanceView();
            } else if (state.tab === "activity") {
                content.innerHTML = await activityView();
            } else {
                content.innerHTML = await decisionsView();
            }

        } catch (error) {
            content.innerHTML = "";
            showMessage(error.message);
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
