#!/usr/bin/env python3
"""
Nifty 50 Opening Range Theory - algo.

The rule (Harshal's, final version):
  * Nifty 50, 5-minute candles, IST.
  * Opening range 09:15-09:30. Mark the high and the low.
  * Sweep of the high: the first candle that trades above the range high is the
    sweep candle. Entry when price later trades back down to that candle's low.
    Short, selling calls. Mirror for a sweep of the low, selling puts.
  * The sweep is never cancelled if price closes back inside the range.
  * Strike: on the current expiry, the strike whose premium is nearest Rs 100
    (next expiry when today is expiry day).
  * Hedge: same expiry and side, the strike nearest Rs 10 premium.
  * Stop: Rs 900 = 13.85 premium points on a lot of 65. Target 1.5x the risk.
  * One trade a day, the first qualifying signal. Close everything at 15:00.
  * A bar that touches both stop and target counts as the stop.

Modes:
  signal  (default) watches the session and prints what the rule would do.
          Places nothing. Needs only the Kotak API token, never a session.
  live    places the orders. Only with --live, and only with a session file
          that he created himself by logging in on his own machine. There is
          no config key that can switch this on.

Honest note: nine years of testing this rule came out negative after costs.
Read the README before running it with money. Nothing here is advice.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
INDEX_NEO = "nse_cm|Nifty 50"
DEFAULT_BASE = "https://mis.kotaksecurities.com"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

DEFAULTS = {
    "lot": 65,
    "strike_premium_target": 100.0,
    "hedge_premium_target": 10.0,
    "stop_rupees": 900.0,
    "target_r": 1.5,
    "delta": 0.35,
    "product": "MIS",
    "order_type": "L",
    "slippage": 0.50,
    "poll_seconds": 20,
    "chain_count": 80,
    "stale_minutes": 6,
    "log_dir": "~/.orb_algo",
    "base_url": DEFAULT_BASE,
}

# A config file must never be able to arm live trading.
FORBIDDEN_CONFIG_KEYS = ("mode", "live", "place_orders", "orders", "enable_live", "trade")


class AlgoError(Exception):
    """Anything the operator needs to read and act on."""


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def load_config(path):
    cfg = dict(DEFAULTS)
    if not path:
        return cfg
    if not os.path.exists(path):
        raise AlgoError("config file not found: %s" % path)
    with open(path) as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise AlgoError("config file must be a JSON object")
    bad = [k for k in raw if k.lower() in FORBIDDEN_CONFIG_KEYS]
    if bad:
        raise AlgoError(
            "config file may not set %s. Live trading is armed only by the "
            "--live command line flag, never by a file." % ", ".join(sorted(bad))
        )
    unknown = [k for k in raw if k not in DEFAULTS]
    if unknown:
        raise AlgoError("unknown config keys: %s" % ", ".join(sorted(unknown)))
    cfg.update(raw)
    return cfg


def resolve_paths(cfg):
    cfg["log_dir"] = os.path.expanduser(str(cfg["log_dir"]))
    os.makedirs(cfg["log_dir"], exist_ok=True)
    return cfg


def read_token(args):
    if args.token_file:
        p = os.path.expanduser(args.token_file)
        if not os.path.exists(p):
            raise AlgoError("token file not found: %s" % p)
        tok = open(p).read().strip()
    else:
        tok = (os.environ.get("KOTAK_ACCESS_TOKEN") or "").strip()
    if not tok:
        raise AlgoError(
            "no API token. Put the access token from the Kotak Neo app in a file "
            "and pass --token-file, or set KOTAK_ACCESS_TOKEN. The token alone is "
            "enough for market data; it cannot place an order."
        )
    return tok


# --------------------------------------------------------------------------
# http
# --------------------------------------------------------------------------

def http_json(url, method="GET", headers=None, body=None, form_jdata=False, timeout=25):
    hdrs = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json",
    }
    hdrs.update(headers or {})
    data = None
    if body is not None:
        if form_jdata:
            # Kotak's order endpoints take the JSON payload form-encoded in jData.
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            data = urllib.parse.urlencode({"jData": json.dumps(body)}).encode()
        else:
            hdrs["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        if exc.code in (301, 302, 303, 307, 308):
            raise AlgoError(
                "HTTP %d redirect from %s. Kotak's WAF answers like this when the "
                "User-Agent looks like a script. This build sends a browser "
                "User-Agent; if you still see this, check the URL and that you are "
                "not behind a proxy that rewrites requests." % (exc.code, url)
            )
        if exc.code in (401, 403):
            raise AlgoError(
                "HTTP %d from %s. The API token is wrong or expired, or (for an "
                "order) the session is dead. Get a fresh token from the Kotak Neo "
                "app. Body: %s" % (exc.code, url, raw[:300])
            )
        if exc.code == 429:
            raise AlgoError(
                "HTTP 429 from %s: rate limited. The historical endpoint allows "
                "about one call a second; raise --poll." % url
            )
        raise AlgoError("HTTP %d from %s: %s" % (exc.code, url, raw[:400]))
    except urllib.error.URLError as exc:
        raise AlgoError("network error reaching %s: %s" % (url, exc))
    try:
        return json.loads(raw)
    except ValueError:
        raise AlgoError("non-JSON response from %s: %s" % (url, raw[:300]))


class KotakData:
    """Market data on the API token alone. Never needs a session."""

    def __init__(self, token, base_url=DEFAULT_BASE, min_gap=1.05):
        self.token = token
        self.base = base_url.rstrip("/")
        self.min_gap = min_gap
        self._last = 0.0

    def _pace(self):
        wait = self.min_gap - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _get(self, path, params=None):
        self._pace()
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return http_json(url, headers={"Authorization": self.token})

    def expiries(self, underlying="NIFTY", exchange="nse_fo"):
        d = self._get(
            "/market-data/1.0/watchlist/expiries",
            {"underlying": underlying, "exchange": exchange},
        )
        rows = d.get("expiries") or (d.get("data") or {}).get("expiries") or []
        out = []
        for r in rows:
            if isinstance(r, str):
                out.append(r)
            elif isinstance(r, dict):
                v = r.get("expiry") or r.get("expiryDate") or r.get("date")
                if v:
                    out.append(str(v)[:10])
        if not out:
            raise AlgoError("no expiries returned for %s: %s" % (underlying, str(d)[:300]))
        return sorted(out)

    def chain(self, expiry, count=80, underlying="NIFTY"):
        d = self._get(
            "/market-data/1.0/watchlist/option-chain",
            {
                "exchange": "nse_fo",
                "underlying": underlying,
                "expiry": expiry,
                "instrument_type": "option",
                "count": count,
            },
        )
        # The live response is NOT wrapped in .data; older builds were.
        root = d.get("data") if isinstance(d.get("data"), dict) else d
        calls = root.get("call") or root.get("calls") or []
        puts = root.get("put") or root.get("puts") or []
        spot = None
        s = root.get("spot")
        if isinstance(s, dict):
            spot = _num(s.get("ltp") or s.get("lastPrice") or s.get("c"))
        elif s is not None:
            spot = _num(s)
        lot = None
        cd = root.get("common_data") or {}
        if isinstance(cd, dict):
            lot = _num(cd.get("mktLot"))
        return {
            "calls": [_leg(r) for r in calls],
            "puts": [_leg(r) for r in puts],
            "spot": spot,
            "lot": lot,
            "expiry": expiry,
        }

    def candles(self, neo_symbol, day):
        d = self._get(
            "/market-data/1.0/historical/details",
            {
                "neosymbol": neo_symbol,
                "fromdate": day,
                "todate": day,
                "interval": "1min",
            },
        )
        rows = (d.get("data") or {}).get("candles")
        if rows is None:
            rows = d.get("candles") or []
        out = []
        for r in rows:
            # Rows are positional: [timestamp, o, h, l, c, volume(, oi)].
            # Six fields in practice, seven in the docs. Take the first five.
            if not isinstance(r, (list, tuple)) or len(r) < 5:
                continue
            ts = str(r[0])
            o, h, l, c = _num(r[1]), _num(r[2]), _num(r[3]), _num(r[4])
            if None in (o, h, l, c):
                continue
            hhmm = ts[11:16] if "T" in ts else ts[8:10] + ":" + ts[10:12]
            out.append({"t": hhmm, "o": o, "h": h, "l": l, "c": c})
        return out

    def quote(self, neo_symbol, quote_type="ltp"):
        path = "/script-details/1.0/quotes/neosymbol/%s/%s" % (
            urllib.parse.quote(neo_symbol, safe=""),
            quote_type,
        )
        d = self._get(path)
        rows = d if isinstance(d, list) else (d.get("data") or [])
        if not rows:
            raise AlgoError("empty quote for %s: %s" % (neo_symbol, str(d)[:200]))
        q = rows[0]
        return q


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _leg(row):
    inst = row.get("inst") or {}
    quote = row.get("quote") or {}
    strike = _num(inst.get("strkPrc"))
    ltp = _num(quote.get("ltp"))
    return {
        "strike": strike,
        "neo": inst.get("neoSymbol"),
        "symbol": inst.get("symbol"),
        "type": inst.get("optType"),
        "ltp": ltp,
        # quote.c is the PREVIOUS close, not today's. Kept only for reference.
        "prev_close": _num(quote.get("c")),
        "oi": _num((row.get("oi") or {}).get("open_int") or (row.get("oi") or {}).get("oi")),
    }


# --------------------------------------------------------------------------
# orders (live mode only)
# --------------------------------------------------------------------------

class KotakOrders:
    """Order placement. Needs a session that only he can create.

    A session is the pair (sid, auth) that Kotak's TOTP login + MPIN validation
    return. This class never asks for a mobile number, MPIN or TOTP: it reads a
    session file that make_session.py wrote on his own machine, from his own
    whitelisted static IP.
    """

    def __init__(self, token, session, base_url=DEFAULT_BASE, max_orders=6):
        self.token = token
        self.sid = session["sid"]
        self.auth = session["auth"]
        self.base = (session.get("base_url") or base_url).rstrip("/")
        self.placed = 0
        self.max_orders = max_orders

    @staticmethod
    def load_session(path):
        if not path:
            raise AlgoError(
                "live mode needs --session-file.\n"
                "The TOTP login and MPIN validation have to happen on your own "
                "machine, from your own whitelisted IP; this program will not do "
                "them for you. Run make_session.py there, then pass the file it "
                "writes."
            )
        p = os.path.expanduser(path)
        if not os.path.exists(p):
            raise AlgoError(
                "no session file at %s.\n"
                "Live mode will not run without one, and this program cannot "
                "create one: the TOTP login and MPIN validation have to happen "
                "on your own machine, from your own whitelisted IP. Run\n"
                "  python3 make_session.py\n"
                "on that machine, then pass --session-file." % p
            )
        try:
            s = json.load(open(p))
        except ValueError as exc:
            raise AlgoError("session file is not valid JSON (%s)" % exc)
        missing = [k for k in ("sid", "auth") if not s.get(k)]
        if missing:
            raise AlgoError("session file is missing %s" % ", ".join(missing))
        return s

    def _headers(self):
        return {
            "Authorization": self.token,
            "Sid": self.sid,
            "Auth": self.auth,
        }

    def probe(self):
        """Read-only check that the session is alive. No order is sent."""
        d = http_json(self.base + "/quick/user/limits", headers=self._headers())
        if not isinstance(d, dict) or (d.get("stCode") not in (None, 200) and "data" not in d):
            raise AlgoError("session check failed: %s" % str(d)[:300])
        return d

    def place(self, trading_symbol, side, qty, price, order_type="L",
              product="MIS", trigger_price="0", tag=None):
        if self.placed >= self.max_orders:
            raise AlgoError(
                "refusing to send more than %d orders in one run" % self.max_orders
            )
        body = {
            "am": "NO",
            "dq": "0",
            "es": "nse_fo",
            "mp": "0",
            "pc": product,
            "pr": "%.2f" % float(price),
            "pt": order_type,
            "qt": str(int(qty)),
            "rt": "DAY",
            "tp": str(trigger_price),
            "ts": trading_symbol,
            "tt": side,
            "os": "NEOTRADEAPI",
        }
        if tag:
            body["ig"] = tag
        d = http_json(
            self.base + "/quick/order/rule/ms/place",
            method="POST",
            headers=self._headers(),
            body=body,
            form_jdata=True,
        )
        self.placed += 1
        ok = isinstance(d, dict) and str(d.get("stat", "")).lower() in ("ok", "success")
        if not ok:
            raise AlgoError("order rejected for %s: %s" % (trading_symbol, str(d)[:400]))
        return d


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------

def resample_5min(one_min):
    """1-minute bars -> 5-minute bars starting 09:15."""
    out = []
    cur = None
    for b in one_min:
        hh, mm = int(b["t"][:2]), int(b["t"][3:5])
        minute = hh * 60 + mm
        bucket = (minute - (9 * 60 + 15)) // 5
        if bucket < 0:
            continue
        if cur is None or cur["bucket"] != bucket:
            cur = {
                "bucket": bucket,
                "t": b["t"],
                "o": b["o"],
                "h": b["h"],
                "l": b["l"],
                "c": b["c"],
            }
            out.append(cur)
        else:
            cur["h"] = max(cur["h"], b["h"])
            cur["l"] = min(cur["l"], b["l"])
            cur["c"] = b["c"]
    return out


def evaluate(bars5, stop_points=None, target_points=None, delta=0.35, stop_rupees=900.0, target_r=1.5):
    """Run the rule over a list of 5-minute bars. Pure function, no state.

    Returns a dict with whatever the bars support: the opening range, the sweep
    candle, the entry, and (index-side) the stop/target and which was hit.
    """
    ev = {"bars": len(bars5), "orh": None, "orl": None, "range": None,
          "sweep": None, "entry": None, "exit": None}
    if len(bars5) < 4:
        return ev
    first = bars5[:3]
    orh = max(b["h"] for b in first)
    orl = min(b["l"] for b in first)
    ev.update({"orh": round(orh, 2), "orl": round(orl, 2), "range": round(orh - orl, 2)})

    up = None    # (index, level)
    down = None
    for i, b in enumerate(bars5):
        if i < 3:
            continue
        if up is None and b["h"] > orh:
            up = (i, b["l"], b["t"])
        if down is None and b["l"] < orl:
            down = (i, b["h"], b["t"])
        if ev["entry"] is not None:
            continue
        # Entry is a touch of the sweep candle's far extreme, in a later bar.
        if up and i > up[0] and b["l"] <= up[1]:
            ev["entry"] = {"side": "call", "price": round(up[1], 2), "t": b["t"],
                           "sweep_t": up[2], "bar": i}
        elif down and i > down[0] and b["h"] >= down[1]:
            ev["entry"] = {"side": "put", "price": round(down[1], 2), "t": b["t"],
                           "sweep_t": down[2], "bar": i}
        if ev["entry"]:
            continue

    if up:
        ev["sweep"] = {"side": "call", "t": up[2], "level": round(up[1], 2)}
    elif down:
        ev["sweep"] = {"side": "put", "t": down[2], "level": round(down[1], 2)}
    if up and down:
        ev["sweep"] = {"side": "both", "up": {"t": up[2], "level": round(up[1], 2)},
                       "down": {"t": down[2], "level": round(down[1], 2)}}

    # Index-side stop and target, the way the daily log tracks them.
    sp = stop_points if stop_points is not None else (stop_rupees / 65.0 / delta)
    tp = target_points if target_points is not None else sp * target_r
    ev["index_stop_points"] = round(sp, 2)
    ev["index_target_points"] = round(tp, 2)
    if ev["entry"]:
        e = ev["entry"]
        sign = 1 if e["side"] == "call" else -1
        e["index_stop"] = round(e["price"] + sign * sp, 2)
        e["index_target"] = round(e["price"] - sign * tp, 2)
        for b in bars5[e["bar"]:]:
            if sign == 1:
                if b["h"] >= e["index_stop"]:
                    ev["exit"] = {"reason": "stop", "t": b["t"], "px": e["index_stop"]}
                    break
                if b["l"] <= e["index_target"]:
                    ev["exit"] = {"reason": "target", "t": b["t"], "px": e["index_target"]}
                    break
            else:
                if b["l"] <= e["index_stop"]:
                    ev["exit"] = {"reason": "stop", "t": b["t"], "px": e["index_stop"]}
                    break
                if b["h"] >= e["index_target"]:
                    ev["exit"] = {"reason": "target", "t": b["t"], "px": e["index_target"]}
                    break
        if ev["exit"] is None and bars5 and bars5[-1]["t"] >= "15:00":
            ev["exit"] = {"reason": "time", "t": "15:00", "px": bars5[-1]["c"]}
    return ev


def choose_expiry(expiries, today):
    """Current expiry, or the next one when today is expiry day."""
    today = str(today)
    future = [e for e in expiries if e > today]
    if not future:
        raise AlgoError("no expiry after %s in %s" % (today, expiries))
    return future[0]


def pick_strikes(chain, side, cfg):
    """Sold leg nearest the premium target, hedge nearest the hedge target."""
    pool = chain["calls"] if side == "call" else chain["puts"]
    pool = [p for p in pool if p["strike"] is not None and p["ltp"] and p["ltp"] > 0]
    if not pool:
        raise AlgoError("option chain has no usable %s strikes" % side)
    spot = chain.get("spot")
    if side == "call":
        otm = [p for p in pool if spot is None or p["strike"] >= spot]
    else:
        otm = [p for p in pool if spot is None or p["strike"] <= spot]
    pool = otm or pool
    target = float(cfg["strike_premium_target"])
    sold = min(pool, key=lambda p: abs(p["ltp"] - target))
    if side == "call":
        further = [p for p in pool if p["strike"] > sold["strike"]]
    else:
        further = [p for p in pool if p["strike"] < sold["strike"]]
    hedge = None
    if further:
        hedge = min(further, key=lambda p: abs(p["ltp"] - float(cfg["hedge_premium_target"])))
    return sold, hedge


def premium_levels(entry_premium, cfg):
    stop_points = float(cfg["stop_rupees"]) / float(cfg["lot"])
    target_points = stop_points * float(cfg["target_r"])
    return {
        "stop_points": round(stop_points, 2),
        "target_points": round(target_points, 2),
        "stop_level": round(entry_premium + stop_points, 2),
        "target_level": round(entry_premium - target_points, 2),
    }


# --------------------------------------------------------------------------
# live feed for the index
# --------------------------------------------------------------------------

def hhmm_now(now=None):
    now = now or datetime.now(IST)
    return now.strftime("%H:%M")


def minutes_since(hhmm, now=None):
    now = now or datetime.now(IST)
    h, m = int(hhmm[:2]), int(hhmm[3:5])
    ref = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return (now - ref).total_seconds() / 60.0


class IndexFeed:
    """Today's index bars.

    Preferred source is Kotak's 1-minute candle endpoint, the same one the daily
    log uses, because it gives real OHLC. If that feed lags more than
    stale_minutes behind the clock during the session, this switches to polling
    the quote endpoint and building bars from the ticks, and says so once.
    """

    def __init__(self, data, cfg, today):
        self.data = data
        self.cfg = cfg
        self.today = str(today)
        self.mode = cfg.get("feed", "auto")
        self.seed = []
        self.ticks = {}
        self.last_candle = None
        self.announced = False

    def _switch_to_quote(self, why):
        if self.mode == "quote":
            return
        if self.mode == "historical":
            raise AlgoError("candle feed is stale (%s) and --feed historical forbids the fallback" % why)
        self.mode = "quote"
        if not self.announced:
            print("[feed] %s - switching to quote polling for the rest of the session." % why)
            self.announced = True

    def bars(self):
        now = datetime.now(IST)
        if self.mode in ("auto", "historical"):
            rows = self.data.candles(INDEX_NEO, self.today)
            if rows:
                assert_positive(rows, INDEX_NEO)
                self.seed = rows
                self.last_candle = rows[-1]["t"]
                lag = minutes_since(rows[-1]["t"], now)
                if self.mode == "auto" and lag > float(self.cfg["stale_minutes"]) and hhmm_now(now) > "09:25":
                    self._switch_to_quote("newest candle %s is %.0f minutes old" % (rows[-1]["t"], lag))
                elif self.mode == "historical":
                    return merge_bars(rows, self.ticks)
                else:
                    return merge_bars(rows, self.ticks)
            elif self.mode == "historical":
                raise AlgoError("no candles for %s yet" % self.today)
            else:
                self._switch_to_quote("no candles for today yet")

        # quote mode
        q = self.data.quote(INDEX_NEO, "ltp")
        px = _num(q.get("ltp"))
        if px is None or px <= 0:
            raise AlgoError(
                "index quote came back as %r. Kotak returns a successful empty "
                "row for some symbol forms, so a zero price is a failure, not a "
                "price." % (q.get("ltp"),)
            )
        t = hhmm_now(now)
        b = self.ticks.get(t)
        if b is None:
            self.ticks[t] = {"t": t, "o": px, "h": px, "l": px, "c": px}
        else:
            b["h"] = max(b["h"], px)
            b["l"] = min(b["l"], px)
            b["c"] = px
        return merge_bars(self.seed, self.ticks)


def merge_bars(seed, ticks):
    by_t = {b["t"]: dict(b) for b in seed}
    for t, b in ticks.items():
        if t in by_t:
            s = by_t[t]
            by_t[t] = {"t": t, "o": s["o"], "h": max(s["h"], b["h"]),
                       "l": min(s["l"], b["l"]), "c": b["c"]}
        else:
            by_t[t] = dict(b)
    return [by_t[t] for t in sorted(by_t)]


def assert_positive(rows, what):
    bad = [r for r in rows[-5:] if r["c"] <= 0 or r["h"] <= 0]
    if bad:
        raise AlgoError(
            "%s returned zero or negative prices in its newest bars (%s). Treat "
            "this as a data failure, not a market print." % (what, bad[-1])
        )


def complete_5min(bars5, now_hhmm):
    out = []
    for b in bars5:
        h, m = int(b["t"][:2]), int(b["t"][3:5])
        end = h * 60 + m + 5
        now_h, now_m = int(now_hhmm[:2]), int(now_hhmm[3:5])
        if end <= now_h * 60 + now_m:
            out.append(b)
    return out


def find_sweep(bars5):
    """First candle trading outside the opening range, either side."""
    if len(bars5) < 4:
        return None
    orh = max(b["h"] for b in bars5[:3])
    orl = min(b["l"] for b in bars5[:3])
    for i, b in enumerate(bars5):
        if i < 3:
            continue
        if b["h"] > orh:
            return {"side": "call", "level": b["l"], "t": b["t"], "bar": i, "orh": orh, "orl": orl}
        if b["l"] < orl:
            return {"side": "put", "level": b["h"], "t": b["t"], "bar": i, "orh": orh, "orl": orl}
    return {"side": None, "orh": orh, "orl": orl}


def touch(one_min, sweep, now_hhmm):
    """First 1-minute bar after the sweep candle that touches its far extreme."""
    if not sweep or not sweep.get("side"):
        return None
    h, m = int(sweep["t"][:2]), int(sweep["t"][3:5])
    end = "%02d:%02d" % divmod(h * 60 + m + 5, 60)
    for b in one_min:
        if b["t"] < end or b["t"] > now_hhmm:
            continue
        if sweep["side"] == "call" and b["l"] <= sweep["level"]:
            return {"side": "call", "price": sweep["level"], "t": b["t"], "sweep": sweep}
        if sweep["side"] == "put" and b["h"] >= sweep["level"]:
            return {"side": "put", "price": sweep["level"], "t": b["t"], "sweep": sweep}
    return None


# --------------------------------------------------------------------------
# logging and state
# --------------------------------------------------------------------------

class Journal:
    def __init__(self, log_dir, today):
        self.dir = log_dir
        self.path = os.path.join(log_dir, "orb-%s.jsonl" % today)
        self.state_path = os.path.join(log_dir, "state-%s.json" % today)

    def say(self, msg):
        line = "[%s] %s" % (datetime.now(IST).strftime("%H:%M:%S"), msg)
        print(line, flush=True)

    def event(self, kind, **fields):
        row = {"ts": datetime.now(IST).isoformat(timespec="seconds"), "event": kind}
        row.update(fields)
        with open(self.path, "a") as fh:
            fh.write(json.dumps(row) + "\n")

    def load_state(self):
        if os.path.exists(self.state_path):
            try:
                return json.load(open(self.state_path))
            except ValueError:
                pass
        return {"traded": False, "trade": None}

    def save_state(self, state):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(state, fh, indent=2)
        os.replace(tmp, self.state_path)


# --------------------------------------------------------------------------
# the session runner
# --------------------------------------------------------------------------

def describe_strikes(side, sold, hedge, cfg):
    out = []
    out.append("SELL the %s %s at %.2f" % (fmt_strike(sold["strike"]), side.upper(), sold["ltp"]))
    if hedge:
        out.append("BUY the %s %s at %.2f" % (fmt_strike(hedge["strike"]), side.upper(), hedge["ltp"]))
    return "; ".join(out)


def fmt_strike(v):
    return "%d" % round(v) if v is not None else "?"


def open_trade(cfg, data, entry, journal, orders=None, live=False):
    today = str(datetime.now(IST).date())
    expiries = data.expiries()
    expiry = choose_expiry(expiries, today)
    chain = data.chain(expiry, int(cfg["chain_count"]))
    if not chain.get("spot"):
        q = data.quote(INDEX_NEO, "ltp")
        chain["spot"] = _num(q.get("ltp"))
    sold, hedge = pick_strikes(chain, entry["side"], cfg)
    if hedge is None:
        chain = data.chain(expiry, max(200, int(cfg["chain_count"])))
        sold, hedge = pick_strikes(chain, entry["side"], cfg)
    if hedge is None:
        raise AlgoError("no hedge strike found near Rs %s premium" % cfg["hedge_premium_target"])

    sold_px, hedge_px = sold["ltp"], hedge["ltp"]
    credit = sold_px - hedge_px
    levels = premium_levels(sold_px, cfg)
    qty = int(cfg["lot"])

    trade = {
        "date": today, "side": entry["side"], "expiry": expiry,
        "entry_time": entry["t"], "entry_index": entry["price"],
        "sweep_t": entry["sweep"]["t"], "orh": entry["sweep"].get("orh"),
        "orl": entry["sweep"].get("orl"),
        "sold": sold, "hedge": hedge, "qty": qty,
        "sold_entry": sold_px, "hedge_entry": hedge_px, "credit": round(credit, 2),
        "stop_level": levels["stop_level"], "target_level": levels["target_level"],
        "stop_points": levels["stop_points"], "target_points": levels["target_points"],
        "status": "open", "orders": [],
    }

    journal.say("=" * 66)
    journal.say("SIGNAL  %s  %s IST  NIFTY %s" % (today, entry["t"], fmt(entry["price"])))
    journal.say("Sweep of the opening range %s (%.2f / %.2f). Sweep candle %s, %s %.2f." % (
        "high" if entry["side"] == "call" else "low",
        trade["orh"] or 0, trade["orl"] or 0, entry["sweep"]["t"],
        "low" if entry["side"] == "call" else "high", entry["sweep"]["level"]))
    journal.say("Direction: short %s. Expiry %s." % (
        "calls" if entry["side"] == "call" else "puts", expiry))
    journal.say(describe_strikes(entry["side"], sold, hedge, cfg))
    journal.say("Credit %.2f points. Stop %.2f on the sold leg (+%.2f), target %.2f (-%.2f)." % (
        credit, levels["stop_level"], levels["stop_points"],
        levels["target_level"], levels["target_points"]))
    journal.say("Risk about Rs %d, target about Rs %d on %d units." % (
        round(levels["stop_points"] * qty), round(levels["target_points"] * qty), qty))
    journal.say("Index stop equivalent %.2f (%.2f points at delta %.2f)." % (
        entry["price"] + (1 if entry["side"] == "call" else -1) * (levels["stop_points"] / float(cfg["delta"])),
        levels["stop_points"] / float(cfg["delta"]), float(cfg["delta"])))

    if live:
        journal.say("LIVE MODE - sending the two entry orders.")
        slip = float(cfg["slippage"])
        for leg, side_tx, px in ((sold, "S", sold_px - slip), (hedge, "B", hedge_px + slip)):
            resp = orders.place(leg["symbol"], side_tx, qty, px,
                                order_type=cfg["order_type"], product=cfg["product"],
                                tag="orb-entry")
            trade["orders"].append({"leg": side_tx, "symbol": leg["symbol"],
                                    "order": resp.get("nOrdNo"), "stat": resp.get("stat")})
            journal.say("order %s %s %s -> %s" % (side_tx, leg["symbol"], "%.2f" % px, resp.get("nOrdNo")))
    else:
        journal.say("Signal mode. Nothing was sent. Orders would be:")
        journal.say("  SELL %s x%d at about %.2f" % (sold["symbol"], qty, sold_px - float(cfg["slippage"])))
        journal.say("  BUY  %s x%d at about %.2f" % (hedge["symbol"], qty, hedge_px + float(cfg["slippage"])))
    journal.say("=" * 66)
    journal.event("entry", **{k: v for k, v in trade.items() if k not in ("sold", "hedge", "orders")})
    return trade


def fmt(v):
    return "{:,.2f}".format(v)


def leg_price(data, leg):
    q = data.quote(leg["neo"], "ltp")
    px = _num(q.get("ltp"))
    if px is None or px <= 0:
        raise AlgoError("premium for %s came back as %r" % (leg["symbol"], q.get("ltp")))
    return px


def close_trade(cfg, data, trade, reason, journal, orders=None, live=False, px=None):
    sold_px = px if px is not None else leg_price(data, trade["sold"])
    hedge_px = leg_price(data, trade["hedge"])
    collected = (trade["sold_entry"] - sold_px) + (hedge_px - trade["hedge_entry"])
    rupees = collected * trade["qty"]
    trade.update({
        "status": "closed", "exit_reason": reason,
        "exit_time": hhmm_now(), "sold_exit": round(sold_px, 2),
        "hedge_exit": round(hedge_px, 2), "collected": round(collected, 2),
        "rupees": round(rupees),
    })
    journal.say("-" * 66)
    journal.say("EXIT (%s) %s IST. Sold leg %.2f, hedge %.2f." % (reason, trade["exit_time"], sold_px, hedge_px))
    journal.say("Collected %.2f points, Rs %d on %d units." % (collected, round(rupees), trade["qty"]))
    journal.say("-" * 66)
    if live and orders:
        slip = float(cfg["slippage"])
        for leg, side_tx, p in ((trade["sold"], "B", sold_px + slip), (trade["hedge"], "S", hedge_px - slip)):
            resp = orders.place(leg["symbol"], side_tx, trade["qty"], p,
                                order_type=cfg["order_type"], product=cfg["product"], tag="orb-exit")
            trade["orders"].append({"leg": side_tx, "symbol": leg["symbol"],
                                    "order": resp.get("nOrdNo"), "stat": resp.get("stat")})
            journal.say("order %s %s -> %s" % (side_tx, leg["symbol"], resp.get("nOrdNo")))
    journal.event("exit", **{k: v for k, v in trade.items() if k not in ("sold", "hedge", "orders")})
    return trade


def wait_for_open(journal):
    now = datetime.now(IST)
    if now.weekday() >= 5:
        raise AlgoError("today is a %s. NSE is closed." % now.strftime("%A"))
    open_t = now.replace(hour=9, minute=15, second=0, microsecond=0)
    if now < open_t:
        journal.say("Waiting for the 09:15 open (%.0f minutes)." % ((open_t - now).total_seconds() / 60))
        while datetime.now(IST) < open_t:
            time.sleep(min(30, max(1, (open_t - datetime.now(IST)).total_seconds())))
    close_t = now.replace(hour=15, minute=0, second=0, microsecond=0)
    if datetime.now(IST) >= close_t:
        raise AlgoError("the 15:00 close has passed. Nothing to do today. Use --replay for a past day.")


def run_session(cfg, data, journal, orders=None, live=False):
    today = datetime.now(IST).date()
    state = journal.load_state()
    if state.get("traded") and not live:
        journal.say("A trade was already logged today (%s). One trade a day; not looking for another." %
                    (state.get("trade") or {}).get("entry_time", "earlier"))
    saved = state.get("trade") or {}
    trade = saved if saved.get("status") == "open" else None
    if trade:
        journal.say("Resuming an open trade from %s." % trade["entry_time"])

    wait_for_open(journal)
    feed = IndexFeed(data, cfg, today)
    journal.say("Session start. Mode: %s. Feed: %s. Poll: %ss." % (
        "LIVE (orders)" if live else "signal only", feed.mode, cfg["poll_seconds"]))

    poll = float(cfg["poll_seconds"])
    while True:
        now = datetime.now(IST)
        if now.hour * 60 + now.minute >= 15 * 60:
            break
        try:
            bars1 = feed.bars()
            bars5 = resample_5min(bars1)
            done5 = complete_5min(bars5, hhmm_now(now))

            if trade:
                px = leg_price(data, trade["sold"])
                if px >= trade["stop_level"]:
                    trade = close_trade(cfg, data, trade, "stop", journal, orders, live, px=trade["stop_level"])
                elif px <= trade["target_level"]:
                    trade = close_trade(cfg, data, trade, "target", journal, orders, live, px=trade["target_level"])
                else:
                    journal.say("in trade: sold leg %.2f (stop %.2f / target %.2f), index %s" % (
                        px, trade["stop_level"], trade["target_level"],
                        fmt(bars1[-1]["c"]) if bars1 else "?"))
                if trade and trade.get("status") == "closed":
                    state["trade"] = trade
                    journal.save_state(state)
                    break
            elif not state.get("traded"):
                sweep = find_sweep(done5)
                if sweep and sweep.get("side"):
                    journal.say("sweep armed: %s at %.2f (candle %s); waiting for the touch" % (
                        sweep["side"], sweep["level"], sweep["t"]))
                    hit = touch(bars1, sweep, hhmm_now(now))
                    if hit:
                        trade = open_trade(cfg, data, hit, journal, orders, live)
                        state["traded"] = True
                        state["trade"] = trade
                        journal.save_state(state)
                elif sweep:
                    journal.say("opening range %.2f / %.2f, no sweep yet, index %s" % (
                        sweep["orh"], sweep["orl"], fmt(bars1[-1]["c"]) if bars1 else "?"))
        except AlgoError as exc:
            journal.say("ERROR: %s" % exc)
            journal.event("error", message=str(exc))
            if "token" in str(exc).lower() or "401" in str(exc) or "403" in str(exc):
                raise
        time.sleep(poll)

    if trade and trade.get("status") == "open":
        trade = close_trade(cfg, data, trade, "time", journal, orders, live)
        state["trade"] = trade
        journal.save_state(state)
    journal.say("Session done.")
    return state


# --------------------------------------------------------------------------
# replay and checks
# --------------------------------------------------------------------------

def read_csv(path, day):
    rows = []
    with open(path) as fh:
        rd = csv.DictReader(fh)
        cols = {c.lower(): c for c in rd.fieldnames or []}
        tcol = cols.get("timestamp") or cols.get("date") or cols.get("time")
        if not tcol:
            raise AlgoError("CSV needs a Timestamp column; found %s" % rd.fieldnames)
        for r in rd:
            ts = str(r[tcol])
            if not ts.startswith(day):
                continue
            try:
                rows.append({
                    "t": ts[11:16],
                    "o": float(r[cols["open"]]), "h": float(r[cols["high"]]),
                    "l": float(r[cols["low"]]), "c": float(r[cols["close"]]),
                })
            except (KeyError, ValueError):
                continue
    if not rows:
        raise AlgoError("no rows for %s in %s" % (day, path))
    return rows


def print_evaluation(ev, label):
    print("=" * 66)
    print(label)
    if ev["orh"] is None:
        print("  only %d five-minute bars; the opening range is not complete." % ev["bars"])
        print("=" * 66)
        return
    print("  opening range   high %.2f  low %.2f  (%.2f points)" % (ev["orh"], ev["orl"], ev["range"]))
    s = ev.get("sweep")
    if not s:
        print("  sweep           none")
    elif s.get("side") == "both" and not ev.get("entry"):
        print("  sweep           high side at %s (level %.2f), low side at %s (level %.2f)" % (
            s["up"]["t"], s["up"]["level"], s["down"]["t"], s["down"]["level"]))
    elif s.get("side") == "both":
        side = ev["entry"]["side"]
        s = s["up"] if side == "call" else s["down"]
        print("  sweep candle    %s, %s %.2f" % (
            s["t"], "low" if side == "call" else "high", s["level"]))
    elif s.get("side"):
        print("  sweep candle    %s, %s %.2f" % (
            s["t"], "low" if s["side"] == "call" else "high", s["level"]))
    e = ev.get("entry")
    if not e:
        print("  entry           none")
    else:
        print("  entry           %s at %.2f, short %s" % (
            e["t"], e["price"], "calls" if e["side"] == "call" else "puts"))
        print("  index stop      %.2f  (%.2f points)" % (e["index_stop"], ev["index_stop_points"]))
        print("  index target    %.2f  (%.2f points)" % (e["index_target"], ev["index_target_points"]))
        x = ev.get("exit")
        if x:
            print("  exit            %s at %s" % (x["reason"], x["t"]))
        else:
            print("  exit            none before the 15:00 close")
    print("=" * 66)


def do_replay(cfg, data, day):
    rows = data.candles(INDEX_NEO, day)
    if not rows:
        raise AlgoError("no candles for %s" % day)
    assert_positive(rows, INDEX_NEO)
    ev = evaluate(resample_5min(rows), delta=float(cfg["delta"]),
                  stop_rupees=float(cfg["stop_rupees"]), target_r=float(cfg["target_r"]))
    print_evaluation(ev, "Replay %s (Kotak 1-minute candles, resampled to 5)" % day)
    if ev.get("entry"):
        expiries = data.expiries()
        expiry = choose_expiry(expiries, day)
        chain = data.chain(expiry, int(cfg["chain_count"]))
        sold, hedge = pick_strikes(chain, ev["entry"]["side"], cfg)
        print("Strikes the rule would have picked for %s, at today's premiums:" % expiry)
        print("  sold  %s %s  last %.2f" % (fmt_strike(sold["strike"]), ev["entry"]["side"].upper(), sold["ltp"]))
        if hedge:
            print("  hedge %s %s  last %.2f" % (fmt_strike(hedge["strike"]), ev["entry"]["side"].upper(), hedge["ltp"]))
        print("  (premiums are today's, not the replay day's - Kotak serves candles only for live contracts)")


def do_check(cfg, data):
    print("Checking the API token against Kotak...")
    expiries = data.expiries()
    print("  token ok. NIFTY expiries: %s" % ", ".join(expiries[:6]))
    today = str(datetime.now(IST).date())
    expiry = choose_expiry(expiries, today)
    print("  expiry this rule would use today: %s" % expiry)
    chain = data.chain(expiry, int(cfg["chain_count"]))
    spot = chain.get("spot")
    print("  chain ok: %d calls, %d puts, spot %s, lot %s" % (
        len(chain["calls"]), len(chain["puts"]), spot, chain.get("lot")))
    if not spot or spot <= 0:
        raise AlgoError("chain spot is %r - treat that as a data failure" % (spot,))
    for side in ("call", "put"):
        sold, hedge = pick_strikes(chain, side, cfg)
        print("  %s side: sell %s at %.2f, hedge %s at %s" % (
            side, fmt_strike(sold["strike"]), sold["ltp"],
            fmt_strike(hedge["strike"]) if hedge else "none",
            "%.2f" % hedge["ltp"] if hedge else "-"))
    rows = data.candles(INDEX_NEO, today)
    print("  index candles for %s: %d rows%s" % (
        today, len(rows), (", newest %s" % rows[-1]["t"]) if rows else ""))
    print("Token and endpoints are fine. Signal mode needs nothing else.")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        description="Nifty 50 Opening Range Theory algo. Signal mode by default; "
                    "live orders only with --live and a session file.")
    p.add_argument("--config", help="JSON config file (never holds a mode switch)")
    p.add_argument("--token-file", help="file holding the Kotak Neo API access token")
    p.add_argument("--session-file", help="session.json written by make_session.py (live only)")
    p.add_argument("--live", action="store_true",
                   help="place real orders. Off by default, and only this flag can turn it on")
    p.add_argument("--replay", metavar="YYYY-MM-DD", help="evaluate a past session, place nothing")
    p.add_argument("--replay-csv", metavar="PATH",
                   help="evaluate from a local 1-minute CSV (Timestamp,Open,High,Low,Close)")
    p.add_argument("--check", action="store_true", help="verify the token and endpoints, then stop")
    p.add_argument("--feed", choices=["auto", "historical", "quote"], default="auto")
    p.add_argument("--poll", type=float, help="seconds between polls (default 20)")
    p.add_argument("--lot", type=int, help="units per lot (default 65)")
    p.add_argument("--product", help="MIS, NRML, CNC (default MIS)")
    p.add_argument("--strike-premium", type=float, help="premium target for the sold strike (default 100)")
    p.add_argument("--hedge-premium", type=float, help="premium target for the hedge (default 10)")
    p.add_argument("--stop", type=float, help="stop in rupees (default 900)")
    p.add_argument("--target-r", type=float, help="target as a multiple of the stop (default 1.5)")
    p.add_argument("--delta", type=float, help="delta used only to print the index-stop equivalent")
    p.add_argument("--log-dir", help="where state and logs go (default ~/.orb_algo)")
    return p


def apply_args(cfg, args):
    if args.poll:
        cfg["poll_seconds"] = args.poll
    if args.lot:
        cfg["lot"] = args.lot
    if args.product:
        cfg["product"] = args.product
    if args.strike_premium:
        cfg["strike_premium_target"] = args.strike_premium
    if args.hedge_premium:
        cfg["hedge_premium_target"] = args.hedge_premium
    if args.stop:
        cfg["stop_rupees"] = args.stop
    if args.target_r:
        cfg["target_r"] = args.target_r
    if args.delta:
        cfg["delta"] = args.delta
    if args.log_dir:
        cfg["log_dir"] = args.log_dir
    cfg["feed"] = args.feed
    return cfg


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        cfg = resolve_paths(apply_args(load_config(args.config), args))

        if args.replay_csv:
            day = args.replay or str(datetime.now(IST).date())
            rows = read_csv(args.replay_csv, day)
            ev = evaluate(resample_5min(rows), delta=float(cfg["delta"]),
                          stop_rupees=float(cfg["stop_rupees"]), target_r=float(cfg["target_r"]))
            print_evaluation(ev, "Replay %s from %s (offline, no token)" % (day, args.replay_csv))
            return 0

        token = read_token(args)
        data = KotakData(token, cfg["base_url"])

        if args.check:
            do_check(cfg, data)
            return 0

        if args.replay:
            do_replay(cfg, data, args.replay)
            return 0

        today = datetime.now(IST).date()
        journal = Journal(cfg["log_dir"], today)
        if args.live:
            session = KotakOrders.load_session(args.session_file)
            orders = KotakOrders(token, session, cfg["base_url"])
            orders.probe()
            journal.say("Session alive. LIVE MODE: this run can place real orders.")
        else:
            orders = None
            journal.say("Signal mode. This run places nothing.")
        run_session(cfg, data, journal, orders=orders, live=bool(args.live))
        return 0
    except AlgoError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped by hand. Anything open is still open; check your positions.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
