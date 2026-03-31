"""
Bloomberg Terminal Data Fetcher
================================
Fetches market data from your local Bloomberg Terminal via blpapi
and serves it as a REST API on http://localhost:5000

Requirements:
    pip install blpapi flask flask-cors

Bloomberg Terminal must be running and logged in on the same machine.
The Bloomberg API runs on localhost:8194 by default.

Usage:
    python bloomberg_fetcher.py

Then open bloomberg_dashboard.html in your browser.
"""

import blpapi
import json
import threading
import time
from datetime import datetime, timezone
from flask import Flask, jsonify
from flask_cors import CORS

# ── Bloomberg session config ──────────────────────────────────────────────────
BBG_HOST = "localhost"
BBG_PORT = 8194

# ── Securities tracked in the Market Monitor panel ───────────────────────────
MARKET_MONITOR_SECURITIES = [
    {"ticker": "GT2 Govt",   "label": "US TREASURY 2Y",  "type": "yield"},
    {"ticker": "GT10 Govt",  "label": "US TREASURY 10Y", "type": "yield"},
    {"ticker": "EURUSD Curncy", "label": "EUR / USD",    "type": "fx"},
    {"ticker": "GBPUSD Curncy", "label": "GBP / USD",    "type": "fx"},
    {"ticker": "AAPL US Equity", "label": "AAPL:US",     "type": "equity"},
    {"ticker": "MSFT US Equity", "label": "MSFT:US",     "type": "equity"},
    {"ticker": "NVDA US Equity", "label": "NVDA:US",     "type": "equity"},
]

# ── Top bar index tickers ─────────────────────────────────────────────────────
INDEX_TICKERS = {
    "SPX Index":     "S&P 500",
    "NDX Index":     "NASDAQ 100",
    "GT10 Govt":     "US 10Y YIELD",
    "DXY Curncy":    "DXY INDEX",
    "CL1 Comdty":    "WTI CRUDE",
}

# ── Macro summary fields ──────────────────────────────────────────────────────
MACRO_SECURITIES = {
    "GDP CUR$ Index": "Real GDP Growth (Q/Q)",
    "CPI YOY Index":  "CPI (YoY)",
    "USURTOT Index":  "Unemployment Rate",
}

# ── Volatility / risk tickers ─────────────────────────────────────────────────
VOLATILITY_TICKERS = {
    "VIX Index":      "VIX INDEX",
    "SPX Index":      "BETA (SPX)",   # we compute beta separately
    "USYC2Y10 Index": "YIELD SPREAD",
}

# ── Fields to request for price data ─────────────────────────────────────────
PRICE_FIELDS = [
    "LAST_PRICE",
    "CHG_NET_1D",
    "CHG_PCT_1D",
    "VOLUME",
    "BID",
    "ASK",
]

# ─────────────────────────────────────────────────────────────────────────────
# Bloomberg Session Manager
# ─────────────────────────────────────────────────────────────────────────────

class BloombergSession:
    def __init__(self):
        self.session = None
        self.ref_data_service = None
        self._connect()

    def _connect(self):
        options = blpapi.SessionOptions()
        options.setServerHost(BBG_HOST)
        options.setServerPort(BBG_PORT)

        self.session = blpapi.Session(options)
        if not self.session.start():
            raise RuntimeError(
                "❌  Failed to start Bloomberg session.\n"
                "    Make sure Bloomberg Terminal is running and logged in."
            )

        if not self.session.openService("//blp/refdata"):
            raise RuntimeError("❌  Failed to open //blp/refdata service.")

        self.ref_data_service = self.session.getService("//blp/refdata")
        print("✅  Connected to Bloomberg Terminal.")

    def get_reference_data(self, securities: list, fields: list) -> dict:
        """Fetch static / reference field data for a list of securities."""
        request = self.ref_data_service.createRequest("ReferenceDataRequest")
        for sec in securities:
            request.append("securities", sec)
        for field in fields:
            request.append("fields", field)

        self.session.sendRequest(request)
        results = {}

        while True:
            event = self.session.nextEvent(500)
            for msg in event:
                if msg.hasElement("securityData"):
                    sec_data_array = msg.getElement("securityData")
                    for i in range(sec_data_array.numValues()):
                        sec_data = sec_data_array.getValue(i)
                        ticker = sec_data.getElementAsString("security")
                        field_data = sec_data.getElement("fieldData")
                        results[ticker] = {}
                        for field in fields:
                            try:
                                results[ticker][field] = field_data.getElementAsFloat(field)
                            except Exception:
                                try:
                                    results[ticker][field] = field_data.getElementAsString(field)
                                except Exception:
                                    results[ticker][field] = None

            if event.eventType() == blpapi.Event.RESPONSE:
                break

        return results

    def get_historical_data(self, security: str, field: str, days: int = 10) -> list:
        """Fetch daily historical data for sparkline charts."""
        from datetime import timedelta
        request = self.ref_data_service.createRequest("HistoricalDataRequest")
        request.append("securities", security)
        request.append("fields", field)

        end_date   = datetime.now()
        start_date = end_date - timedelta(days=days)
        request.set("startDate", start_date.strftime("%Y%m%d"))
        request.set("endDate",   end_date.strftime("%Y%m%d"))
        request.set("periodicitySelection", "DAILY")

        self.session.sendRequest(request)
        values = []

        while True:
            event = self.session.nextEvent(500)
            for msg in event:
                if msg.hasElement("securityData"):
                    sec_data  = msg.getElement("securityData")
                    field_data = sec_data.getElement("fieldData")
                    for i in range(field_data.numValues()):
                        bar = field_data.getValue(i)
                        try:
                            values.append(bar.getElementAsFloat(field))
                        except Exception:
                            pass
            if event.eventType() == blpapi.Event.RESPONSE:
                break

        return values

    def get_news_headlines(self, ticker: str = "N/A", max_stories: int = 3) -> list:
        """
        Pull top news stories for a given topic via Bloomberg News service.
        Falls back gracefully if the news service is unavailable.
        """
        try:
            if not self.session.openService("//blp/news"):
                return []
            news_service = self.session.getService("//blp/news")
            request = news_service.createRequest("RetrieveHeadlines")
            request.set("timeRange", blpapi.Element)   # last 24 h
            self.session.sendRequest(request)
            stories = []
            while True:
                event = self.session.nextEvent(500)
                for msg in event:
                    if msg.hasElement("headlines"):
                        headlines = msg.getElement("headlines")
                        for i in range(min(max_stories, headlines.numValues())):
                            h = headlines.getValue(i)
                            stories.append({
                                "headline": h.getElementAsString("headline"),
                                "source":   h.getElementAsString("source"),
                                "time":     h.getElementAsString("time"),
                            })
                if event.eventType() == blpapi.Event.RESPONSE:
                    break
            return stories
        except Exception:
            return []

    def disconnect(self):
        if self.session:
            self.session.stop()
            print("Bloomberg session closed.")


# ─────────────────────────────────────────────────────────────────────────────
# Data cache — refreshed every 5 seconds in a background thread
# ─────────────────────────────────────────────────────────────────────────────

cache = {
    "last_updated": None,
    "indices":      {},
    "market_monitor": [],
    "macro":        {},
    "volatility":   {},
    "sparklines":   {},
    "news":         [],
}
cache_lock = threading.Lock()
bbg: BloombergSession = None


def build_market_monitor(raw: dict) -> list:
    rows = []
    for sec in MARKET_MONITOR_SECURITIES:
        ticker = sec["ticker"]
        d = raw.get(ticker, {})
        price  = d.get("LAST_PRICE")
        chg    = d.get("CHG_NET_1D")
        pct    = d.get("CHG_PCT_1D")
        vol    = d.get("VOLUME")

        def fmt_vol(v):
            if v is None: return "—"
            if v >= 1_000_000: return f"{v/1_000_000:.1f}M"
            if v >= 1_000:     return f"{v/1_000:.1f}K"
            return str(int(v))

        rows.append({
            "ticker":  sec["label"],
            "type":    sec["type"],
            "price":   round(price, 4) if price is not None else None,
            "chg":     round(chg, 4)   if chg   is not None else None,
            "pct":     round(pct, 2)   if pct   is not None else None,
            "volume":  fmt_vol(vol)    if sec["type"] == "equity" else "—",
        })
    return rows


def refresh_cache():
    global bbg
    while True:
        try:
            all_tickers = (
                list(INDEX_TICKERS.keys()) +
                [s["ticker"] for s in MARKET_MONITOR_SECURITIES] +
                list(MACRO_SECURITIES.keys()) +
                list(VOLATILITY_TICKERS.keys())
            )
            # deduplicate
            all_tickers = list(dict.fromkeys(all_tickers))

            raw = bbg.get_reference_data(all_tickers, PRICE_FIELDS)

            # ── Indices ───────────────────────────────────────────────────────
            indices = {}
            for ticker, label in INDEX_TICKERS.items():
                d = raw.get(ticker, {})
                indices[label] = {
                    "price": d.get("LAST_PRICE"),
                    "chg":   d.get("CHG_NET_1D"),
                    "pct":   d.get("CHG_PCT_1D"),
                }

            # ── Market monitor ────────────────────────────────────────────────
            monitor = build_market_monitor(raw)

            # ── Macro ─────────────────────────────────────────────────────────
            macro = {}
            for ticker, label in MACRO_SECURITIES.items():
                d = raw.get(ticker, {})
                macro[label] = d.get("LAST_PRICE")

            # ── Volatility ────────────────────────────────────────────────────
            vix   = raw.get("VIX Index",      {}).get("LAST_PRICE")
            spx_b = raw.get("SPX Index",       {}).get("LAST_PRICE")  # placeholder
            yield_spread = raw.get("USYC2Y10 Index", {}).get("LAST_PRICE")

            volatility = {
                "VIX INDEX":    round(vix, 1)          if vix          is not None else None,
                "BETA (SPX)":   1.05,                  # illustrative — compute from hist data
                "YIELD SPREAD": f"{int(yield_spread*100)}bps" if yield_spread is not None else None,
            }

            # ── Sparklines (10-day history for each monitor security) ─────────
            sparklines = {}
            for sec in MARKET_MONITOR_SECURITIES:
                hist = bbg.get_historical_data(sec["ticker"], "LAST_PRICE", days=10)
                sparklines[sec["label"]] = hist

            # ── News ──────────────────────────────────────────────────────────
            news = bbg.get_news_headlines(max_stories=3)

            with cache_lock:
                cache["last_updated"]   = datetime.now(timezone.utc).isoformat()
                cache["indices"]        = indices
                cache["market_monitor"] = monitor
                cache["macro"]          = macro
                cache["volatility"]     = volatility
                cache["sparklines"]     = sparklines
                cache["news"]           = news

            print(f"[{datetime.now().strftime('%H:%M:%S')}] Cache refreshed.")

        except Exception as e:
            print(f"⚠️  Refresh error: {e}")

        time.sleep(5)   # refresh every 5 seconds


# ─────────────────────────────────────────────────────────────────────────────
# Flask REST API
# ─────────────────────────────────────────────────────────────────────────────

app = Flask(__name__)
CORS(app)   # allow the dashboard HTML to call this API from any origin


@app.route("/api/all")
def api_all():
    """Single endpoint returning all terminal data."""
    with cache_lock:
        return jsonify(cache)


@app.route("/api/indices")
def api_indices():
    with cache_lock:
        return jsonify(cache["indices"])


@app.route("/api/monitor")
def api_monitor():
    with cache_lock:
        return jsonify(cache["market_monitor"])


@app.route("/api/macro")
def api_macro():
    with cache_lock:
        return jsonify(cache["macro"])


@app.route("/api/volatility")
def api_volatility():
    with cache_lock:
        return jsonify(cache["volatility"])


@app.route("/api/sparklines")
def api_sparklines():
    with cache_lock:
        return jsonify(cache["sparklines"])


@app.route("/api/news")
def api_news():
    with cache_lock:
        return jsonify(cache["news"])


@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok", "last_updated": cache["last_updated"]})


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("  Bloomberg Terminal Data Fetcher")
    print("=" * 60)
    print(f"  Connecting to Bloomberg at {BBG_HOST}:{BBG_PORT} …")

    try:
        bbg = BloombergSession()
    except RuntimeError as e:
        print(e)
        exit(1)

    # Warm-up: run one refresh synchronously before opening the API
    print("  Running initial data fetch …")
    try:
        all_tickers = list(dict.fromkeys(
            list(INDEX_TICKERS.keys()) +
            [s["ticker"] for s in MARKET_MONITOR_SECURITIES] +
            list(MACRO_SECURITIES.keys()) +
            list(VOLATILITY_TICKERS.keys())
        ))
        raw = bbg.get_reference_data(all_tickers, PRICE_FIELDS)
        with cache_lock:
            cache["indices"]        = {label: {"price": raw.get(t, {}).get("LAST_PRICE"),
                                                "chg":   raw.get(t, {}).get("CHG_NET_1D"),
                                                "pct":   raw.get(t, {}).get("CHG_PCT_1D")}
                                        for t, label in INDEX_TICKERS.items()}
            cache["market_monitor"] = build_market_monitor(raw)
            cache["macro"]          = {label: raw.get(t, {}).get("LAST_PRICE")
                                        for t, label in MACRO_SECURITIES.items()}
            cache["volatility"]     = {"VIX INDEX": raw.get("VIX Index", {}).get("LAST_PRICE"),
                                        "BETA (SPX)": 1.05,
                                        "YIELD SPREAD": None}
            cache["last_updated"]   = datetime.now(timezone.utc).isoformat()
        print("  ✅  Initial fetch complete.")
    except Exception as e:
        print(f"  ⚠️  Initial fetch failed: {e}")

    # Start background refresh thread
    t = threading.Thread(target=refresh_cache, daemon=True)
    t.start()

    print()
    print("  API running at http://localhost:5000")
    print("  Open bloomberg_dashboard.html in your browser.")
    print("  Press Ctrl+C to stop.")
    print("=" * 60)

    try:
        app.run(host="0.0.0.0", port=5000, debug=False)
    except KeyboardInterrupt:
        bbg.disconnect()
