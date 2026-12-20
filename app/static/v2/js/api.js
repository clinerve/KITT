
(() => {
    "use strict";

    const BASE_URL = "/dashboard-api";
    const DEFAULT_TIMEOUT = 15000;
    const CACHE_DURATION = 5000;

    const cache = new Map();

    class KITTApiError extends Error {
        constructor(message, status = 0, endpoint = "") {
            super(message);
            this.name = "KITTApiError";
            this.status = status;
            this.endpoint = endpoint;
        }
    }

    function cacheKey(endpoint) {
        return endpoint;
    }

    
    async function request(endpoint, options = {}) {
        const method = String(
            options.method || "GET"
        ).toUpperCase();

       
const rootApiPattern =
    /^\/(?:feed-api|demo-api|setup-api|research-api|research|orchestrator-api|runtime-api|activity-api|control-api|live-api)(?:\/|$)/;


        const url = rootApiPattern.test(endpoint)
            ? endpoint
            : `${BASE_URL}${endpoint}`;

        const canCache = method === "GET" && !options.noCache;
        const key = `${method}:${url}`;
        const now = Date.now();

        if (canCache && cache.has(key)) {
            const cached = cache.get(key);

            if (now - cached.time < CACHE_DURATION) {
                return cached.data;
            }

            cache.delete(key);
        }

        const controller = new AbortController();

        const timeout = setTimeout(
            () => controller.abort(),
            DEFAULT_TIMEOUT
        );

        const headers = {
            "Accept": "application/json",
            ...(options.body !== undefined
                ? { "Content-Type": "application/json" }
                : {}),
            ...(options.headers || {})
        };

        try {
            const response = await fetch(url, {
                method,
                headers,
                body: options.body,
                signal: controller.signal,
                cache: "no-store"
            });

            const contentType =
                response.headers.get("content-type") || "";

            let data = {};

            if (contentType.includes("application/json")) {
                data = await response.json();
            } else {
                throw new KITTApiError(
                    "The server returned an unexpected response.",
                    response.status,
                    endpoint
                );
            }

            if (!response.ok) {
                throw new KITTApiError(
                    String(data.detail || "The request failed."),
                    response.status,
                    endpoint
                );
            }

            if (canCache) {
                cache.set(key, {
                    time: Date.now(),
                    data
                });
            }

            if (method !== "GET") {
                cache.clear();
            }

            return data;

        } catch (error) {
            if (error.name === "AbortError") {
                throw new KITTApiError(
                    "Request timed out. Check the backend.",
                    0,
                    endpoint
                );
            }

            if (error instanceof KITTApiError) {
                throw error;
            }

            throw new KITTApiError(
                error.message || "Network connection failed.",
                0,
                endpoint
            );

        } finally {
            clearTimeout(timeout);
        }
    }

    function validateSymbol(symbol) {
        const value = String(symbol || "").toUpperCase();

        if (!["EURUSD", "XAUUSD"].includes(value)) {
            throw new Error("Unsupported KITT instrument.");
        }

        return value;
    }

    function validateTimeframe(timeframe) {
        const value = String(timeframe || "").toUpperCase();

        const allowed = [
            "M1", "M5", "M15", "M30",
            "H1", "H4", "D1", "W1"
        ];

        if (!allowed.includes(value)) {
            throw new Error("Unsupported timeframe.");
        }

        return value;
    }

    const KITTApi = {
        // Public request primitive used by feature modules for authenticated API calls.
        request,
        getOverview(options = {}) {
            return request("/overview", options);
        },

        getSystemHealth(options = {}) {
            return request("/system/health", options);
        },

        getRuntimeHealth(options = {}) {
    return request("/runtime-api/health", options);
},

        getDatasets(options = {}) {
            return request("/market/datasets", options);
        },

        getMarket(symbol, timeframe, limit = 500, options = {}) {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);

            const safeLimit = Math.max(
                1,
                Math.min(Number(limit) || 500, 5000)
            );

            return request(
                `/market/${symbol}/${timeframe}?limit=${safeLimit}`,
                options
            );
        },


getBridgeMarketStatus(profileId = "default", options = {}) {
    const safeProfile = encodeURIComponent(String(profileId || "default"));
    return request(`/live-api/profiles/${safeProfile}/market`, options);
},

        getMarketSnapshot(
    symbol,
    timeframe,
    limit = 300,
    options = {}
) {
    symbol = validateSymbol(symbol);
    timeframe = validateTimeframe(timeframe);

    const safeLimit = Math.max(
        30,
        Math.min(Number(limit) || 300, 2000)
    );

    return request(
        `/feed-api/snapshot/${symbol}/${timeframe}?limit=${safeLimit}`,
        options
    );
},

        ingestMarketData(symbol, timeframe, limit = 300, provider = "http_json") {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);
            return request("/feed-api/ingest", {
                method: "POST",
                body: JSON.stringify({ symbol, timeframe, limit, provider })
            });
        },

        scanLiveMarket(symbol, timeframe, limit = 500) {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);
            return request("/feed-api/scan", {
                method: "POST",
                body: JSON.stringify({ symbol, timeframe, limit })
            });
        },

        getAnalysis(symbol, timeframe, limit = 500, options = {}) {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);

            const safeLimit = Math.max(
                100,
                Math.min(Number(limit) || 500, 5000)
            );

            return request(
                `/intelligence/${symbol}/${timeframe}?limit=${safeLimit}`,
                options
            );
        },

        getSetups(options = {}) {
            return request("/setups", options);
        },


                     getSetupSummary(options = {}) {
            return request("/setup-api/summary", options);
        },

                generateResearchSetup(
            symbol,
            timeframe,
            limit = 500,
            options = {}
        ) {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);

            const safeLimit = Math.max(
                100,
                Math.min(Number(limit) || 500, 5000)
            );

            return request(
                `/setup-api/generate/${symbol}/${timeframe}?limit=${safeLimit}`,
                {
                    ...options,
                    method: "POST"
                }
            );
        },

        getCurrentDemoAccount(options = {}) {
            return request("/demo-api/accounts/current", options);
        },

        getDemoPositions(accountId, status = "OPEN", options = {}) {
            const params = new URLSearchParams({
                status: String(status || "OPEN").toUpperCase()
            });

            return request(
                `/demo-api/accounts/${encodeURIComponent(accountId)}/positions?${params}`,
                options
            );
        },

        getDemoQueue(accountId, limit = 100, options = {}) {
            const params = new URLSearchParams({
                limit: String(Math.max(1, Math.min(Number(limit) || 100, 500)))
            });

            if (accountId) {
                params.set("account_id", String(accountId));
            }

            return request(`/control-api/demo-queue?${params}`, options);
        },

        getDemoHistory(accountId, limit = 100, options = {}) {
            const safeLimit = Math.max(
                1,
                Math.min(Number(limit) || 100, 500)
            );

            return request(
                `/demo-api/accounts/${encodeURIComponent(accountId)}/history?limit=${safeLimit}`,
                options
            );
        },

        getControlMode(options = {}) {
            return request("/control-api/mode", options);
        },

        updateControlMode(mode, reason = "Updated from Trading Zone") {
            return request("/control-api/mode", {
                method: "PUT",
                body: JSON.stringify({ mode, reason })
            });
        },

        getDemoPerformance(accountId, options = {}) {
            if (!accountId) {
                throw new Error("A demo account is required.");
            }

            return request(
                `/control-api/performance/${encodeURIComponent(accountId)}`,
                options
            );
        },

        getBacktestHistory(limit = 50, options = {}) {
            const safeLimit = Math.max(1, Math.min(Number(limit) || 50, 200));
            return request(`/research/backtests/history?limit=${safeLimit}`, options);
        },

        getBacktestDetails(backtestId, options = {}) {
            if (!backtestId) {
                throw new Error("A backtest ID is required.");
            }
            return request(
                `/research/backtests/${encodeURIComponent(backtestId)}`,
                options
            );
        },


        getActivity(filters = {}, options = {}) {
            const params = new URLSearchParams();

            if (filters.category) {
                params.set("category", filters.category);
            }

            if (filters.severity) {
                params.set("severity", filters.severity);
            }

            params.set(
                "limit",
                String(
                    Math.max(
                        1,
                        Math.min(Number(filters.limit) || 100, 500)
                    )
                )
            );

            return request(
                `/control-api/activity?${params.toString()}`,
                options
            );
        },

                getResearchSetups(filters = {}, options = {}) {
            const params = new URLSearchParams();

            for (const key of ["symbol", "timeframe", "status"]) {
                if (filters[key]) {
                    params.set(key, filters[key]);
                }
            }

            params.set(
                "limit",
                String(
                    Math.max(
                        1,
                        Math.min(Number(filters.limit) || 200, 500)
                    )
                )
            );

            return request(
                `/setup-api/?${params.toString()}`,
                options
            );
        },

        getResearchSetup(setupId, options = {}) {
            if (!setupId) {
                throw new Error("A setup ID is required.");
            }

            return request(
                `/setup-api/${encodeURIComponent(setupId)}`,
                options
            );
        },

        getResearchSetupEvents(setupId, options = {}) {
            if (!setupId) {
                throw new Error("A setup ID is required.");
            }

            return request(
                `/setup-api/${encodeURIComponent(setupId)}/events`,
                options
            );
        },

        transitionResearchSetup(setupId, status, reason) {
            if (!setupId) {
                throw new Error("A setup ID is required.");
            }

            return request(
                `/setup-api/${encodeURIComponent(setupId)}/status`,
                {
                    method: "PUT",
                    body: JSON.stringify({ status, reason })
                }
            );
        },

                getResearchSetupAnalytics(filters = {}, options = {}) {
            const params = new URLSearchParams();

            if (filters.symbol) {
                params.set("symbol", filters.symbol);
            }

            if (filters.timeframe) {
                params.set("timeframe", filters.timeframe);
            }

            if (filters.strategy_version) {
                params.set(
                    "strategy_version",
                    filters.strategy_version
                );
            }

            const query = params.toString();

            return request(
                `/setup-api/analytics/summary${query ? `?${query}` : ""}`,
                options
            );
        },

                runResearchCycle(
            symbol,
            timeframe,
            limit = 300,
            timeframes = ["H1", "H4", "D1"],
            options = {}
        ) {
            symbol = validateSymbol(symbol);
            timeframe = validateTimeframe(timeframe);

            const safeLimit = Math.max(
                30,
                Math.min(Number(limit) || 300, 2000)
            );

            if (
                !Array.isArray(timeframes) ||
                timeframes.length === 0 ||
                timeframes.length > 5
            ) {
                throw new Error(
                    "Select between one and five analysis timeframes."
                );
            }

            const selected = timeframes.map(
                validateTimeframe
            );

            const params = new URLSearchParams({
                limit: String(safeLimit),
                timeframes: selected.join(",")
            });

            return request(
                `/research-api/cycle/${symbol}/${timeframe}?${params}`,
                {
                    ...options,
                    method: "POST"
                }
            );
        },

        clearCache() {
            cache.clear();
        },

        KITTApiError
    };

    window.KITTApi = Object.freeze(KITTApi);
})();
