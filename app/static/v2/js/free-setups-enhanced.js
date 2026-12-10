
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
        const parsed = Number(value);
        return Number.isFinite(parsed)
            ? parsed.toFixed(5)
            : "—";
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

                <div
                    id="freeSetupList"
                    class="kitt-free-setup-list"
                >
                    Loading research setups...
                </div>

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

    function setupCard(item) {
        const id = item.id || item.setup_id;
        const direction = String(
            item.direction || "WAIT"
        ).toUpperCase();

        const score = Number(item.score);

        return `
            <article class="kitt-free-setup-card">
                <div class="kitt-free-setup-card-top">
                    <div>
                        <strong>
                            ${escapeHTML(item.symbol)}
                        </strong>
                        <span>
                            ${escapeHTML(item.timeframe)}
                        </span>
                    </div>

                    <span class="kitt-free-setup-status"
                        data-status="${escapeHTML(item.status)}">
                        ${escapeHTML(item.status)}
                    </span>
                </div>

                <div class="kitt-free-setup-direction"
                    data-direction="${escapeHTML(direction)}">
                    ${escapeHTML(direction)}
                </div>

                <div class="kitt-free-setup-card-stats">
                    <div>
                        <span>Rule score</span>
                        <strong>
                            ${Number.isFinite(score)
                                ? `${score}/100`
                                : "—"}
                        </strong>
                    </div>

                    <div>
                        <span>Entry reference</span>
                        <strong>
                            ${number(item.entry_price)}
                        </strong>
                    </div>

                    <div>
                        <span>Strategy</span>
                        <strong>
                            ${escapeHTML(item.strategy_version || "—")}
                        </strong>
                    </div>
                </div>

                <button
                    type="button"
                    data-free-setup-id="${escapeHTML(id)}"
                >
                    Inspect full setup
                </button>
            </article>
        `;
    }

        function detailMarkup(item, events = []) {
        const reasoning = Array.isArray(item.reasoning)
            ? item.reasoning
            : [];

        const levels = [
            ["Entry reference", item.entry_price],
            ["Stop reference", item.stop_loss],
            ["Target 1", item.target_1],
            ["Target 2", item.target_2],
            ["Target 3", item.target_3],
            ["Risk/reward 1", item.risk_reward_1],
            ["Risk/reward 2", item.risk_reward_2],
            ["Risk/reward 3", item.risk_reward_3],
            ["ATR", item.atr],
            ["RSI", item.rsi],
            ["EMA fast", item.ema_fast],
            ["EMA slow", item.ema_slow]
        ];

        const currentStatus = String(item.status || "").toUpperCase();

        const transitions = {
            PENDING: ["ACTIVE", "INVALIDATED", "EXPIRED"],
            ACTIVE: ["COMPLETED", "INVALIDATED", "EXPIRED"],
            WAIT: ["INVALIDATED", "EXPIRED"]
        };

        const allowed = transitions[currentStatus] || [];

        const statusActions = allowed.length ? `
            <div class="kitt-free-detail-section">
                <h4>Research lifecycle controls</h4>
                <p>
                    These actions update the research record only.
                    They do not open or manage a position.
                </p>

                <label class="kitt-free-transition-reason">
                    Transition reason
                    <input
                        id="freeSetupTransitionReason"
                        type="text"
                        maxlength="500"
                        placeholder="Enter a clear reason for this change"
                    >
                </label>

                <div class="kitt-free-transition-actions">
                    ${allowed.map(status => `
                        <button
                            type="button"
                            data-free-transition="${status}"
                        >
                            ${status === "ACTIVE"
                                ? "Mark research active"
                                : status === "COMPLETED"
                                ? "Mark completed"
                                : status === "INVALIDATED"
                                ? "Invalidate setup"
                                : "Expire setup"}
                        </button>
                    `).join("")}
                </div>
            </div>
        ` : `
            <div class="kitt-free-detail-section">
                <h4>Research lifecycle</h4>
                <p>
                    This record is terminal or has no available
                    status transitions.
                </p>
            </div>
        `;

        const eventMarkup = events.length ? `
            <ol class="kitt-free-event-list">
                ${events.map(event => `
                    <li>
                        <div>
                            <strong>
                                ${escapeHTML(event.previous_status || "CREATED")}
                                → ${escapeHTML(event.new_status)}
                            </strong>
                            <time>${escapeHTML(event.created_at)}</time>
                        </div>
                        <p>${escapeHTML(event.reason || "No reason recorded.")}</p>
                    </li>
                `).join("")}
            </ol>
        ` : `
            <p>No lifecycle events have been recorded.</p>
        `;

        return `
            <div class="kitt-free-detail-heading">
                <div>
                    <span class="kitt-zone-eyebrow">
                        SETUP INSPECTION
                    </span>
                    <h3>
                        ${escapeHTML(item.symbol)}
                        · ${escapeHTML(item.timeframe)}
                        · ${escapeHTML(item.direction)}
                    </h3>
                    <span class="kitt-free-setup-status"
                        data-status="${escapeHTML(currentStatus)}">
                        ${escapeHTML(currentStatus)}
                    </span>
                </div>

                <button
                    type="button"
                    data-free-action="close-detail"
                >
                    Close details
                </button>
            </div>

            <div class="kitt-free-detail-grid">
                ${levels.map(([label, value]) => `
                    <article>
                        <span>${escapeHTML(label)}</span>
                        <strong>
                            ${
                                value == null
                                ? "—"
                                : escapeHTML(
                                    typeof value === "number"
                                        ? number(value)
                                        : value
                                )
                            }
                        </strong>
                    </article>
                `).join("")}
            </div>

            <div class="kitt-free-detail-section">
                <h4>Research reasoning</h4>
                ${
                    reasoning.length
                    ? `
                        <ul>
                            ${reasoning.map(reason => `
                                <li>${escapeHTML(reason)}</li>
                            `).join("")}
                        </ul>
                    `
                    : "<p>No reasoning records were supplied.</p>"
                }
            </div>

            <div class="kitt-free-detail-section">
                <h4>Invalidation conditions</h4>
                <p>
                    ${escapeHTML(
                        item.invalidation ||
                        "No invalidation description recorded."
                    )}
                </p>
            </div>

            ${statusActions}

            <div class="kitt-free-detail-section">
                <h4>Lifecycle event history</h4>
                ${eventMarkup}
            </div>

            <div class="kitt-free-detail-section">
                <h4>Research provenance</h4>
                <dl>
                    <dt>Strategy</dt>
                    <dd>${escapeHTML(item.strategy_name || "—")}</dd>

                    <dt>Version</dt>
                    <dd>${escapeHTML(item.strategy_version || "—")}</dd>

                    <dt>Data source</dt>
                    <dd>${escapeHTML(item.source || "Unknown")}</dd>

                    <dt>Source candle time</dt>
                    <dd>${escapeHTML(item.candle_timestamp || "—")}</dd>

                    <dt>Created</dt>
                    <dd>${escapeHTML(item.created_at || "—")}</dd>

                    <dt>Expires</dt>
                    <dd>${escapeHTML(item.expires_at || "—")}</dd>

                    <dt>Record ID</dt>
                    <dd>${escapeHTML(item.id || item.setup_id || "—")}</dd>
                </dl>
            </div>

            <p class="kitt-free-setup-disclaimer">
                This is a historical research record with hypothetical
                price references. The score is rule alignment, not a
                probability of success. It is not an instruction to trade.
            </p>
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

            if (list) {
                list.innerHTML = state.setups.length
                    ? state.setups.map(setupCard).join("")
                    : '<div class="kitt-free-setup-empty">No research setups match these filters.</div>';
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
            const [setupResult, eventResult] = await Promise.all([
                window.KITTApi.getResearchSetup(id, {
                    noCache: true
                }),
                window.KITTApi.getResearchSetupEvents(id, {
                    noCache: true
                })
            ]);

            state.selected = setupResult.setup;

            detail.innerHTML = detailMarkup(
                state.selected,
                eventResult.events || []
            );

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

            if (setupButton) {
                openDetail(setupButton.dataset.freeSetupId);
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
