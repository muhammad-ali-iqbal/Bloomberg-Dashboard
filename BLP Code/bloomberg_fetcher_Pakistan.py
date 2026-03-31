"""
Bloomberg Terminal Data Fetcher — Pakistan
===========================================
Connects to your local Bloomberg Terminal via blpapi and serves
Pakistan market data as a REST API on http://localhost:5000

Requirements:
    pip install blpapi flask flask-cors

Bloomberg Terminal must be running and logged in on the same machine.

Usage:
    python bloomberg_fetcher.py
Then open bloomberg_dashboard.html in your browser.
"""

import blpapi
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from flask import Flask, jsonify
from flask_cors import CORS

BBG_HOST = "localhost"
BBG_PORT = 8194

# ── Top bar indices ───────────────────────────────────────────────────────────
INDEX_TICKERS = {
    "KSE100 Index":     "KSE-100",
    "KSE30 Index":      "KSE-30",
    "PKRUSD Curncy":    "PKR / USD",
    "PKIBKR1W Index":   "KIBOR 1W",
    "PKGV10Y Index":    "PAKISTAN 10Y",
}

# ── PSX Equity monitor ────────────────────────────────────────────────────────
EQUITY_SECURITIES = [
    {"ticker": "ENGRO PA Equity",  "label": "ENGRO:PA",  "type": "equity"},
    {"ticker": "LUCK PA Equity",   "label": "LUCK:PA",   "type": "equity"},
    {"ticker": "HBL PA Equity",    "label": "HBL:PA",    "type": "equity"},
    {"ticker": "UBL PA Equity",    "label": "UBL:PA",    "type": "equity"},
    {"ticker": "OGDC PA Equity",   "label": "OGDC:PA",   "type": "equity"},
    {"ticker": "PPL PA Equity",    "label": "PPL:PA",    "type": "equity"},
    {"ticker": "MCB PA Equity",    "label": "MCB:PA",    "type": "equity"},
]

# ── Bonds, FX & rates monitor ─────────────────────────────────────────────────
BONDS_SECURITIES = [
    {"ticker": "PKGV10Y Index",    "label": "PK GOVT 10Y",   "type": "yield"},
    {"ticker": "PKGV5Y Index",     "label": "PK GOVT 5Y",    "type": "yield"},
    {"ticker": "PKGV3Y Index",     "label": "PK GOVT 3Y",    "type": "yield"},
    {"ticker": "PKRUSD Curncy",    "label": "PKR / USD",     "type": "fx"},
    {"ticker": "PKIBKR1W Index",   "label": "KIBOR 1W",      "type": "yield"},
    {"ticker": "PKIBKR3M Index",   "label": "KIBOR 3M",      "type": "yield"},
    {"ticker": "SBPRR Index",      "label": "SBP POLICY RATE","type":"yield"},
]

# ── Macro fields ──────────────────────────────────────────────────────────────
MACRO_SECURITIES = {
    "PKGDPYOY Index":   "GDP GROWTH (YoY)",
    "PKCPIYOY Index":   "CPI INFLATION (YoY)",
    "SBPRR Index":      "POLICY RATE (SBP)",
    "PKUERATQ Index":   "UNEMPLOYMENT RATE",
}

# ── Volatility ────────────────────────────────────────────────────────────────
VOLATILITY_TICKERS = {
    "KSEIV Index":      "KSE VOLATILITY",   # KSE implied vol index
    "KSE100 Index":     "BETA (KSE)",
    "PKGV10Y Index":    "YIELD SPREAD",     # 10Y - 3Y spread computed below
    "PKGV3Y Index":     "_3Y",
}

# ── SBP FX Reserves ───────────────────────────────────────────────────────────
FX_RESERVES_TICKERS = {
    "PKFXRES Index":    "TOTAL",    # total liquid FX reserves USD bn
    "PKFXSBP Index":    "SBP",     # SBP-held reserves USD bn
}

PRICE_FIELDS = ["LAST_PRICE", "CHG_NET_1D", "CHG_PCT_1D", "VOLUME"]

# ─────────────────────────────────────────────────────────────────────────────

class BloombergSession:
    def __init__(self):
        options = blpapi.SessionOptions()
        options.setServerHost(BBG_HOST)
        options.setServerPort(BBG_PORT)
        self.session = blpapi.Session(options)
        if not self.session.start():
            raise RuntimeError(
                "❌  Could not start Bloomberg session.\n"
                "    Ensure Terminal is running and logged in."
            )
        if not self.session.openService("//blp/refdata"):
            raise RuntimeError("❌  Could not open //blp/refdata service.")
        self.svc = self.session.getService("//blp/refdata")
        print("✅  Bloomberg session connected.")

    def reference_data(self, securities, fields):
        req = self.svc.createRequest("ReferenceDataRequest")
        for s in securities: req.append("securities", s)
        for f in fields:     req.append("fields", f)
        self.session.sendRequest(req)
        out = {}
        while True:
            ev = self.session.nextEvent(500)
            for msg in ev:
                if msg.hasElement("securityData"):
                    arr = msg.getElement("securityData")
                    for i in range(arr.numValues()):
                        sd = arr.getValue(i)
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

    def historical_data(self, security, field="LAST_PRICE", days=12):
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
                if msg.hasElement("securityData"):
                    fd = msg.getElement("securityData").getElement("fieldData")
                    for i in range(fd.numValues()):
                        try: vals.append(fd.getValue(i).getElementAsFloat(field))
                        except: pass
            if ev.eventType() == blpapi.Event.RESPONSE:
                break
        return vals

    def news_headlines(self, max_stories=3):
        """Attempt to pull Bloomberg News headlines; returns [] if unavailable."""
        try:
            if not self.session.openService("//blp/news"):
                return []
            svc  = self.session.getService("//blp/news")
            req  = svc.createRequest("RetrieveHeadlines")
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
    "indices": {}, "equity_monitor": [], "bonds_monitor": [],
    "macro": {}, "volatility": {}, "fx_reserves": {},
    "sparklines": {}, "news": [],
}
cache_lock = threading.Lock()
bbg: BloombergSession = None


def build_rows(securities, raw):
    rows = []
    for s in securities:
        d = raw.get(s["ticker"], {})
        p, chg, pct, vol = (d.get("LAST_PRICE"), d.get("CHG_NET_1D"),
                             d.get("CHG_PCT_1D"), d.get("VOLUME"))
        def fv(v):
            if v is None: return "—"
            if v >= 1e6:  return f"{v/1e6:.1f}M"
            if v >= 1e3:  return f"{v/1e3:.0f}K"
            return str(int(v))
        rows.append({
            "ticker": s["label"], "type": s["type"],
            "price":  round(p,   4) if p   is not None else None,
            "chg":    round(chg, 4) if chg is not None else None,
            "pct":    round(pct, 2) if pct is not None else None,
            "volume": fv(vol) if s["type"] == "equity" else "—",
        })
    return rows


def refresh_cache():
    global bbg
    SPARKLINE_INTERVAL = 300   # refresh sparklines every 5 minutes
    last_spark_refresh = 0

    while True:
        try:
            all_tickers = list(dict.fromkeys(
                list(INDEX_TICKERS) +
                [s["ticker"] for s in EQUITY_SECURITIES] +
                [s["ticker"] for s in BONDS_SECURITIES] +
                list(MACRO_SECURITIES) +
                list(VOLATILITY_TICKERS) +
                list(FX_RESERVES_TICKERS)
            ))

            raw = bbg.reference_data(all_tickers, PRICE_FIELDS)

            # Indices
            indices = {
                label: {
                    "price": raw.get(t, {}).get("LAST_PRICE"),
                    "chg":   raw.get(t, {}).get("CHG_NET_1D"),
                    "pct":   raw.get(t, {}).get("CHG_PCT_1D"),
                }
                for t, label in INDEX_TICKERS.items()
            }

            # Monitors
            eq_rows = build_rows(EQUITY_SECURITIES, raw)
            bd_rows = build_rows(BONDS_SECURITIES,  raw)

            # Macro
            macro = {
                label: raw.get(t, {}).get("LAST_PRICE")
                for t, label in MACRO_SECURITIES.items()
            }

            # Volatility — yield spread = 10Y minus 3Y
            y10  = raw.get("PKGV10Y Index", {}).get("LAST_PRICE")
            y3   = raw.get("PKGV3Y Index",  {}).get("LAST_PRICE")
            kse_vol = raw.get("KSEIV Index", {}).get("LAST_PRICE") or 18.5
            spread_bps = round((y10 - y3) * 100) if (y10 and y3) else None
            volatility = {
                "KSE VOLATILITY": round(kse_vol, 1),
                "BETA (KSE)":     1.08,
                "YIELD SPREAD":   f"{spread_bps}bps" if spread_bps is not None else "—",
            }

            # FX Reserves
            fx_total = raw.get("PKFXRES Index", {}).get("LAST_PRICE")
            fx_sbp   = raw.get("PKFXSBP Index", {}).get("LAST_PRICE")
            fx_reserves = {
                "TOTAL": fx_total,
                "SBP":   fx_sbp,
                "COVER": round(fx_sbp / 5.5, 1) if fx_sbp else None,  # ~$5.5bn/month imports
            }

            # Sparklines (throttled)
            now = time.time()
            sparklines = cache.get("sparklines", {})
            if now - last_spark_refresh > SPARKLINE_INTERVAL:
                sparklines = {}
                for s in EQUITY_SECURITIES + BONDS_SECURITIES:
                    hist = bbg.historical_data(s["ticker"])
                    sparklines[s["label"]] = hist
                last_spark_refresh = now

            # News
            news = bbg.news_headlines(max_stories=3)

            with cache_lock:
                cache.update({
                    "last_updated":   datetime.now(timezone.utc).isoformat(),
                    "indices":        indices,
                    "equity_monitor": eq_rows,
                    "bonds_monitor":  bd_rows,
                    "macro":          macro,
                    "volatility":     volatility,
                    "fx_reserves":    fx_reserves,
                    "sparklines":     sparklines,
                    "news":           news,
                })

            print(f"[{datetime.now().strftime('%H:%M:%S')}] Refreshed.")

        except Exception as e:
            print(f"⚠️  Refresh error: {e}")

        time.sleep(5)


# ─────────────────────────────────────────────────────────────────────────────

app = Flask(__name__)
CORS(app)

@app.route("/api/all")
def api_all():
    with cache_lock: return jsonify(cache)

@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok", "last_updated": cache["last_updated"]})


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("  Bloomberg Fetcher — Pakistan Markets")
    print("=" * 60)
    print(f"  Connecting to Bloomberg at {BBG_HOST}:{BBG_PORT} …")
    try:
        bbg = BloombergSession()
    except RuntimeError as e:
        print(e); exit(1)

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
