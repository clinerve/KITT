
(() => {
    "use strict";

    const ROOT_ID = "kitt-free-setups-enhanced";

    const state = {
        symbol: "",
        timeframe: "",
        status: "",
        setups: [],
        selected: null,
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

    const number = value => {
        if (value === null || value === undefined || value === "") return "—";
        const parsed = Number(value);
        return Number.isFinite(parsed) && parsed > 0 ? parsed.toFixed(5) : "—";
    };

        async function request(url, options = {}) {
        const client = window.KITTApi;

        if (!client || typeof client.request !== "function") {
            throw new Error(
                "KITT API client is unavailable. Reload the dashboard."
            );
        }

        return client.request(url, options);
    }

    function isFreeSetupsPage() {
        const page = $("pageContent");

        return Boolean(
            page &&
            /free setups/i.test(page.innerText || "")
        );
    }

    function markup() {
        return `
            <section id="${ROOT_ID}" class="kitt-free-setups">

                <header class="kitt-free-setups-header">
                    <div>
                        <span class="kitt-zone-eyebrow">
                            RESEARCH SIGNAL CATALOGUE
                        </span>
                        <h2>Free Setups</h2>
                        <p>
                            Review hypothetical research setups.
                            Nothing here represents an executed position.
                        </p>
                    </div>

                    <button
                        type="button"
                        data-free-action="refresh"
                    >
                        Refresh setups
                    </button>
                </header>

                <div class="kitt-free-setup-filters">
                    <label>
                        Instrument
                        <select id="freeSetupSymbol">
                            <option value="">All instruments</option>
                            <option value="EURUSD">EURUSD</option>
                            <option value="XAUUSD">XAUUSD</option>
                        </select>
                    </label>

                    <label>
                        Timeframe
                        <select id="freeSetupTimeframe">
                            <option value="">All timeframes</option>
                            ${[
                                "M1","M5","M15","M30",
                                "H1","H4","D1","W1"
                            ].map(frame => `
                                <option value="${frame}">
                                    ${frame}
                                </option>
                            `).join("")}
                        </select>
                    </label>

                    <label>
                        Status
                        <select id="freeSetupStatus">
                            <option value="">All statuses</option>
                            ${[
                                "PENDING",
                                "WAIT",
                                "ACTIVE",
                                "INVALIDATED",
                                "EXPIRED",
                                "COMPLETED"
                            ].map(status => `
                                <option value="${status}">
                                    ${status}
                                </option>
                            `).join("")}
                        </select>
                    </label>
                </div>

                <section class="kitt-free-qualified">
                    <div class="kitt-free-history-heading">
                        <div><h3>Qualified trade plans</h3>
                        <p>Only fully priced, validated research candidates appear here. WAIT and incomplete records are excluded.</p></div>
                    </div>
                    <div id="freeSetupQualified" class="kitt-free-table-scroll">Loading qualified plans...</div>
                </section>

                <div
                    id="freeSetupSummary"
                    class="kitt-free-setup-summary"
                ></div>
                <div
                    id="freeSetupDailyTarget"
                    class="kitt-free-setup-message"
                    role="status"
                ></div>

                <div
                    id="freeSetupAnalytics"
                    class="kitt-free-analytics-container"
                ></div>

                <div
                    id="freeSetupMessage"
                    class="kitt-free-setup-message"
                    role="status"
                    hidden
                ></div>



                <section class="kitt-free-history">
                    <div class="kitt-free-history-heading">
                        <div><h3>Research history</h3>
                        <p>Chronological audit trail. Scroll down to reach the newest research record.</p></div>
                        <span id="freeSetupHistoryCount">0 records</span>
                    </div>
                    <div id="freeSetupList" class="kitt-free-table-scroll" tabindex="0">Loading research history...</div>
                </section>

                <section
                    id="freeSetupDetail"
                    class="kitt-free-setup-detail"
                    hidden
                ></section>
            </section>
        `;
    }

    function showMessage(message) {
        const element = $("freeSetupMessage");

        if (!element) return;

        element.hidden = !message;
        element.textContent = message || "";
    }

    function filters() {
        const params = new URLSearchParams();

        if (state.symbol) {
            params.set("symbol", state.symbol);
        }

        if (state.timeframe) {
            params.set("timeframe", state.timeframe);
        }

        if (state.status) {
            params.set("status", state.status);
        }

        params.set("limit", "200");

        return params.toString();
    }

    function dailyTargetMarkup(summary) {
        if (!summary) return "Daily setup target status is unavailable."; 
        const target = Number(summary.daily_target) || 3;
        const qualified = Number(summary.today_qualified) || 0;
        const remaining = Math.max(0, target - qualified);
        const message = summary.target_met === true
            ? "Daily target reached. KITT continues scanning without relaxing its standards."
            : remaining + " more qualifying setup" + (remaining === 1 ? "" : "s") + " to reach the daily target. No weak setups will be added to fill the gap.";
        return "<strong>Daily research target: " + qualified + "/" + target + "</strong><span>" + escapeHTML(message) + "</span><small>Minimum rule score: " + (Number(summary.minimum_setup_score) || 75) + "/100 · Target is not a quota.</small>";
    }

    function summaryMarkup(items) {
        const counts = {};

        for (const item of items) {
            const status = String(
                item.status || "UNKNOWN"
            ).toUpperCase();

            counts[status] = (counts[status] || 0) + 1;
        }

        return `
            <article>
                <span>Returned setups</span>
                <strong>${items.length}</strong>
            </article>

            <article>
                <span>Pending</span>
                <strong>${counts.PENDING || 0}</strong>
            </article>

            <article>
                <span>Waiting</span>
                <strong>${counts.WAIT || 0}</strong>
            </article>

            <article>
                <span>Active</span>
                <strong>${counts.ACTIVE || 0}</strong>
            </article>
        `;
    }

        function analyticsMarkup(analytics) {
        if (!analytics) {
            return "";
        }

        const statuses = analytics.by_status || {};
        const symbols = analytics.by_symbol || {};
        const timeframes = analytics.by_timeframe || {};
        const scoreBands = analytics.by_score_band || {};
        const versions = analytics.by_strategy_version || [];

        const distribution = (heading, values) => {
            const entries = Object.entries(values);

            return `
                <section class="kitt-free-analytics-panel">
                    <h4>${escapeHTML(heading)}</h4>

                    ${
                        entries.length
                        ? entries.map(([name, count]) => `
                            <div class="kitt-free-analytics-row">
                                <span>${escapeHTML(name)}</span>
                                <strong>${Number(count) || 0}</strong>
                            </div>
                        `).join("")
                        : "<p>No records available.</p>"
                    }
                </section>
            `;
        };

        return `
            <section class="kitt-free-analytics">
                <div class="kitt-free-analytics-heading">
                    <div>
                        <span class="kitt-zone-eyebrow">
                            DESCRIPTIVE STATISTICS
                        </span>
                        <h3>Research analytics</h3>
                    </div>
                    <span>${Number(analytics.total_setups) || 0} records</span>
                </div>

                <div class="kitt-free-analytics-metrics">
                    <article>
                        <span>Total research records</span>
                        <strong>
                            ${Number(analytics.total_setups) || 0}
                        </strong>
                    </article>

                    <article>
                        <span>Average rule score</span>
                        <strong>
                            ${
                                analytics.average_rule_score == null
                                ? "—"
                                : `${escapeHTML(analytics.average_rule_score)}/100`
                            }
                        </strong>
                    </article>

                    <article>
                        <span>Strategy versions</span>
                        <strong>${versions.length}</strong>
                    </article>
                </div>

                <div class="kitt-free-analytics-grid">
                    ${distribution("Status distribution", statuses)}
                    ${distribution("Instrument distribution", symbols)}
                    ${distribution("Timeframe distribution", timeframes)}
                    ${distribution("Rule-score bands", scoreBands)}
                </div>

                <section class="kitt-free-analytics-panel">
                    <h4>Strategy version records</h4>

                    ${
                        versions.length
                        ? `
                            <div class="kitt-free-version-list">
                                ${versions.map(version => `
                                    <div>
                                        <span>
                                            ${escapeHTML(version.strategy_name)}
                                            · v${escapeHTML(version.strategy_version)}
                                        </span>
                                        <strong>${Number(version.setups) || 0}</strong>
                                    </div>
                                `).join("")}
                            </div>
                        `
                        : "<p>No strategy records available.</p>"
                    }
                </section>

                <p class="kitt-free-analytics-note">
                    ${escapeHTML(analytics.interpretation || "")}
                </p>
            </section>
        `;
    }

    function hasCompleteTradePlan(item) {
        const direction = String(item.direction || "").toUpperCase();
        const status = String(item.status || "").toUpperCase();
        const levels = [item.entry_price, item.stop_loss, item.target_1];
        return item.strategy_version === "1.2.0"
            && ["BUY", "SELL"].includes(direction)
            && ["PENDING", "ACTIVE"].includes(status)
            && levels.every(value => value !== null && value !== undefined
                && value !== "" && Number.isFinite(Number(value)) && Number(value) > 0);
    }

    function setupTableRow(item) {
        const id = item.id || item.setup_id;
        const direction = String(item.direction || "WAIT").toUpperCase();
        const created = item.created_at || item.candle_timestamp || "—";
        return `
            <tr data-free-setup-row="${escapeHTML(id)}">
                <td>${escapeHTML(item.symbol || "—")}</td>
                <td><strong>${escapeHTML(direction)}</strong></td>
                <td>${escapeHTML(item.timeframe || "—")}</td>
                <td>${number(item.entry_price)}</td>
                <td>${number(item.stop_loss)}</td>
                <td>${number(item.target_1)}</td>
                <td>${item.risk_reward_1 == null ? "—" : escapeHTML(item.risk_reward_1) + ":1"}</td>
                <td>${Number.isFinite(Number(item.score)) ? escapeHTML(item.score) + "/100" : "—"}</td>
                <td><span class="kitt-free-setup-status" data-status="${escapeHTML(item.status || "UNKNOWN")}">${escapeHTML(item.status || "UNKNOWN")}</span></td>
                <td>${escapeHTML(created)}</td>
                <td><button type="button" data-free-setup-id="${escapeHTML(id)}">Inspect</button></td>
            </tr>`;
    }

    function setupTable(items, emptyText) {
        if (!items.length) return `<div class="kitt-free-setup-empty">${escapeHTML(emptyText)}</div>`;
        return `
            <table class="kitt-free-history-table">
                <thead><tr>
                    <th>Instrument</th><th>Direction</th><th>Timeframe</th>
                    <th>Entry</th><th>Stop loss</th><th>Take profit</th>
                    <th>R:R</th><th>Score</th><th>Status</th><th>Created</th><th></th>
                </tr></thead>
                <tbody>${items.map(setupTableRow).join("")}</tbody>
            </table>`;
    }

        function detailMarkup(item) {
        const direction = String(item.direction || "").toUpperCase();
        const levels = [["Entry", item.entry_price], ["Stop loss", item.stop_loss], ["Take profit 1", item.target_1], ["Take profit 2", item.target_2], ["Take profit 3", item.target_3]];
        const reasoning = Array.isArray(item.reasoning) ? item.reasoning : [];
        return `
            <div class="kitt-free-detail-heading"><div><span class="kitt-zone-eyebrow">TRADE PLAN</span>
                <h3>${escapeHTML(item.symbol)} · ${escapeHTML(direction)} · ${escapeHTML(item.timeframe)}</h3>
                <p>Qualified research plan</p></div>
                <button type="button" data-free-action="close-detail">Close</button></div>
            <div class="kitt-free-detail-grid">${levels.map(([label,value]) => `<article><span>${label}</span><strong>${number(value)}</strong></article>`).join("")}</div>
            <div class="kitt-free-detail-section"><h4>Why this setup qualified</h4>
                ${reasoning.length ? `<ul>${reasoning.map(reason => `<li>${escapeHTML(reason)}</li>`).join("")}</ul>` : "<p>Validated strategy confluence.</p>"}</div>
            <p class="kitt-free-setup-disclaimer">Research information only. Order execution remains separately controlled.</p>
        `;
    }
       async function loadSetups() {
        if (state.loading) return;

        state.loading = true;

        const list = $("freeSetupList");
        const summary = $("freeSetupSummary");

        if (list) {
            list.textContent = "Loading setup records...";
        }

        try {
                             const setupPromise =
                window.KITTApi.getResearchSetups(
                    {
                        symbol: state.symbol,
                        timeframe: state.timeframe,
                        status: state.status,
                        limit: 200
                    },
                    { noCache: true }
                );

            const dailySummaryPromise =
                window.KITTApi.getSetupSummary({ noCache: true });

            const analyticsPromise =
                window.KITTApi.getResearchSetupAnalytics(
                    {
                        symbol: state.symbol,
                        timeframe: state.timeframe
                    },
                    { noCache: true }
                );

            const [setupResult, analyticsResult, dailySummaryResult] =
                await Promise.allSettled([
                    setupPromise,
                    analyticsPromise,
                    dailySummaryPromise
                ]);

            if (setupResult.status === "rejected") {
                throw setupResult.reason;
            }

            const data = setupResult.value;

            const dailyTargetContainer = $("freeSetupDailyTarget");
            if (dailyTargetContainer) {
                dailyTargetContainer.innerHTML =
                    dailySummaryResult.status === "fulfilled"
                    ? dailyTargetMarkup(dailySummaryResult.value.summary)
                    : "Daily setup target status is temporarily unavailable.";
            }

            const analyticsContainer =
                $("freeSetupAnalytics");

            if (analyticsContainer) {
                if (analyticsResult.status === "fulfilled") {
                    analyticsContainer.innerHTML =
                        analyticsMarkup(
                            analyticsResult.value.analytics
                        );
                } else {
                    analyticsContainer.textContent =
                        "Research analytics are temporarily unavailable.";
                }
            }

            state.setups = Array.isArray(data.setups)
                ? data.setups
                : [];

            if (summary) {
                summary.innerHTML = summaryMarkup(state.setups);
            }

            const qualified = state.setups.filter(hasCompleteTradePlan);
            const qualifiedContainer = $("freeSetupQualified");
            if (qualifiedContainer) {
                qualifiedContainer.innerHTML = setupTable(
                    [...qualified].sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || ""))),
                    "No fully qualified trade plans are available. KITT will keep analysing rather than publish incomplete entry, stop or target levels."
                );
            }

            const chronological = [...state.setups].sort((a, b) =>
                String(a.created_at || a.candle_timestamp || "").localeCompare(
                    String(b.created_at || b.candle_timestamp || "")
                )
            );
            const historyCount = $("freeSetupHistoryCount");
            if (historyCount) historyCount.textContent = chronological.length + " records";
            if (list) {
                list.innerHTML = setupTable(
                    chronological,
                    "No research history matches these filters."
                );
            }

            showMessage("");
        } catch (error) {
            if (list) {
                list.textContent = "Unable to load research setups.";
            }
            showMessage(error.message || "Research setup loading failed.");
        } finally {
            state.loading = false;
        }
    }

    async function openDetail(id) {
        const detail = $("freeSetupDetail");

        if (!detail || !id) return;

        detail.hidden = false;
        detail.innerHTML = "Loading setup details and history...";

        try {
            const setupResult = await window.KITTApi.getResearchSetup(id, { noCache: true });
            const record = setupResult.setup;
            state.selected = record && record.setup ? record.setup : record;
            if (!hasCompleteTradePlan(state.selected)) {
                throw new Error("This record is no longer an active qualified BUY or SELL setup.");
            }
            detail.innerHTML = detailMarkup(state.selected);

            detail.scrollIntoView({
                behavior: "smooth",
                block: "start"
            });

        } catch (error) {
            detail.textContent = error.message;
        }
    }

        async function transitionSelectedSetup(status) {
        if (!state.selected) return;

        const id = state.selected.id || state.selected.setup_id;
        const reasonInput = $("freeSetupTransitionReason");
        const reason = reasonInput?.value.trim() || "";

        if (reason.length < 3) {
            showMessage(
                "Enter a transition reason of at least 3 characters."
            );
            return;
        }

        const buttons = document.querySelectorAll(
            "[data-free-transition]"
        );

        buttons.forEach(button => {
            button.disabled = true;
        });

        try {
            await window.KITTApi.transitionResearchSetup(
                id,
                status,
                reason
            );

            showMessage(`Research status updated to ${status}.`);

            await loadSetups();
            await openDetail(id);

        } catch (error) {
            showMessage(error.message);

            buttons.forEach(button => {
                button.disabled = false;
            });
        }
    }

    function closeDetail() {
        const detail = $("freeSetupDetail");

        if (!detail) return;

        detail.hidden = true;
        detail.innerHTML = "";
        state.selected = null;
    }

    function attachEvents(root) {
        root.addEventListener("change", event => {
            if (event.target.id === "freeSetupSymbol") {
                state.symbol = event.target.value;
                loadSetups();
            }

            if (event.target.id === "freeSetupTimeframe") {
                state.timeframe = event.target.value;
                loadSetups();
            }

            if (event.target.id === "freeSetupStatus") {
                state.status = event.target.value;
                loadSetups();
            }
        });

        root.addEventListener("click", event => {
            const setupButton = event.target.closest(
                "[data-free-setup-id]"
            );
            const setupRow = event.target.closest("[data-free-setup-row]");
            const setupId = setupButton?.dataset.freeSetupId || setupRow?.dataset.freeSetupRow;
            if (setupId) {
                openDetail(setupId);
                return;
            }

                        const transitionButton = event.target.closest(
                "[data-free-transition]"
            );

            if (transitionButton) {
                transitionSelectedSetup(
                    transitionButton.dataset.freeTransition
                );
                return;
            }

            const action = event.target.closest(
                "[data-free-action]"
            );

            if (!action) return;

            if (action.dataset.freeAction === "refresh") {
                loadSetups();
            }

            if (action.dataset.freeAction === "close-detail") {
                closeDetail();
            }
        });
    }

    function install() {
        const page = $("pageContent");

        if (!page || !isFreeSetupsPage()) {
            const old = $(ROOT_ID);
            if (old) old.remove();
            return;
        }

        if ($(ROOT_ID)) return;

        page.appendChild(
            document.createRange().createContextualFragment(
                markup()
            )
        );

        const root = $(ROOT_ID);

        attachEvents(root);
        loadSetups();
    }

    function start() {
        const page = $("pageContent");
        if (!page) return;

        const observer = new MutationObserver(install);

        observer.observe(page, {
            childList: true,
            subtree: true,
            characterData: true
        });

        install();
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
