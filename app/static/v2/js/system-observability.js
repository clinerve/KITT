
(() => {
    "use strict";

    const content = document.getElementById("pageContent");

    if (!content || !window.KITTApi) {
        return;
    }

    const escapeHtml = (value) =>
        String(value ?? "").replace(/[&<>"']/g, (char) => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[char]);

    const statusLabel = (status) => {
        const labels = {
            healthy: "Healthy",
            warning: "Warning",
            failed: "Failed",
            not_configured: "Not configured",
            operational: "Operational",
            operational_with_warnings: "Operational with warnings",
            degraded: "Degraded"
        };

        return labels[status] || "Unknown";
    };

    const statusClass = (status) => {
        if (status === "healthy" || status === "operational") {
            return "healthy";
        }

        if (
            status === "failed" ||
            status === "degraded"
        ) {
            return "failed";
        }

        return "warning";
    };

    const formatDate = (value) => {
        if (!value) return "Timestamp unavailable";

        const date = new Date(value);

        if (Number.isNaN(date.getTime())) {
            return "Timestamp unavailable";
        }

        return date.toLocaleString();
    };

    function ensurePanel() {
        if (document.getElementById("kittObservabilityPanel")) {
            return;
        }

        const overviewGrid = content.querySelector(".grid.grid-2");

        if (!overviewGrid) return;

        const panel = document.createElement("section");

        panel.id = "kittObservabilityPanel";
        panel.className = "observability-panel";

        panel.innerHTML = `
            <div class="card">
                <div class="card-header">
                    <div>
                        <div class="eyebrow">SYSTEM DIAGNOSTICS</div>
                        <h3>Runtime health</h3>
                        <p class="card-subtitle">
                            Backend-reported component readiness
                        </p>
                    </div>

                    <button
                        type="button"
                        class="btn"
                        id="refreshRuntimeHealth"
                    >
                        Refresh
                    </button>
                </div>

                <div id="runtimeSummary" class="runtime-summary">
                    <div class="runtime-loading">
                        Checking KITT services...
                    </div>
                </div>

                <div
                    id="runtimeComponents"
                    class="runtime-components"
                ></div>

                <div
                    id="runtimeCheckedAt"
                    class="runtime-timestamp"
                ></div>
            </div>

            <div class="card">
                <div class="card-header">
                    <div>
                        <div class="eyebrow">AUDIT TRAIL</div>
                        <h3>Recent system activity</h3>
                        <p class="card-subtitle">
                            Recorded events from KITT services
                        </p>
                    </div>
                </div>

                <div id="runtimeActivity">
                    <div class="runtime-loading">
                        Loading activity records...
                    </div>
                </div>
            </div>
        `;

        overviewGrid.insertAdjacentElement("afterend", panel);

        panel.addEventListener("click", (event) => {
            if (
                event.target.closest("#refreshRuntimeHealth")
            ) {
                load();
            }
        });

        load();
    }

    function renderRuntime(report) {
        const summary = document.getElementById("runtimeSummary");
        const components = document.getElementById("runtimeComponents");
        const checkedAt = document.getElementById("runtimeCheckedAt");

        if (!summary || !components || !checkedAt) return;

        const totals = report.summary || {};

        const overall = report.status || "unknown";

        summary.innerHTML = `
            <div class="runtime-overall">
                <span class="runtime-status-dot ${statusClass(overall)}"></span>
                <div>
                    <strong>${escapeHtml(statusLabel(overall))}</strong>
                    <small>
                        ${Number(totals.healthy || 0)} healthy /
                        ${Number(totals.total_components || 0)} components
                    </small>
                </div>
            </div>

            <div class="runtime-counts">
                <div>
                    <strong>${Number(totals.healthy || 0)}</strong>
                    <small>Healthy</small>
                </div>
                <div>
                    <strong>${Number(totals.warning || 0)}</strong>
                    <small>Warnings</small>
                </div>
                <div>
                    <strong>${Number(totals.failed || 0)}</strong>
                    <small>Failed</small>
                </div>
                <div>
                    <strong>${Number(totals.not_configured || 0)}</strong>
                    <small>Not configured</small>
                </div>
            </div>
        `;

        const modules = report.modules || {};

        components.innerHTML = Object.entries(modules).map(
            ([name, module]) => {
                const status = module.status || "unknown";

                return `
                    <div class="runtime-component">
                        <div>
                            <strong>${escapeHtml(
                                name.replaceAll("_", " ")
                            )}</strong>
                            <small>${escapeHtml(
                                statusLabel(status)
                            )}</small>
                        </div>

                        <span class="runtime-badge ${statusClass(status)}">
                            ${escapeHtml(statusLabel(status))}
                        </span>
                    </div>
                `;
            }
        ).join("");

        checkedAt.textContent =
            `Last checked: ${formatDate(report.checked_at)}`;

        const sidebarStatus = document.getElementById("systemStatus");

        if (sidebarStatus) {
            sidebarStatus.textContent = statusLabel(overall);
        }
    }

    function renderActivity(data) {
        const container = document.getElementById("runtimeActivity");

        if (!container) return;

        const records = Array.isArray(data.activity)
            ? data.activity
            : Array.isArray(data.items)
                ? data.items
                : [];

        const items = records.slice(0, 8);

        if (!items.length) {
            container.innerHTML = `
                <div class="runtime-empty">
                    No activity records have been recorded yet.
                </div>
            `;
            return;
        }

        container.innerHTML = `
            <div class="runtime-activity-list">
                ${items.map((item) => `
                    <article class="runtime-activity-item">
                        <div class="runtime-activity-top">
                            <strong>
                                ${escapeHtml(item.event || "System event")}
                            </strong>

                            <span class="runtime-badge ${
                                statusClass(
                                    item.severity === "ERROR"
                                        ? "failed"
                                        : item.severity === "SUCCESS"
                                            ? "healthy"
                                            : "warning"
                                )
                            }">
                                ${escapeHtml(item.severity || "INFO")}
                            </span>
                        </div>

                        <p>${escapeHtml(item.message || "")}</p>

                        <div class="runtime-activity-meta">
                            ${escapeHtml(item.category || "SYSTEM")}
                            ${item.symbol
                                ? ` · ${escapeHtml(item.symbol)}`
                                : ""}
                            ${item.timeframe
                                ? ` · ${escapeHtml(item.timeframe)}`
                                : ""}
                        </div>

                        <time>${escapeHtml(
                            formatDate(item.created_at)
                        )}</time>
                    </article>
                `).join("")}
            </div>
        `;
    }

    async function load() {
        const summary = document.getElementById("runtimeSummary");
        const activity = document.getElementById("runtimeActivity");

        if (!summary || !activity) return;

        const button = document.getElementById("refreshRuntimeHealth");

        if (button) {
            button.disabled = true;
            button.textContent = "Checking...";
        }

        const results = await Promise.allSettled([
            window.KITTApi.getRuntimeHealth(),
            window.KITTApi.getActivity({ limit: 8 })
        ]);

        if (results[0].status === "fulfilled") {
            renderRuntime(results[0].value);
        } else {
            summary.textContent =
                "Runtime health could not be retrieved.";

            const components = document.getElementById(
                "runtimeComponents"
            );

            if (components) {
                components.textContent =
                    String(results[0].reason?.message || "Request failed");
            }
        }

        if (results[1].status === "fulfilled") {
            renderActivity(results[1].value);
        } else {
            activity.textContent =
                "Activity records are temporarily unavailable.";
        }

        if (button) {
            button.disabled = false;
            button.textContent = "Refresh";
        }
    }

    const observer = new MutationObserver(() => {
        if (content.querySelector(".grid.grid-2")) {
            ensurePanel();
        }
    });

    observer.observe(content, {
        childList: true,
        subtree: true
    });

    ensurePanel();

    window.KITTObservability = {
        load
    };
})();
