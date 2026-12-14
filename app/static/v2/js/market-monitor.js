
(() => {
    "use strict";

    const ROOT_ID = "kitt-market-data-console";
    const PAGE_ID = "pageContent";

    const state = {
        symbol: "EURUSD",
        timeframe: "H1",
        limit: 300,
        candles: [],
        snapshot: null,
        bridgeMarket: null,
        loading: false,
        detailsOpen: false,
        lastRequest: 0,
        observer: null,
        liveTimer: null,
        liveActive: false,
        scanning: false,
        lastScannedCandle: null,
        pendingRefresh: null
    };

    const $ = id => document.getElementById(id);

    function escapeHTML(value) {
        return String(value ?? "").replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#039;"
        })[character]);
    }

    function price(value) {
        const number = Number(value);

        if (!Number.isFinite(number)) return "Unavailable";

        return number.toFixed(
            state.symbol === "XAUUSD" ? 2 : 5
        );
    }

    function date(value) {
        if (!value) return "Unavailable";

        const parsed = new Date(value);

        return Number.isNaN(parsed.getTime())
            ? "Unavailable"
            : parsed.toLocaleString();
    }

    function age(value) {
        if (value == null) return "Unavailable";

        const seconds = Math.max(0, Number(value));

        if (seconds < 60) return `${Math.round(seconds)} seconds`;
        if (seconds < 3600) return `${Math.floor(seconds / 60)} minutes`;

        return `${(seconds / 3600).toFixed(1)} hours`;
    }

    function validCandle(raw) {
        const candle = {
            timestamp: raw.timestamp ?? raw.time ?? null,
            open: Number(raw.open),
            high: Number(raw.high),
            low: Number(raw.low),
            close: Number(raw.close),
            volume: Number(raw.volume ?? 0),
            source: raw.source ?? "unknown"
        };

        const values = [
            candle.open,
            candle.high,
            candle.low,
            candle.close
        ];

        if (!values.every(Number.isFinite)) return null;

        if (
            candle.high < candle.low ||
            candle.high < Math.max(candle.open, candle.close) ||
            candle.low > Math.min(candle.open, candle.close)
        ) {
            return null;
        }

        return candle;
    }

    function isMonitorPage() {
        const page = $(PAGE_ID);

        return Boolean(
            page &&
            /market monitor/i.test(page.innerText || "")
        );
    }

    function createMarkup() {
        return `
            <section class="kitt-market-workspace" id="${ROOT_ID}">

                <div class="kitt-market-heading">
                    <div>
                        <div class="kitt-market-eyebrow">
                            KITT MARKET INTELLIGENCE
                        </div>

                        <h2>Market Monitor</h2>

                        <p>
                            Inspect verified stored candle data,
                            feed freshness and market conditions.
                        </p>
                    </div>

                    <span id="kittMarketFeedBadge"
                          class="kitt-market-badge">
                        Checking data
                    </span>
                </div>

                <div class="kitt-market-controls">
                    <label>
                        Instrument

                        <select id="kittMarketSymbol">
                            <option value="EURUSD">EURUSD</option>
                            <option value="XAUUSD">XAUUSD</option>
                        </select>
                    </label>

                    <label>
                        Timeframe

                        <select id="kittMarketTimeframe">
                            ${[
                                "M1", "M5", "M15", "M30",
                                "H1", "H4", "D1", "W1"
                            ].map(value =>
                                `<option value="${value}">${value}</option>`
                            ).join("")}
                        </select>
                    </label>

                    <label>
                        Candles

                        <select id="kittMarketLimit">
                            <option value="100">100</option>
                            <option value="300">300</option>
                            <option value="500">500</option>
                            <option value="1000">1000</option>
                        </select>
                    </label>

                    <button id="kittMarketRefresh" type="button">
                        Refresh
                    </button>
                    <button id="kittMarketLiveStart" type="button">
                        Start Live Monitor
                    </button>
                    <button id="kittMarketLiveStop" type="button" disabled>
                        Stop
                    </button>
                    <button id="kittMarketScan" type="button">
                        Scan Setups
                    </button>
                </div>

                <div class="kitt-market-notice" id="kittMarketLiveStatus">
                    Starting the read-only market monitor…
                </div>

                <div class="kitt-market-chart-card" id="kittBridgeQuotePanel">
                    <div class="kitt-market-chart-heading">
                        <div>
                            <h3>Authenticated MT5 live quote</h3>
                            <span id="kittBridgeQuoteSource">Waiting for bridge telemetry</span>
                        </div>
                        <span id="kittBridgeQuoteState">Not connected</span>
                    </div>
                    <div class="kitt-market-metrics">
                        <article><span>Bid</span><strong id="kittBridgeBid">—</strong></article>
                        <article><span>Ask</span><strong id="kittBridgeAsk">—</strong></article>
                        <article><span>Spread</span><strong id="kittBridgeSpread">—</strong></article>
                        <article><span>Quote age</span><strong id="kittBridgeQuoteAge">—</strong></article>
                    </div>
                    <p class="kitt-market-detail-note" id="kittBridgeQuoteNote">
                        Live bid/ask values are read directly from the authenticated MT5 heartbeat. They are separate from stored chart candles.
                    </p>
                </div>

                <div class="kitt-market-chart-card" id="kittMarketResearchPanel">
                    <div class="kitt-market-chart-heading">
                        <div>
                            <h3>Market Intelligence Scan</h3>
                            <span id="kittMarketResearchSummary">No research scan has been run.</span>
                        </div>
                        <span id="kittMarketResearchState">Not scanned</span>
                    </div>
                    <div class="kitt-market-source-grid">
                        <article><span>Research cycle</span><strong id="kittMarketCycle">—</strong></article>
                        <article><span>Context agreement</span><strong id="kittMarketAgreement">—</strong></article>
                        <article><span>Evidence score</span><strong id="kittMarketEvidence">—</strong></article>
                        <article><span>Market structure</span><strong id="kittMarketStructure">—</strong></article>
                        <article><span>Market regime</span><strong id="kittMarketRegime">—</strong></article>
                        <article><span>RSI (14)</span><strong id="kittMarketRSI">—</strong></article>
                        <article><span>EMA trend</span><strong id="kittMarketEMA">—</strong></article>
                        <article><span>Nearest support</span><strong id="kittMarketSupport">—</strong></article>
                        <article><span>Nearest resistance</span><strong id="kittMarketResistance">—</strong></article>
                        <article><span>Recent sweep patterns</span><strong id="kittMarketSweeps">—</strong></article>
                        <article><span>Setup candidate</span><strong id="kittMarketSetup">—</strong></article>
                        <article><span>Context qualification</span><strong id="kittMarketQualification">—</strong></article>
                    </div>
                    <p class="kitt-market-detail-note" id="kittMarketResearchNote">
                        KITT will only scan when the provider check and latest candle are fresh and valid.
                        Results are research candidates, not trade instructions.
                    </p>
                </div>

                <div class="kitt-market-notice" id="kittMarketNotice">
                    Historical candle data is not the same as a
                    verified live quote feed.
                </div>

                <div class="kitt-market-metrics">
                    <article>
                        <span>Latest close</span>
                        <strong id="kittMarketClose">—</strong>
                    </article>

                    <article>
                        <span>Latest high</span>
                        <strong id="kittMarketHigh">—</strong>
                    </article>

                    <article>
                        <span>Latest low</span>
                        <strong id="kittMarketLow">—</strong>
                    </article>

                    <article>
                        <span>Candles</span>
                        <strong id="kittMarketCount">0</strong>
                    </article>
                </div>

                <div class="kitt-market-chart-card">
                    <div class="kitt-market-chart-heading">
                        <div>
                            <h3 id="kittMarketChartTitle">
                                EURUSD · H1
                            </h3>

                            <span id="kittMarketChartSubtitle">
                                Waiting for data
                            </span>
                        </div>

                        <span id="kittMarketUpdated">
                            Not updated
                        </span>
                    </div>

                    <div class="kitt-market-canvas-wrap">
                        <canvas id="kittMarketCanvas"></canvas>

                        <div id="kittMarketEmpty"
                             class="kitt-market-empty">
                            No valid candle data available.
                        </div>
                    </div>
                </div>

                <div class="kitt-market-source-grid">
                    <article>
    <span>Provider check age</span>
    <strong id="kittMarketProviderAge">
        Unavailable
    </strong>
</article>

                    <article>
                        <span>Snapshot status</span>
                        <strong id="kittMarketSnapshotStatus">
                            Not checked
                        </strong>
                    </article>

                    <article>
                        <span>Provider status</span>
                        <strong id="kittMarketProviderStatus">
                            Not checked
                        </strong>
                    </article>

                    <article>
                        <span>Latest candle age</span>
                        <strong id="kittMarketAge">
                            Unavailable
                        </strong>
                    </article>
                </div>

                <div class="kitt-market-details-toggle">
                    <button id="kittMarketDetailsButton" type="button">
                        Show quote and feed details
                    </button>
                </div>

                <div id="kittMarketDetails" hidden>
                    <div class="kitt-market-details-grid">
                        <article>
                            <span>Bid</span>
                            <strong id="kittMarketBid">Unavailable</strong>
                        </article>

                        <article>
                            <span>Ask</span>
                            <strong id="kittMarketAsk">Unavailable</strong>
                        </article>

                        <article>
                            <span>Spread</span>
                            <strong id="kittMarketSpread">Unavailable</strong>
                        </article>

                        <article>
                            <span>Tick volume</span>
                            <strong id="kittMarketTickVolume">Unavailable</strong>
                        </article>

                        <article>
                            <span>Provider</span>
                            <strong id="kittMarketProvider">Unavailable</strong>
                        </article>

                        <article>
                            <span>Provider checked</span>
                            <strong id="kittMarketProviderTime">
                                Unavailable
                            </strong>
                        </article>

                        <article>
                            <span>Last candle timestamp</span>
                            <strong id="kittMarketCandleTime">
                                Unavailable
                            </strong>
                        </article>

                        <article>
                            <span>Order book</span>
                            <strong>Not supplied</strong>
                        </article>
                    </div>

                    <p class="kitt-market-detail-note">
                        Quote-level information is displayed only when
                        a connected provider supplies it. KITT will not
                        calculate or invent bid, ask, spread or order-book
                        values from OHLC candles.
                    </p>
                </div>

                <div id="kittMarketError"
                     class="kitt-market-error"
                     hidden></div>

            </section>
        `;
    }

    function setText(id, value) {
        const element = $(id);

        if (element) {
            element.textContent = String(value ?? "Unavailable");
        }
    }

    function setBadge(label, type = "neutral") {
        const badge = $("kittMarketFeedBadge");

        if (!badge) return;

        badge.textContent = label;
        badge.dataset.state = type;
    }

    function showError(message) {
        const element = $("kittMarketError");

        if (!element) return;

        element.hidden = false;
        element.textContent = message;
    }

    function clearError() {
        const element = $("kittMarketError");

        if (!element) return;

        element.hidden = true;
        element.textContent = "";
    }

    function renderMetrics() {
        const latest = state.candles.at(-1);

        setText("kittMarketCount", state.candles.length);

        if (!latest) {
            setText("kittMarketClose", "—");
            setText("kittMarketHigh", "—");
            setText("kittMarketLow", "—");
            setText("kittMarketSource", "No candle data");
            return;
        }

        setText("kittMarketClose", price(latest.close));
        setText("kittMarketHigh", price(latest.high));
        setText("kittMarketLow", price(latest.low));
        setText("kittMarketSource", latest.source);
    }

    function renderSnapshot() {
        const data = state.snapshot;

        if (!data) {
            setBadge("Snapshot unavailable", "warning");
            return;
        }

        setText(
            "kittMarketSnapshotStatus",
            data.snapshot_status || "unknown"
        );

        setText(
            "kittMarketProviderStatus",
            data.provider_status || "not checked"
        );

        setText(
            "kittMarketAge",
            age(data.latest_candle_age_seconds)
        );

        setText(
    "kittMarketProviderAge",
    age(data.provider_age_seconds)
);

        setText(
            "kittMarketProvider",
            data.provider || "No provider recorded"
        );

        setText(
            "kittMarketProviderTime",
            date(data.provider_checked_at)
        );

        setText(
            "kittMarketCandleTime",
            date(data.latest_candle?.timestamp)
        );

        setText(
            "kittMarketBid",
            data.quote?.bid == null
                ? "Unavailable"
                : price(data.quote.bid)
        );

        setText(
            "kittMarketAsk",
            data.quote?.ask == null
                ? "Unavailable"
                : price(data.quote.ask)
        );

        setText(
            "kittMarketSpread",
            data.quote?.spread_points != null
                ? `${Number(data.quote.spread_points).toFixed(1)} points`
                : data.quote?.spread == null
                    ? "Unavailable"
                    : price(data.quote.spread)
        );

        setText(
            "kittMarketTickVolume",
            data.quote?.tick_volume == null
                ? "Unavailable"
                : String(data.quote.tick_volume)
        );

        const providerHealthy =
            data.provider_status === "healthy";

        const freshCandle =
            data.snapshot_status === "available";

        if (providerHealthy && freshCandle) {
            setBadge("Provider checked · Fresh candles", "success");
        } else if (freshCandle) {
            setBadge("Stored candles available", "neutral");
        } else if (data.snapshot_status === "stale") {
            setBadge("Stored candles are stale", "warning");
        } else {
            setBadge("Market data unavailable", "warning");
        }

        const notice = $("kittMarketNotice");

        if (notice) {
            notice.textContent =
                `Snapshot: ${data.snapshot_status || "unknown"}. ` +
                `Provider: ${data.provider_status || "not checked"}. ` +
                `Source: ${data.data_source || "unknown"}. ` +
                "Fresh candle data does not guarantee live bid/ask quotes.";
        }
    }

    function renderBridgeQuote() {
        const bridge = state.bridgeMarket || {};
        const instrument = (bridge.instruments || []).find(
            item => item.symbol === state.symbol
        );
        const connected = bridge.connected === true;
        const usable = connected && instrument?.quote_usable === true;
        const bid = Number(instrument?.bid);
        const ask = Number(instrument?.ask);
        const point = Number(instrument?.point);
        const quotePresent = Number.isFinite(bid) && Number.isFinite(ask) && bid > 0 && ask >= bid;
        const quoteAge = instrument?.quote_age_seconds;

        setText("kittBridgeQuoteSource",
            instrument?.broker_symbol
                ? `MT5 symbol ${instrument.broker_symbol} · authenticated bridge`
                : "Authenticated MT5 bridge");
        setText("kittBridgeQuoteState",
            usable ? "LIVE · FRESH" : quotePresent ? "LAST REPORTED · NOT FRESH" : connected ? "WAITING FOR SYMBOL QUOTE" : "BRIDGE DISCONNECTED");
        setText("kittBridgeBid", quotePresent ? price(bid) : "Unavailable");
        setText("kittBridgeAsk", quotePresent ? price(ask) : "Unavailable");
        setText("kittBridgeSpread",
            quotePresent && Number.isFinite(point) && point > 0
                ? `${((ask - bid) / point).toFixed(1)} points`
                : quotePresent ? price(ask - bid) : "Unavailable");
        setText("kittBridgeQuoteAge",
            quoteAge == null ? "Unavailable" : age(quoteAge));
        setText("kittBridgeQuoteNote",
            usable
                ? "Fresh bid/ask received from the paired MT5 terminal. This is a live quote, not a completed candle and not an order instruction."
                : quotePresent
                    ? "The last broker quote is shown for diagnostics only. It is stale or the bridge identity is not currently verified; do not use it for a new setup."
                    : connected
                        ? (bridge.instrument_errors?.[state.symbol] || "The bridge is connected, but this symbol has not supplied a usable quote yet.")
                        : "No authenticated MT5 heartbeat is currently available. The panel will populate when the paired terminal reports its next heartbeat.");
    }

    function drawChart() {
        const canvas = $("kittMarketCanvas");
        const empty = $("kittMarketEmpty");

        if (!canvas || !empty) return;

        const context = canvas.getContext("2d");
        const candles = state.candles;

        const width = canvas.clientWidth;
        const height = canvas.clientHeight;
        const ratio = window.devicePixelRatio || 1;

        canvas.width = Math.max(1, Math.floor(width * ratio));
        canvas.height = Math.max(1, Math.floor(height * ratio));

        context.setTransform(ratio, 0, 0, ratio, 0, 0);
        context.clearRect(0, 0, width, height);

        if (!candles.length || width < 10 || height < 10) {
            empty.hidden = false;
            return;
        }

        empty.hidden = true;

        const visibleCount = Math.min(
            candles.length,
            Math.max(20, Math.floor((width - 80) / 7))
        );

        const visible = candles.slice(-visibleCount);

        const prices = visible.flatMap(item => [
            item.high,
            item.low
        ]);

        let minimum = Math.min(...prices);
        let maximum = Math.max(...prices);

        if (minimum === maximum) {
            minimum -= 0.0001;
            maximum += 0.0001;
        }

        const padding = {
            top: 18,
            right: 72,
            bottom: 22,
            left: 12
        };

        const chartWidth = width - padding.left - padding.right;
        const chartHeight = height - padding.top - padding.bottom;

        const margin = (maximum - minimum) * 0.06;

        minimum -= margin;
        maximum += margin;

        const y = value =>
            padding.top +
            ((maximum - value) / (maximum - minimum)) * chartHeight;

        const slot = chartWidth / visible.length;
        const bodyWidth = Math.max(1, Math.min(9, slot * 0.62));

        context.font = "11px Arial";
        context.fillStyle = "#718096";
        context.strokeStyle = "#e7ebf2";
        context.lineWidth = 1;

        for (let index = 0; index <= 4; index++) {
            const lineY = padding.top + chartHeight * index / 4;
            const value = maximum - (maximum - minimum) * index / 4;

            context.beginPath();
            context.moveTo(padding.left, lineY);
            context.lineTo(padding.left + chartWidth, lineY);
            context.stroke();

            context.fillText(
                price(value),
                padding.left + chartWidth + 8,
                lineY + 4
            );
        }

        visible.forEach((candle, index) => {
            const x = padding.left + slot * index + slot / 2;

            const openY = y(candle.open);
            const closeY = y(candle.close);
            const highY = y(candle.high);
            const lowY = y(candle.low);

            const bullish = candle.close >= candle.open;
            const color = bullish ? "#15966b" : "#d94c59";

            context.strokeStyle = color;
            context.fillStyle = color;
            context.lineWidth = 1.2;

            context.beginPath();
            context.moveTo(x, highY);
            context.lineTo(x, lowY);
            context.stroke();

            const top = Math.min(openY, closeY);
            const bodyHeight = Math.max(1, Math.abs(closeY - openY));

            context.fillRect(
                x - bodyWidth / 2,
                top,
                bodyWidth,
                bodyHeight
            );
        });
    }

    function renderResearchScan(result) {
        if (!result) return;
        const stateLabel = result.status || "unknown";
        setText("kittMarketResearchState", stateLabel);
        if (result.status === "blocked") {
            setText("kittMarketResearchSummary", "Scan blocked by feed or integrity checks.");
            setText("kittMarketCycle", "Not run");
            setText("kittMarketAgreement", "Unavailable");
            setText("kittMarketEvidence", "Unavailable");
            setText("kittMarketStructure", "Unavailable");
            setText("kittMarketRegime", "Unavailable");
            setText("kittMarketRSI", "Unavailable");
            setText("kittMarketEMA", "Unavailable");
            setText("kittMarketSupport", "Unavailable");
            setText("kittMarketResistance", "Unavailable");
            setText("kittMarketSweeps", "Unavailable");
            setText("kittMarketSetup", "Not generated");
            setText("kittMarketQualification", "Blocked");
            setText("kittMarketResearchNote", (result.blockers || []).join(" "));
            return;
        }
        const research = result.research || {};
        const evidence = research.evidence || {};
        const agreement = research.evidence_inputs?.context_timeframe_agreement || "unknown";
        const setup = result.setup || {};
        setText("kittMarketResearchSummary", `${result.symbol} · ${result.timeframe} · ${result.status}`);
        setText("kittMarketCycle", research.cycle_id || "Recorded");
        setText("kittMarketAgreement", agreement);
        setText("kittMarketEvidence", evidence.score == null ? "Unavailable" : `${evidence.score}/100`);
        setText("kittMarketStructure", research.structure?.classification || "unknown");
        setText("kittMarketRegime", research.market_regime?.regime || "unknown");
        setText("kittMarketRSI", setup.rsi == null ? "Unavailable" : Number(setup.rsi).toFixed(1));
        const emaTrend = setup.ema_fast == null || setup.ema_slow == null
            ? "Unavailable"
            : setup.ema_fast > setup.ema_slow ? "Bullish alignment"
            : setup.ema_fast < setup.ema_slow ? "Bearish alignment" : "Neutral alignment";
        setText("kittMarketEMA", emaTrend);
        const priceAction = result.price_action || {};
        const levels = priceAction.levels || {};
        const nearestSupport = (levels.support || [])[0];
        const nearestResistance = (levels.resistance || [])[0];
        setText("kittMarketSupport", nearestSupport
            ? `${Number(nearestSupport.price).toFixed(5)} · ${nearestSupport.touches} touches`
            : "Not identified");
        setText("kittMarketResistance", nearestResistance
            ? `${Number(nearestResistance.price).toFixed(5)} · ${nearestResistance.touches} touches`
            : "Not identified");
        setText("kittMarketSweeps", priceAction.sweep_context?.events_in_window ?? "Unavailable");
        setText("kittMarketSetup", setup.id
            ? `${setup.direction} · ${setup.status} · ${setup.score}/100 · PROVISIONAL`
            : "No candidate");
        const setupContext = result.setup_context || {};
        setText("kittMarketQualification", setupContext.status || "Unavailable");
        const reasons = Array.isArray(setup.reasoning) ? setup.reasoning.join(" ") : "";
        const warnings = (result.warnings || []).join(" ");
        const priceActionNote = priceAction.latest_bar_policy || "";
        const setupNote = result.setup_assessment?.reason || "";
        const qualificationReasons = (setupContext.reasons || []).join(" ");
        const sweepNote = priceAction.sweep_context?.interpretation || "";
        setText("kittMarketResearchNote",
            [reasons, warnings, priceActionNote, sweepNote, setupNote, qualificationReasons,
                "Research only. No broker orders or positions are created."].filter(Boolean).join(" ")
        );
    }

    async function loadMarket(options = {}) {
        if (!window.KITTApi) return;
        if (state.loading) {
            if (options.forceScan || options.scanIfNew) {
                state.pendingRefresh = options;
                setText("kittMarketLiveStatus", "Live monitor active · finishing the current refresh before running the latest candle scan...");
            }
            return;
        }

        const requestId = ++state.lastRequest;

        state.loading = true;
        clearError();
        setBadge("Retrieving market data", "neutral");

        const refresh = $("kittMarketRefresh");

        if (refresh) {
            refresh.disabled = true;
            refresh.textContent = "Loading...";
        }

        try {
            if (options.monitor) {
                setText("kittMarketLiveStatus", "Live polling active · checking stored candles and authenticated MT5 telemetry...");
            }

            const results = await Promise.allSettled([
                window.KITTApi.getMarket(
                    state.symbol,
                    state.timeframe,
                    state.limit,
                    { noCache: true }
                ),

                window.KITTApi.getMarketSnapshot(
                    state.symbol,
                    state.timeframe,
                    state.limit,
                    { noCache: true }
                ),

                window.KITTApi.getBridgeMarketStatus("default", { noCache: true })
            ]);

            if (requestId !== state.lastRequest) return;

            const marketResult = results[0];
            const snapshotResult = results[1];
            const bridgeResult = results[2];
            const bridgeMarket = bridgeResult.status === "fulfilled"
                ? (bridgeResult.value.market || {})
                : null;
            const bridgeConnected = bridgeMarket?.connected === true;
            state.bridgeMarket = bridgeMarket;
            renderBridgeQuote();

            if (marketResult.status === "rejected") {
                throw marketResult.reason;
            }

            const raw = Array.isArray(
                marketResult.value.candles
            ) ? marketResult.value.candles : [];

            state.candles = raw
                .map(validCandle)
                .filter(Boolean);

            state.snapshot = snapshotResult.status === "fulfilled"
                ? snapshotResult.value
                : null;

            if (snapshotResult.status === "rejected") {
                console.warn(
                    "KITT snapshot:",
                    snapshotResult.reason?.message
                );
            }

            setText(
                "kittMarketChartTitle",
                `${state.symbol} · ${state.timeframe}`
            );

            setText(
                "kittMarketChartSubtitle",
                `${state.candles.length} valid candles`
            );

            setText(
                "kittMarketUpdated",
                `Retrieved ${new Date().toLocaleTimeString()}`
            );

            renderMetrics();
            renderSnapshot();
            drawChart();

            const latestTimestamp = state.candles.at(-1)?.timestamp || null;
            if (
                (options.forceScan || options.scanIfNew) &&
                latestTimestamp &&
                (options.forceScan || latestTimestamp !== state.lastScannedCandle)
            ) {
                state.scanning = true;
                setText("kittMarketResearchState", "Scanning");
                try {
                    const scan = await window.KITTApi.scanLiveMarket(
                        state.symbol,
                        state.timeframe,
                        Math.max(100, state.limit)
                    );
                    renderResearchScan(scan);
                    state.lastScannedCandle = latestTimestamp;
                } catch (scanError) {
                    setText("kittMarketResearchState", "Scan failed");
                    setText("kittMarketResearchNote", scanError.message || "Research scan failed.");
                } finally {
                    state.scanning = false;
                }
            }

            if (options.monitor) {
                if (bridgeConnected) {
                    const quote = (bridgeMarket.instruments || []).find(item => item.symbol === state.symbol);
                    setText("kittMarketLiveStatus",
                        `Live polling active · MT5 bridge connected · ${state.symbol} · ${quote?.quote_usable ? "live quote verified" : "waiting for fresh quote"} · refreshed ${new Date().toLocaleTimeString()}`
                    );
                } else {
                    const reason = bridgeMarket?.instrument_errors?.[state.symbol]
                        || bridgeMarket?.blocked_reason
                        || "No authenticated MT5 bridge heartbeat has been received.";
                    setText("kittMarketLiveStatus",
                        `Live polling active · MT5 bridge telemetry unavailable: ${reason} · KITT continues refreshing verified stored candles; live quotes remain unavailable.`
                    );
                }
            }

            if (!state.candles.length) {
                setBadge(bridgeConnected ? "Live quote · Awaiting candles" : "No valid candle data", "warning");
                setText("kittMarketNotice", bridgeConnected
                    ? `The MT5 bridge is connected and quote telemetry is available independently. No stored closed candles were found for ${state.symbol} · ${state.timeframe}. KITT needs an MT5 candle batch for this symbol/timeframe before it can draw the chart or run candle-based research.`
                    : "No candles are stored yet. Connect the paired MT5 terminal and allow it to send closed candle batches.");
            }

        } catch (error) {
            if (requestId !== state.lastRequest) return;

            state.candles = [];
            state.snapshot = null;
            if (options.monitor) {
                setText("kittMarketLiveStatus",
                    `Market feed polling failed: ${error.message || "connection error"}`
                );
            }

            renderMetrics();
            drawChart();
            showError(error.message || "Market data request failed.");
            setBadge("Data retrieval failed", "warning");

        } finally {
            if (requestId === state.lastRequest) {
                state.loading = false;

                if (refresh) {
                    refresh.disabled = false;
                    refresh.textContent = "Refresh";
                }
                const pending = state.pendingRefresh;
                state.pendingRefresh = null;
                if (pending) window.setTimeout(() => loadMarket(pending), 0);
            }
        }
    }

    function attachEvents() {
        const symbol = $("kittMarketSymbol");
        const timeframe = $("kittMarketTimeframe");
        const limit = $("kittMarketLimit");
        const refresh = $("kittMarketRefresh");
        const detailsButton = $("kittMarketDetailsButton");
        const liveStart = $("kittMarketLiveStart");
        const liveStop = $("kittMarketLiveStop");
        const scanButton = $("kittMarketScan");

        if (!symbol || !timeframe || !limit || !refresh) return;

        symbol.value = state.symbol;
        timeframe.value = state.timeframe;
        limit.value = String(state.limit);

        symbol.addEventListener("change", () => {
            state.symbol = symbol.value;
            state.lastScannedCandle = null;
            loadMarket({ monitor: state.liveActive, scanIfNew: state.liveActive });
        });

        timeframe.addEventListener("change", () => {
            state.timeframe = timeframe.value;
            state.lastScannedCandle = null;
            loadMarket({ monitor: state.liveActive, scanIfNew: state.liveActive });
        });

        limit.addEventListener("change", () => {
            state.limit = Number(limit.value);
            loadMarket({ monitor: state.liveActive, scanIfNew: state.liveActive });
        });

        refresh.addEventListener("click", () =>
            loadMarket({ monitor: state.liveActive, scanIfNew: state.liveActive })
        );

        liveStart?.addEventListener("click", () => {
            if (state.liveActive) return;
            state.liveActive = true;
            liveStart.disabled = true;
            if (liveStop) liveStop.disabled = false;
            setText("kittMarketLiveStatus", "Starting MT5 bridge market monitoring...");
            loadMarket({ monitor: true, scanIfNew: true });
            state.liveTimer = window.setInterval(() => {
                if (!document.hidden) {
                    loadMarket({ monitor: true, scanIfNew: true });
                }
            }, 15000);
        });

        liveStop?.addEventListener("click", () => {
            state.liveActive = false;
            if (state.liveTimer) window.clearInterval(state.liveTimer);
            state.liveTimer = null;
            if (liveStart) liveStart.disabled = false;
            liveStop.disabled = true;
            setText("kittMarketLiveStatus", "Live monitoring stopped.");
        });

        scanButton?.addEventListener("click", () =>
            loadMarket({ monitor: true, forceScan: true })
        );

        detailsButton?.addEventListener("click", () => {
            state.detailsOpen = !state.detailsOpen;

            const panel = $("kittMarketDetails");

            if (panel) panel.hidden = !state.detailsOpen;

            detailsButton.textContent = state.detailsOpen
                ? "Hide quote and feed details"
                : "Show quote and feed details";
        });

        const canvasWrap = document.querySelector(
            ".kitt-market-canvas-wrap"
        );

        if (canvasWrap && "ResizeObserver" in window) {
            const observer = new ResizeObserver(drawChart);
            observer.observe(canvasWrap);
        }
    }

    function injectConsole() {
        const page = $(PAGE_ID);

        if (!page || !isMonitorPage()) return;

        if ($(ROOT_ID)) return;

        page.innerHTML = createMarkup();

        attachEvents();
        // Re-entering this workspace creates a fresh panel; scan its latest stored candle again.
        state.lastScannedCandle = null;
        // Start read-only chart refresh and scan newly closed MT5 candles on entry.
        // This never calls an order-submission route; the operator can stop polling.
        const liveStart = $("kittMarketLiveStart");
        if (liveStart) liveStart.click();
        else loadMarket({ monitor: true, scanIfNew: true });
    }

    function observeNavigation() {
        const page = $(PAGE_ID);

        if (!page) return;

        if (state.observer) {
            state.observer.disconnect();
        }

        state.observer = new MutationObserver(() => {
            if (isMonitorPage()) {
                injectConsole();
            }
        });

        state.observer.observe(page, {
            childList: true,
            subtree: true,
            characterData: true
        });

        injectConsole();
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
