
(() => {
    "use strict";

    const ROOT_ID = "kitt-market-data-console";

    const state = {
        symbol: "EURUSD",
        timeframe: "H1",
        limit: 300,
        candles: [],
        datasets: [],
        loading: false,
        error: null,
        lastUpdated: null,
        chart: null
    };

    function escapeHTML(value) {
        return String(value ?? "").replace(
            /[&<>"']/g,
            character => ({
                "&": "&amp;",
                "<": "&lt;",
                ">": "&gt;",
                '"': "&quot;",
                "'": "&#039;"
            })[character]
        );
    }

    function formatPrice(value) {
        const number = Number(value);

        if (!Number.isFinite(number)) {
            return "—";
        }

        return number.toFixed(
            state.symbol === "XAUUSD" ? 2 : 5
        );
    }

    function normaliseCandle(raw) {
        const candle = {
            timestamp: raw.timestamp ?? raw.time ?? null,
            open: Number(raw.open),
            high: Number(raw.high),
            low: Number(raw.low),
            close: Number(raw.close),
            volume: Number(raw.volume ?? raw.tick_volume ?? 0),
            source: raw.source ?? "unknown"
        };

        const validPrices = [
            candle.open,
            candle.high,
            candle.low,
            candle.close
        ].every(Number.isFinite);

        if (!validPrices) {
            return null;
        }

        if (
            candle.high < candle.low ||
            candle.high < Math.max(candle.open, candle.close) ||
            candle.low > Math.min(candle.open, candle.close)
        ) {
            return null;
        }

        return candle;
    }

    function getRoot() {
        return document.getElementById(ROOT_ID);
    }

    function isVisible() {
        const page = document.getElementById("pageContent");

        if (!page) return false;

        return /market monitor/i.test(page.innerText || "");
    }

    function createConsole() {
        const root = document.createElement("section");

        root.id = ROOT_ID;
        root.className = "kitt-data-console";

        root.innerHTML = `
            <div class="kitt-console-header">
                <div>
                    <div class="kitt-eyebrow">MARKET INTELLIGENCE</div>
                    <h2>Market Data Console</h2>
                    <p>
                        Inspect stored OHLC data and market structure.
                    </p>
                </div>

                <div class="kitt-feed-state" id="kittFeedState">
                    <span class="kitt-status-dot"></span>
                    Checking backend
                </div>
            </div>

            <div class="kitt-market-toolbar">
                <label>
                    Instrument
                    <select id="kittSymbol">
                        <option value="EURUSD">EURUSD</option>
                        <option value="XAUUSD">XAUUSD</option>
                    </select>
                </label>

                <label>
                    Timeframe
                    <select id="kittTimeframe">
                        <option>M1</option>
                        <option>M5</option>
                        <option>M15</option>
                        <option>M30</option>
                        <option selected>H1</option>
                        <option>H4</option>
                        <option>D1</option>
                        <option>W1</option>
                    </select>
                </label>

                <label>
                    Candles
                    <select id="kittLimit">
                        <option value="100">100</option>
                        <option value="300" selected>300</option>
                        <option value="500">500</option>
                        <option value="1000">1000</option>
                    </select>
                </label>

                <button id="kittRefresh" type="button">
                    Refresh data
                </button>
            </div>

            <div class="kitt-data-warning" id="kittDataWarning">
                Historical/imported data is not a live market feed.
            </div>

            <div class="kitt-market-stats">
                <article>
                    <span>Latest close</span>
                    <strong id="kittLatestClose">—</strong>
                </article>

                <article>
                    <span>Latest high</span>
                    <strong id="kittLatestHigh">—</strong>
                </article>

                <article>
                    <span>Latest low</span>
                    <strong id="kittLatestLow">—</strong>
                </article>

                <article>
                    <span>Candles loaded</span>
                    <strong id="kittCandleCount">0</strong>
                </article>
            </div>

            <div class="kitt-chart-heading">
                <div>
                    <h3 id="kittChartTitle">EURUSD · H1</h3>
                    <span id="kittChartSubtitle">
                        Waiting for market data
                    </span>
                </div>

                <span id="kittLastUpdated">Not updated</span>
            </div>

            <div class="kitt-chart-wrapper">
                <canvas id="kittCandleChart"></canvas>

                <div
                    class="kitt-chart-empty"
                    id="kittChartEmpty"
                >
                    Waiting for valid candle data.
                </div>
            </div>


<div class="kitt-dataset-footer">
    <div>
        <span>Data source</span>
        <strong id="kittDataSource">Unknown</strong>
    </div>

    <div>
        <span>Data classification</span>
        <strong id="kittDataClassification">Stored candle history</strong>
    </div>

    <div>
        <span>Feed status</span>
        <strong id="kittFeedDescription">Not checked</strong>
    </div>
</div>

<div class="kitt-snapshot-grid">
    <article class="kitt-snapshot-item">
        <span>Snapshot status</span>
        <strong id="kittSnapshotStatus">Not checked</strong>
    </article>

    <article class="kitt-snapshot-item">
        <span>Provider status</span>
        <strong id="kittProviderStatus">Not checked</strong>
    </article>

    <article class="kitt-snapshot-item">
        <span>Latest candle age</span>
        <strong id="kittCandleAge">Unavailable</strong>
    </article>

    <article class="kitt-snapshot-item">
        <span>Provider checked</span>
        <strong id="kittProviderChecked">Unavailable</strong>
    </article>
</div>

<div class="kitt-data-warning" id="kittQuoteNotice">
    Bid, ask, spread and order-book information require a provider
    that explicitly supplies quote-level data.
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
</div>
<div class="kitt-snapshot-grid">
    <article class="kitt-snapshot-item">
        <span>Snapshot status</span>
        <strong id="kittSnapshotStatus">Not checked</strong>
    </article>
    <article class="kitt-snapshot-item">
        <span>Provider status</span>
        <strong id="kittProviderStatus">Not checked</strong>
    </article>
    <article class="kitt-snapshot-item">
        <span>Latest candle age</span>
        <strong id="kittCandleAge">Unavailable</strong>
    </article>
    <article class="kitt-snapshot-item">
        <span>Provider checked</span>
        <strong id="kittProviderChecked">Unavailable</strong>
    </article>
</div>

<div class="kitt-data-warning" id="kittQuoteNotice">
    Bid, ask, spread and order-book information require a provider
    that explicitly supplies quote-level data.
</div>


            <div class="kitt-console-error" id="kittConsoleError"
                 hidden></div>
        `;

        return root;
    }

    function injectConsole() {
        const page = document.getElementById("pageContent");

        if (!page || !isVisible()) return;

        if (getRoot()) return;

        page.appendChild(createConsole());
        attachEvents();
        loadMarket();
    }

    function setText(id, value) {
        const element = document.getElementById(id);

        if (element) {
            element.textContent = value;
        }
    }

    function setLoading(loading) {
        state.loading = loading;

        const button = document.getElementById("kittRefresh");

        if (button) {
            button.disabled = loading;
            button.textContent = loading
                ? "Loading..."
                : "Refresh data";
        }

        setText(
            "kittFeedState",
            loading ? "Retrieving stored data" : "Backend available"
        );
    }

    function showError(message) {
        const element = document.getElementById(
            "kittConsoleError"
        );

        if (!element) return;

        element.hidden = false;
        element.textContent = message;
    }

    function clearError() {
        const element = document.getElementById(
            "kittConsoleError"
        );

        if (element) {
            element.hidden = true;
            element.textContent = "";
        }
    }

    function renderStats() {
        const candles = state.candles;
        const latest = candles[candles.length - 1];

        setText(
            "kittCandleCount",
            String(candles.length)
        );

        if (!latest) {
            setText("kittLatestClose", "—");
            setText("kittLatestHigh", "—");
            setText("kittLatestLow", "—");
            return;
        }

        setText(
            "kittLatestClose",
            formatPrice(latest.close)
        );

        setText(
            "kittLatestHigh",
            formatPrice(latest.high)
        );

        setText(
            "kittLatestLow",
            formatPrice(latest.low)
        );

        setText(
            "kittDataSource",
            latest.source
        );
    }

    function renderMetadata() {
        setText(
            "kittChartTitle",
            `${state.symbol} · ${state.timeframe}`
        );

        setText(
            "kittChartSubtitle",
            `${state.candles.length} valid candles`
        );

        setText(
            "kittLastUpdated",
            state.lastUpdated
                ? `Retrieved ${state.lastUpdated.toLocaleTimeString()}`
                : "Not updated"
        );

        setText(
            "kittFeedDescription",
            "Historical/imported data"
        );
    }

    function drawChart() {
        const canvas = document.getElementById(
            "kittCandleChart"
        );

        const empty = document.getElementById(
            "kittChartEmpty"
        );

        if (!canvas || !empty) return;

        const candles = state.candles;

        if (!candles.length) {
            empty.hidden = false;
            empty.textContent =
                "No valid candles found for this instrument and timeframe.";

            const context = canvas.getContext("2d");
            context.clearRect(
                0, 0, canvas.width, canvas.height
            );
            return;
        }

        empty.hidden = true;

        const ratio = window.devicePixelRatio || 1;
        const width = canvas.clientWidth;
        const height = canvas.clientHeight;

        canvas.width = Math.max(1, width * ratio);
        canvas.height = Math.max(1, height * ratio);

        const context = canvas.getContext("2d");

        context.setTransform(
            ratio, 0, 0, ratio, 0, 0
        );

        context.clearRect(0, 0, width, height);

        const padding = {
            top: 20,
            right: 65,
            bottom: 25,
            left: 12
        };

        const chartWidth =
            width - padding.left - padding.right;

        const chartHeight =
            height - padding.top - padding.bottom;

        const prices = candles.flatMap(candle => [
            candle.high,
            candle.low
        ]);

        let minimum = Math.min(...prices);
        let maximum = Math.max(...prices);

        if (minimum === maximum) {
            minimum -= 0.0001;
            maximum += 0.0001;
        }

        const range = maximum - minimum;
        const gap = range * 0.06;

        minimum -= gap;
        maximum += gap;

        const priceToY = price =>
            padding.top +
            (
                (maximum - price) /
                (maximum - minimum)
            ) * chartHeight;

        const visibleCount = Math.min(
            candles.length,
            Math.max(1, Math.floor(chartWidth / 5))
        );

        const visible = candles.slice(-visibleCount);
        const slotWidth = chartWidth / visible.length;
        const bodyWidth = Math.max(
            1,
            Math.min(9, slotWidth * 0.62)
        );

        context.strokeStyle = "#e6eaf0";
        context.lineWidth = 1;

        for (let i = 0; i <= 4; i++) {
            const y = padding.top +
                (chartHeight / 4) * i;

            context.beginPath();
            context.moveTo(padding.left, y);
            context.lineTo(
                padding.left + chartWidth,
                y
            );
            context.stroke();

            const value = maximum -
                ((maximum - minimum) / 4) * i;

            context.fillStyle = "#657184";
            context.font = "11px Arial";
            context.textAlign = "left";

            context.fillText(
                formatPrice(value),
                padding.left + chartWidth + 8,
                y + 4
            );
        }

        visible.forEach((candle, index) => {
            const x = padding.left +
                index * slotWidth +
                slotWidth / 2;

            const openY = priceToY(candle.open);
            const closeY = priceToY(candle.close);
            const highY = priceToY(candle.high);
            const lowY = priceToY(candle.low);

            const bullish = candle.close >= candle.open;

            const candleColor = bullish
                ? "#159b72"
                : "#df5965";

            context.strokeStyle = candleColor;
            context.fillStyle = candleColor;
            context.lineWidth = 1.2;

            context.beginPath();
            context.moveTo(x, highY);
            context.lineTo(x, lowY);
            context.stroke();

            const bodyTop = Math.min(openY, closeY);
            const bodyHeight = Math.max(
                1,
                Math.abs(closeY - openY)
            );

            context.fillRect(
                x - bodyWidth / 2,
                bodyTop,
                bodyWidth,
                bodyHeight
            );
        });

        context.strokeStyle = "#aeb8c5";
        context.lineWidth = 1;

        context.beginPath();
        context.moveTo(
            padding.left + chartWidth,
            padding.top
        );
        context.lineTo(
            padding.left + chartWidth,
            padding.top + chartHeight
        );
        context.stroke();
    }


async function loadSnapshot() {
    if (!window.KITTApi?.getMarketSnapshot) return;

    try {
        const data = await window.KITTApi.getMarketSnapshot(
            state.symbol,
            state.timeframe,
            state.limit,
            { noCache: true }
        );

        const set = (id, value) => {
            const element = document.getElementById(id);
            if (element) element.textContent = value;
        };

        set("kittSnapshotStatus", data.snapshot_status || "unknown");
        set("kittProviderStatus", data.provider_status || "not checked");
        set("kittDataClassification", "Stored candle history");
        set("kittFeedDescription", data.provider_message || "No provider check");
        set("kittCandleAge",
            data.latest_candle_age_seconds == null
                ? "Unavailable"
                : `${data.latest_candle_age_seconds}s`
        );

        set("kittProviderChecked",
            data.provider_checked_at
                ? new Date(data.provider_checked_at).toLocaleString()
                : "Unavailable"
        );

        const warning = document.getElementById("kittDataWarning");

        if (warning) {
            warning.textContent =
                `Snapshot: ${data.snapshot_status}. ` +
                `Provider: ${data.provider_status}. ` +
                `Stored candles are not guaranteed to be live quotes.`;
        }

    } catch (error) {
        const status = document.getElementById("kittSnapshotStatus");
        if (status) status.textContent = "Snapshot unavailable";

        console.warn("KITT snapshot:", error.message);
    }
}


    async function loadMarket() {
        if (!window.KITTApi) {
            showError("KITT API client is not loaded.");
            return;
        }

        setLoading(true);
        clearError();

        try {
            const response = await window.KITTApi.getMarket(
                state.symbol,
                state.timeframe,
                state.limit,
                { noCache: true }
            );

            const rawCandles = Array.isArray(
                response.candles
            ) ? response.candles : [];

            state.candles = rawCandles
                .map(normaliseCandle)
                .filter(Boolean);

            state.lastUpdated = new Date();
            await loadSnapshot();

            renderStats();
            renderMetadata();
            drawChart();

            setText(
                "kittFeedState",
                "Backend available"
            );

        } catch (error) {
            state.candles = [];

            renderStats();
            renderMetadata();
            drawChart();

            showError(error.message);

            setText(
                "kittFeedState",
                "Data retrieval failed"
            );

        } finally {
            setLoading(false);
        }
    }

    async function loadDatasets() {
        try {
            const response =
                await window.KITTApi.getDatasets({
                    noCache: true
                });

            state.datasets = Array.isArray(response.datasets)
                ? response.datasets
                : [];

        } catch (error) {
            console.warn(
                "KITT dataset discovery:",
                error.message
            );
        }
    }

    function attachEvents() {
        const symbol = document.getElementById(
            "kittSymbol"
        );

        const timeframe = document.getElementById(
            "kittTimeframe"
        );

        const limit = document.getElementById(
            "kittLimit"
        );

        const refresh = document.getElementById(
            "kittRefresh"
        );

        if (!symbol || !timeframe || !limit || !refresh) {
            return;
        }

        symbol.value = state.symbol;
        timeframe.value = state.timeframe;
        limit.value = String(state.limit);

        symbol.addEventListener("change", () => {
            state.symbol = symbol.value;
            loadMarket();
        });

        timeframe.addEventListener("change", () => {
            state.timeframe = timeframe.value;
            loadMarket();
        });

        limit.addEventListener("change", () => {
            state.limit = Number(limit.value);
            loadMarket();
        });

        refresh.addEventListener("click", loadMarket);

        if ("ResizeObserver" in window) {
            const wrapper = document.querySelector(
                ".kitt-chart-wrapper"
            );

            if (wrapper) {
                state.chart = new ResizeObserver(drawChart);
                state.chart.observe(wrapper);
            }
        }
    }

    function observeNavigation() {
        const page = document.getElementById("pageContent");

        if (!page) return;

        const observer = new MutationObserver(() => {
            if (isVisible()) {
                injectConsole();
            } else {
                const root = getRoot();

                if (root) {
                    root.remove();
                }
            }
        });

        observer.observe(page, {
            childList: true,
            subtree: true,
            characterData: true
        });

        injectConsole();
    }

    function start() {
        loadDatasets();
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
