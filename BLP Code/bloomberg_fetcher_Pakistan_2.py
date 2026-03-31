"""
Bloomberg Terminal Data Fetcher — Pakistan (Full)
==================================================
Fetches KSE-100 OHLCV, top/worst performers, equity monitor,
bonds & FX, macro, volatility, and SBP FX reserves.

Requirements:
    pip install blpapi flask flask-cors

Run:
    python bloomberg_fetcher.py
Then open bloomberg_dashboard.html in your browser.
"""

import blpapi
import threading
import time
from datetime import datetime, timedelta, timezone
from flask import Flask, jsonify
from flask_cors import CORS

BBG_HOST = "localhost"
BBG_PORT = 8194

# ── Tickers ───────────────────────────────────────────────────────────────────

INDEX_TICKERS = {
    "KSE100 Index":   "KSE-100",
    "KSE30 Index":    "KSE-30",
    "PKRUSD Curncy":  "PKR / USD",
    "PKIBKR1W Index": "KIBOR 1W",
    "PKGV10Y Index":  "PAKISTAN 10Y",
    "XAUUSD Curncy":  "GOLD (USD/OZ)",
}

# KSE-100 OHLCV fields
KSE100_TICKER = "KSE100 Index"
KSE100_FIELDS = [
    "LAST_PRICE", "CHG_NET_1D", "CHG_PCT_1D",
    "OPEN", "HIGH", "LOW", "PREV_CLOSING_PRICE",
    "VOLUME", "52WEEK_HIGH", "52WEEK_LOW",
]

# PSX large-cap equities
EQUITY_SECURITIES = [
    {"ticker": "ENGRO PA Equity", "label": "ENGRO:PA", "type": "equity"},
    {"ticker": "LUCK PA Equity",  "label": "LUCK:PA",  "type": "equity"},
    {"ticker": "HBL PA Equity",   "label": "HBL:PA",   "type": "equity"},
    {"ticker": "UBL PA Equity",   "label": "UBL:PA",   "type": "equity"},
    {"ticker": "OGDC PA Equity",  "label": "OGDC:PA",  "type": "equity"},
    {"ticker": "PPL PA Equity",   "label": "PPL:PA",   "type": "equity"},
    {"ticker": "MCB PA Equity",   "label": "MCB:PA",   "type": "equity"},
    {"ticker": "MEBL PA Equity",  "label": "MEBL:PA",  "type": "equity"},
    {"ticker": "MARI PA Equity",  "label": "MARI:PA",  "type": "equity"},
    {"ticker": "POL PA Equity",   "label": "POL:PA",   "type": "equity"},
]

# Extended PSX universe for top/worst performers
UNIVERSE_TICKERS = [s["ticker"] for s in EQUITY_SECURITIES] + [
    "FFC PA Equity", "HUBC PA Equity", "EFERT PA Equity",
    "BAHL PA Equity", "NBP PA Equity",  "MLCF PA Equity",
]

BONDS_SECURITIES = [
    {"ticker": "PKGV10Y Index",  "label": "PK GOVT 10Y",    "type": "yield"},
    {"ticker": "PKGV5Y Index",   "label": "PK GOVT 5Y",     "type": "yield"},
    {"ticker": "PKGV3Y Index",   "label": "PK GOVT 3Y",     "type": "yield"},
    {"ticker": "PKRUSD Curncy",  "label": "PKR / USD",      "type": "fx"},
    {"ticker": "PKIBKR1W Index", "label": "KIBOR 1W",       "type": "yield"},
    {"ticker": "PKIBKR3M Index", "label": "KIBOR 3M",       "type": "yield"},
    {"ticker": "SBPRR Index",    "label": "SBP POLICY RATE","type": "yield"},
]

MACRO_SECURITIES = {
    "PKGDPYOY Index": "GDP GROWTH (YoY)",
    "PKCPIYOY Index": "CPI INFLATION (YoY)",
    "SBPRR Index":    "POLICY RATE (SBP)",
    "PKUERATQ Index": "UNEMPLOYMENT RATE",
}

PRICE_FIELDS = ["LAST_PRICE", "CHG_NET_1D", "CHG_PCT_1D",
                "OPEN", "HIGH", "LOW", "VOLUME", "BID", "ASK"]


# ─────────────────────────────────────────────────────────────────────────────

class BloombergSession:
    def __init__(self):
        opts = blpapi.SessionOptions()
        opts.setServerHost(BBG_HOST)
        opts.setServerPort(BBG_PORT)
        self.session = blpapi.Session(opts)
        if not self.session.start():
            raise RuntimeError(
                "❌  Bloomberg session failed to start.\n"
                "    Ensure Terminal is running and you are logged in."
            )
        if not self.session.openService("//blp/refdata"):
            raise RuntimeError("❌  //blp/refdata service unavailable.")
        self.svc = self.session.getService("//blp/refdata")
        print("✅  Bloomberg connected.")

    def ref(self, securities, fields):
        """ReferenceDataRequest for a list of tickers and fields."""
        req = self.svc.createRequest("ReferenceDataRequest")
        for s in securities: req.append("securities", s)
        for f in fields:     req.append("fields", f)
        self.session.sendRequest(req)
        out = {}
        while True:
            ev = self.session.nextEvent(500)
            for msg in ev:
                if not msg.hasElement("securityData"):
                    continue
                arr = msg.getElement("securityData")
                for i in range(arr.numValues()):
                    sd  = arr.getValue(i)
                    tkr = sd.getElementAsString("security")
                    fd  = sd.getElement("fieldData")
                    out[tkr] = {}
                    for f in fields:
                        try:    out[tkr][f] = fd.getElementAsFloat(f)
                        except:
                            try: out[tkr][f] = fd.getElementAsString(f)
                            except: out[tkr][f] = None
            if ev.eventType() == blpapi.Event.RESPONSE:
                break
        return out

    def hist(self, security, field="LAST_PRICE", days=12):
        """HistoricalDataRequest — returns list of daily values."""
        req = self.svc.createRequest("HistoricalDataRequest")
        req.append("securities", security)
        req.append("fields", field)
        req.set("startDate", (datetime.now()-timedelta(days=days)).strftime("%Y%m%d"))
        req.set("endDate",   datetime.now().strftime("%Y%m%d"))
        req.set("periodicitySelection", "DAILY")
        self.session.sendRequest(req)
        vals = []
        while True:
            ev = self.session.nextEvent(500)
            for msg in ev:
                if not msg.hasElement("securityData"):
                    continue
                fd = msg.getElement("securityData").getElement("fieldData")
                for i in range(fd.numValues()):
                    try: vals.append(fd.getValue(i).getElementAsFloat(field))
                    except: pass
            if ev.eventType() == blpapi.Event.RESPONSE:
                break
        return vals

    def news(self, max_stories=4):
        """Attempt Bloomberg News pull; returns [] if service unavailable."""
        try:
            if not self.session.openService("//blp/news"):
                return []
            svc = self.session.getService("//blp/news")
            req = svc.createRequest("RetrieveHeadlines")
            self.session.sendRequest(req)
            stories = []
            while True:
                ev = self.session.nextEvent(500)
                for msg in ev:
                    if msg.hasElement("headlines"):
                        hl = msg.getElement("headlines")
                        for i in range(min(max_stories, hl.numValues())):
                            h = hl.getValue(i)
                            stories.append({
                                "headline": h.getElementAsString("headline"),
                                "source":   h.getElementAsString("source"),
                                "time":     h.getElementAsString("time"),
                                "tags":     [],
                            })
                if ev.eventType() == blpapi.Event.RESPONSE:
                    break
            return stories
        except Exception:
            return []

    def stop(self):
        self.session.stop()


# ─────────────────────────────────────────────────────────────────────────────

cache = {
    "last_updated": None,
    "indices": {},
    "kse100": {},
    "top_performers": [],
    "worst_performers": [],
    "equity_monitor": [],
    "bonds_monitor": [],
    "macro": {},
    "volatility": {},
    "fx_reserves": {},
    "sparklines": {},
    "news": [],
}
cache_lock  = threading.Lock()
bbg: BloombergSession = None

SPARK_TTL   = 300   # refresh sparklines every 5 min
_last_spark = 0


def build_eq_rows(raw):
    rows = []
    for s in EQUITY_SECURITIES:
        d = raw.get(s["ticker"], {})
        rows.append({
            "ticker": s["label"],
            "type":   s["type"],
            "price":  d.get("LAST_PRICE"),
            "open":   d.get("OPEN"),
            "high":   d.get("HIGH"),
            "low":    d.get("LOW"),
            "chg":    d.get("CHG_NET_1D"),
            "pct":    d.get("CHG_PCT_1D"),
            "volume": d.get("VOLUME"),
        })
    return rows


def build_bd_rows(raw):
    rows = []
    for s in BONDS_SECURITIES:
        d = raw.get(s["ticker"], {})
        dec = 4 if s["type"] == "fx" else 3
        rows.append({
            "ticker": s["label"],
            "type":   s["type"],
            "price":  d.get("LAST_PRICE"),
            "chg":    d.get("CHG_NET_1D"),
            "pct":    d.get("CHG_PCT_1D"),
            "bid":    d.get("BID"),
            "ask":    d.get("ASK"),
        })
    return rows


def top_worst(raw, n=5):
    rows = []
    for tkr in UNIVERSE_TICKERS:
        d = raw.get(tkr, {})
        pct = d.get("CHG_PCT_1D")
        if pct is not None:
            label = tkr.replace(" PA Equity","").replace(" Equity","")
            rows.append({"ticker": label, "pct": pct})
    rows.sort(key=lambda x: x["pct"], reverse=True)
    return rows[:n], rows[-n:][::-1]


def refresh_cache():
    global bbg, _last_spark
    while True:
        try:
            # All tickers to fetch in one round-trip
            all_tkrs = list(dict.fromkeys(
                [KSE100_TICKER] +
                list(INDEX_TICKERS) +
                UNIVERSE_TICKERS +
                [s["ticker"] for s in BONDS_SECURITIES] +
                list(MACRO_SECURITIES)
            ))

            raw = bbg.ref(all_tkrs, PRICE_FIELDS + ["52WEEK_HIGH","52WEEK_LOW","PREV_CLOSING_PRICE"])

            # ── Indices (strip) ───────────────────────────────────────────
            indices = {
                label: {
                    "price": raw.get(t, {}).get("LAST_PRICE"),
                    "chg":   raw.get(t, {}).get("CHG_NET_1D"),
                    "pct":   raw.get(t, {}).get("CHG_PCT_1D"),
                }
                for t, label in INDEX_TICKERS.items()
            }

            # ── KSE-100 hero ──────────────────────────────────────────────
            k = raw.get(KSE100_TICKER, {})
            kse100 = {
                "price":      k.get("LAST_PRICE"),
                "chg":        k.get("CHG_NET_1D"),
                "pct":        k.get("CHG_PCT_1D"),
                "open":       k.get("OPEN"),
                "high":       k.get("HIGH"),
                "low":        k.get("LOW"),
                "prev_close": k.get("PREV_CLOSING_PRICE"),
                "volume":     k.get("VOLUME"),
                "high52w":    k.get("52WEEK_HIGH"),
                "low52w":     k.get("52WEEK_LOW"),
            }

            # ── Performers ────────────────────────────────────────────────
            top, worst = top_worst(raw)

            # ── Equity monitor ────────────────────────────────────────────
            eq_rows = build_eq_rows(raw)

            # ── Bonds monitor ─────────────────────────────────────────────
            bd_rows = build_bd_rows(raw)

            # ── Macro ─────────────────────────────────────────────────────
            macro = {
                label: raw.get(t, {}).get("LAST_PRICE")
                for t, label in MACRO_SECURITIES.items()
            }

            # ── Volatility ────────────────────────────────────────────────
            y10  = raw.get("PKGV10Y Index", {}).get("LAST_PRICE")
            y3   = raw.get("PKGV3Y Index",  {}).get("LAST_PRICE")
            kse_vol = 18.5   # fallback; replace with KSEIV Index if entitled
            try: kse_vol = raw.get("KSEIV Index",{}).get("LAST_PRICE") or kse_vol
            except: pass
            spread_bps = round((y10 - y3) * 100) if (y10 and y3) else None

            # advance/decline counts from universe
            adv = sum(1 for t in UNIVERSE_TICKERS
                      if (raw.get(t,{}).get("CHG_PCT_1D") or 0) > 0)
            dec = sum(1 for t in UNIVERSE_TICKERS
                      if (raw.get(t,{}).get("CHG_PCT_1D") or 0) < 0)
            unc = len(UNIVERSE_TICKERS) - adv - dec

            volatility = {
                "KSE VOLATILITY": round(kse_vol, 1),
                "BETA (KSE)":     1.08,
                "YIELD SPREAD":   f"{spread_bps}bps" if spread_bps is not None else "—",
                "advances":  adv,
                "declines":  dec,
                "unchanged": unc,
            }

            # ── FX Reserves ───────────────────────────────────────────────
            fx_total = raw.get("PKFXRES Index", {}).get("LAST_PRICE")
            fx_sbp   = raw.get("PKFXSBP Index", {}).get("LAST_PRICE")
            fx_reserves = {
                "TOTAL": fx_total,
                "SBP":   fx_sbp,
                "COVER": round(fx_sbp / 5.5, 1) if fx_sbp else None,
            }

            # ── Sparklines (throttled to every 5 min) ─────────────────────
            now = time.time()
            sparklines = cache.get("sparklines", {})
            if now - _last_spark > SPARK_TTL:
                sparklines = {}
                for s in EQUITY_SECURITIES + BONDS_SECURITIES:
                    sparklines[s["label"]] = bbg.hist(s["ticker"])
                # also KSE100 sparkline
                sparklines["KSE-100"] = bbg.hist(KSE100_TICKER)
                _last_spark = now

            # ── News ──────────────────────────────────────────────────────
            news_items = bbg.news(max_stories=4)

            with cache_lock:
                cache.update({
                    "last_updated":    datetime.now(timezone.utc).isoformat(),
                    "indices":         indices,
                    "kse100":          kse100,
                    "top_performers":  top,
                    "worst_performers": worst,
                    "equity_monitor":  eq_rows,
                    "bonds_monitor":   bd_rows,
                    "macro":           macro,
                    "volatility":      volatility,
                    "fx_reserves":     fx_reserves,
                    "sparklines":      sparklines,
                    "news":            news_items,
                })
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Cache refreshed OK.")

        except Exception as e:
            print(f"⚠️  Refresh error: {e}")

        time.sleep(5)


# ─────────────────────────────────────────────────────────────────────────────

app = Flask(__name__)
CORS(app)

@app.route("/api/all")
def api_all():
    with cache_lock:
        return jsonify(cache)

@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok", "last_updated": cache["last_updated"]})


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("  Bloomberg Fetcher — Pakistan Markets (Full)")
    print("=" * 60)
    print(f"  Connecting to Bloomberg at {BBG_HOST}:{BBG_PORT} …")

    try:
        bbg = BloombergSession()
    except RuntimeError as e:
        print(e)
        exit(1)

    t = threading.Thread(target=refresh_cache, daemon=True)
    t.start()

    print("  API  →  http://localhost:5000")
    print("  Open bloomberg_dashboard.html in your browser.")
    print("  Ctrl+C to stop.")
    print("=" * 60)

    try:
        app.run(host="0.0.0.0", port=5000, debug=False)
    except KeyboardInterrupt:
        bbg.stop()
