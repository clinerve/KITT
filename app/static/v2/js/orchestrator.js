
(() => {
    "use strict";

    const ROOT = "kittOrchestrator";
    let observer = null;
    let running = false;

    const esc = value =>
        String(value ?? "").replace(/[&<>"']/g, char => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#039;"
        })[char]);

    async function api(url, options = {}) {
        const response = await fetch(url, {
            headers: {
                "Accept": "application/json",
                "Content-Type": "application/json"
            },
            cache: "no-store",
            ...options
        });

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            throw new Error(
                data.detail || `Request failed: ${response.status}`
            );
        }

        return data;
    }

    function message(text, kind = "info") {
        return `
            <div class="ko-message ko-${esc(kind)}">
                ${esc(text)}
            </div>
        `;
    }

    function markup() {
        return `
            <section class="ko-shell" id="${ROOT}">

                <header class="ko-header">
                    <div>
                        <h2>KITT Intelligence Engine</h2>
                        <p>
                            Coordinated market research and
                            auditable analysis history
                        </p>
                    </div>

                    <span class="ko-tag">RESEARCH MODE</span>
                </header>

                <div class="ko-controls">
                    <label>
                        Instrument
                        <select id="koSymbol">
                            <option>EURUSD</option>
                            <option>XAUUSD</option>
                        </select>
                    </label>

                    <label>
                        Primary timeframe
                        <select id="koTimeframe">
                            <option>H1</option>
                            <option>H4</option>
                            <option>M15</option>
                            <option>M30</option>
                            <option>M5</option>
                            <option>M1</option>
                            <option>D1</option>
                            <option>W1</option>
                        </select>
                    </label>

                    <label>
                        Candle limit
                        <select id="koLimit">
                            <option value="100">100</option>
                            <option value="300" selected>300</option>
                            <option value="500">500</option>
                            <option value="1000">1,000</option>
                            <option value="2000">2,000</option>
                        </select>
                    </label>

                    <button id="koRun" type="button">
                        Run research cycle
                    </button>
                </div>

                <div id="koResult">
                    ${message("No research cycle has been started yet.")}
                </div>

                <section class="ko-history">
                    <div class="ko-history-head">
                        <h3>Recent research runs</h3>
                        <button id="koRefresh" type="button">
                            Refresh history
                        </button>
                    </div>

                    <div id="koHistory">
                        ${message("History has not been loaded.")}
                    </div>
                </section>

                <section class="ko-detail-section">
                    <div class="ko-history-head">
                        <h3>Research run inspection</h3>
                        <button id="koCloseDetail"
                                type="button"
                                hidden>
                            Close report
                        </button>
                    </div>

                    <div id="koDetail">
                        ${message("Select a saved research run to inspect its report.")}
                    </div>
                </section>

                <section class="ko-runtime">
                    <div class="ko-history-head">
                        <h3>Runtime status</h3>
                        <button id="koRuntimeRefresh" type="button">
                            Check runtime
                        </button>
                    </div>

                    <div id="koRuntime">
                        ${message("Runtime status not checked.")}
                    </div>
                </section>

                <p class="ko-policy">
                    Research-only environment. No broker orders
                    or automatic real-account position opening.
                </p>

            </section>
        `;
    }

    const HIDDEN_DETAIL_KEY = /checkpoint|checksum|fingerprint|payload|trace|raw|secret|token|password|credential|stack|schema|sequence|internal|private|debug|worker_id/i;

    function readableLabel(key) {
        return String(key)
            .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
            .replace(/[_-]+/g, " ")
            .replace(/\\b\\w/g, char => char.toUpperCase());
    }

    function readableValue(value) {
        if (value === null || value === undefined || value === "") return "Not reported";
        if (typeof value === "boolean") return value ? "Yes" : "No";
        if (typeof value === "number") return Number.isFinite(value) ? String(value) : "Not reported";
        if (typeof value === "string") return value;
        if (Array.isArray(value)) {
            const simple = value.filter(item => ["string", "number", "boolean"].includes(typeof item));
            if (simple.length) return simple.slice(0, 8).join(", ") + (simple.length > 8 ? "…" : "");
            return value.length ? value.length + " recorded item(s)" : "None";
        }
        if (typeof value === "object") {
            const count = Object.keys(value).filter(key => !HIDDEN_DETAIL_KEY.test(key)).length;
            return count ? count + " additional detail(s)" : "Details available";
        }
        return String(value);
    }

    function renderReadableDetails(item) {
        if (!item || typeof item !== "object" || Array.isArray(item)) {
            return '<p class="ko-detail-empty">' + esc(readableValue(item)) + '</p>';
        }

        const rows = Object.entries(item)
            .filter(([key, value]) =>
                !HIDDEN_DETAIL_KEY.test(key) &&
                key.toLowerCase() !== "status" &&
                value !== undefined &&
                value !== null &&
                typeof value !== "function"
            )
            .slice(0, 14)
            .map(([key, value]) => `
                <div class="ko-detail-row">
                    <span>${esc(readableLabel(key))}</span>
                    <strong>${esc(readableValue(value))}</strong>
                </div>
            `).join("");

        return rows
            ? '<div class="ko-readable-details">' + rows + '</div>'
            : '<p class="ko-detail-empty">No additional user-facing details were reported.</p>';
    }

    function renderRun(data) {
        const modules = data.modules || {};

        const cards = Object.entries(modules).map(([name, item]) => {
            const status = item?.status || "reported";
            return `
                <details class="ko-module">
                    <summary>
                        <strong>${esc(readableLabel(name))}</strong>
                        <span class="ko-status">${esc(readableLabel(status))}</span>
                    </summary>
                    ${renderReadableDetails(item)}
                </details>
            `;
        }).join("");

        return `
            <div class="ko-run-summary">
                <div><small>Overall status</small><strong>${esc(readableLabel(data.status || "unknown"))}</strong></div>
                <div><small>Instrument</small><strong>${esc(data.symbol || "—")}</strong></div>
                <div><small>Timeframe</small><strong>${esc(data.timeframe || "—")}</strong></div>
                <div><small>Duration</small><strong>${esc(data.duration_ms ?? "—")} ms</strong></div>
                <div><small>Modules</small><strong>${Object.keys(modules).length}</strong></div>
                <div><small>Errors</small><strong>${(data.errors || []).length}</strong></div>
            </div>
            <p class="ko-run-id">Run ID: <code>${esc(data.run_id || "Not supplied")}</code></p>
            <div class="ko-modules">${cards || message("No module details were returned.")}</div>
            ${
                data.errors?.length
                ? `<div class="ko-errors"><strong>Warnings and errors</strong><ul>${data.errors.map(error => `<li>${esc(typeof error === "object" ? readableValue(error) : error)}</li>`).join("")}</ul></div>`
                : ""
            }
            <p class="ko-policy">Internal checkpoints and diagnostic payloads are retained by the backend but are not displayed in this report.</p>
        `;
    }

    async function runCycle() {
        const target = document.getElementById("koResult");
        const button = document.getElementById("koRun");

        if (!target || running) return;

        running = true;
        button.disabled = true;
        button.textContent = "Research running...";

        target.innerHTML = message(
            "KITT is processing the selected research modules..."
        );

        const payload = {
            symbol: document.getElementById("koSymbol").value,
            timeframe: document.getElementById("koTimeframe").value,
            limit: Number(
                document.getElementById("koLimit").value
            )
        };

        try {
            const data = await api(
                "/orchestrator-api/run",
                {
                    method: "POST",
                    body: JSON.stringify(payload)
                }
            );

            target.innerHTML = renderRun(data);

            await loadHistory();
            await loadRuntime();

        } catch (error) {
            target.innerHTML = message(error.message, "error");

        } finally {
            running = false;
            button.disabled = false;
            button.textContent = "Run research cycle";
        }
    }

    function renderHistory(items) {
        if (!items.length) {
            return message("No research runs recorded yet.");
        }

        return `
            <div class="ko-table-wrap">
                <table class="ko-table">
                    <thead>
                        <tr>
                            <th>Instrument</th>
                            <th>Timeframe</th>
                            <th>Status</th>
                            <th>Started</th>
                            <th>Duration</th>
                            <th>Report</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${items.map(item => `
                            <tr>
                                <td>${esc(item.symbol)}</td>
                                <td>${esc(item.timeframe)}</td>
                                <td>${esc(item.status)}</td>
                                <td>${esc(item.started_at)}</td>
                                <td>${esc(item.duration_ms ?? "—")} ms</td>
                                <td>
                                    <button
                                        type="button"
                                        data-open-run="${esc(item.run_id)}"
                                    >
                                        Inspect
                                    </button>
                                </td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        `;
    }

    async function loadHistory() {
        const target = document.getElementById("koHistory");

        if (!target) return;

        target.innerHTML = message("Loading research history...");

        try {
            const data = await api(
                "/orchestrator-api/runs?limit=30"
            );

            target.innerHTML = renderHistory(
                data.items || []
            );

        } catch (error) {
            target.innerHTML = message(error.message, "error");
        }
    }

    async function loadRunDetail(runId) {
        const target = document.getElementById("koDetail");
        const closeButton = document.getElementById("koCloseDetail");

        if (!target || !runId) return;

        target.innerHTML = message("Retrieving saved research report...");

        if (closeButton) closeButton.hidden = false;

        try {
            const data = await api(
                `/orchestrator-api/runs/${encodeURIComponent(runId)}`
            );

            const report = data.report || data;

            target.innerHTML = renderRun({
                ...report,
                run_id: data.run_id || report.run_id,
                status: data.status || report.status,
                symbol: data.symbol || report.symbol,
                timeframe: data.timeframe || report.timeframe,
                duration_ms: data.duration_ms ?? report.duration_ms,
                errors: data.errors || report.errors || []
            });

            target.scrollIntoView({
                behavior: "smooth",
                block: "start"
            });

        } catch (error) {
            target.innerHTML = message(error.message, "error");
        }
    }

    async function loadRuntime() {
        const target = document.getElementById("koRuntime");

        if (!target) return;

        target.innerHTML = message(
            "Checking runtime dependencies..."
        );

        try {
            const data = await api("/runtime-api/health");

            const modules = Object.entries(
                data.modules || {}
            );

            target.innerHTML = `
                <div class="ko-run-summary">
                    <div>
                        <small>System</small>
                        <strong>${esc(data.system)}</strong>
                    </div>

                    <div>
                        <small>Status</small>
                        <strong>${esc(data.status)}</strong>
                    </div>

                    <div>
                        <small>Uptime</small>
                        <strong>
                            ${esc(data.runtime_seconds)} seconds
                        </strong>
                    </div>
                </div>

                <div class="ko-modules">
                    ${modules.map(([name, item]) => `
                        <details class="ko-module">
                            <summary>
                                <strong>${esc(name)}</strong>
                                <span class="ko-status">
                                    ${esc(item.status)}
                                </span>
                            </summary>
                            ${renderReadableDetails(item)}
                        </details>
                    `).join("")}
                </div>

                <p class="ko-policy">
                    Last checked:
                    ${esc(data.checked_at || "Unavailable")}
                </p>
            `;

        } catch (error) {
            target.innerHTML = message(error.message, "error");
        }
    }

    function bind(root) {
        if (!root || root.dataset.bound === "true") return;

        root.dataset.bound = "true";

        root.querySelector("#koRun")
            ?.addEventListener("click", runCycle);

        root.querySelector("#koRefresh")
            ?.addEventListener("click", loadHistory);

        root.querySelector("#koRuntimeRefresh")
            ?.addEventListener("click", loadRuntime);

        root.querySelector("#koCloseDetail")
            ?.addEventListener("click", () => {
                const target = root.querySelector("#koDetail");

                target.innerHTML = message(
                    "Select a saved research run to inspect its report."
                );

                root.querySelector("#koCloseDetail").hidden = true;
            });

        root.addEventListener("click", event => {
            const button = event.target.closest("[data-open-run]");

            if (button) {
                loadRunDetail(button.dataset.openRun);
            }
        });

        loadHistory();
        loadRuntime();
    }

    function install() {
        const page = document.getElementById("pageContent");

        if (!page) return;

        if (!page.innerText.toLowerCase().includes("overview")) {
            const old = document.getElementById(ROOT);

            if (old) old.remove();

            return;
        }

        if (document.getElementById(ROOT)) return;

        page.insertAdjacentHTML("beforeend", markup());

        bind(document.getElementById(ROOT));
    }

    function start() {
        install();

        const page = document.getElementById("pageContent");

        if (!page || observer) return;

        observer = new MutationObserver(install);

        observer.observe(page, {
            childList: true,
            subtree: true,
            characterData: true
        });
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
