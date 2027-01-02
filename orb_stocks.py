#!/usr/bin/env python3
"""OR Theory, cash equities.

The same opening-range idea as the Nifty rule, traded on the stock itself:
per share, no options, no strikes, no hedge, no fixed rupee risk.

The rule
  * 5-minute candles, IST. Opening range 09:15-09:30, high and low marked.
  * First sweep of the day only. One trade per stock per day. Flat at 15:00.
  * Fade. High sweep: short at the touch of the sweep candle's low, stop at the
    highest high of the whole sweep leg, meaning from the first candle that
    breaks above the range through to the entry bar. Mirror for a low sweep:
    long at the touch of the sweep candle's high, stop at the lowest low of the
    leg.
  * Continuation. Break the range high, retest it, entry on the first close
    above the retest candle's high, long, stop at the lowest low of the retest
    swing, meaning from the retest candle through the entry bar. Mirror below
    the range low: short, stop at the highest high of the retest swing.
  * Whichever of the two triggers first takes the day.
  * Target is 1.5x the stop distance, measured in points from entry.
  * Everything is per single share. No lot, no position sizing, no rupee risk.

Honest note on the first backtest (see STOCKS.md): on 59 sessions of ten names
the fade came out at 36% target-first and about break-even before costs, the
continuation at 8% target-first and slightly negative, and both went negative
after a cash-equity round trip. The sample is three months, so treat it as a
smoke test, not a verdict.

Usage
  python3 orb_stocks.py --backtest data/RELIANCE.NS.json [more.json ...]
  python3 orb_stocks.py --backtest-all data
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import json
import os
import sys

R_MULT = 1.5
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CONFIG_NAME = "orb_stocks_config.json"


# ---------------------------------------------------------------- the rule

def opening_range(bars):
    """High and low of the first three 5-minute bars, 09:15 to 09:30."""
    if len(bars) < 4:
        return None
    return max(b["h"] for b in bars[:3]), min(b["l"] for b in bars[:3])


def first_sweep(bars, orh, orl):
    """The day's first candle trading outside the opening range."""
    for i, b in enumerate(bars):
        if i < 3:
            continue
        if b["h"] > orh:
            return "up", i
        if b["l"] < orl:
            return "dn", i
    return None, None


def find_setup(bars):
    """The day's trade, or None. One trade per day, first trigger wins."""
    rng = opening_range(bars)
    if not rng:
        return None
    orh, orl = rng
    side, si = first_sweep(bars, orh, orl)
    if side is None:
        return None

    retest = None
    for j in range(si + 1, len(bars)):
        b = bars[j]
        fade = cont = None
        if side == "up":
            if b["l"] <= bars[si]["l"]:
                fade = {"kind": "fade", "dir": "short", "entry": bars[si]["l"]}
            if retest and j > retest[0] and b["c"] > retest[1]:
                cont = {"kind": "cont", "dir": "long", "entry": b["c"]}
        else:
            if b["h"] >= bars[si]["h"]:
                fade = {"kind": "fade", "dir": "long", "entry": bars[si]["h"]}
            if retest and j > retest[0] and b["c"] < retest[1]:
                cont = {"kind": "cont", "dir": "short", "entry": b["c"]}

        pick = fade or cont
        if pick:
            if pick["kind"] == "fade":
                if side == "up":
                    stop = max(x["h"] for x in bars[si:j + 1])
                else:
                    stop = min(x["l"] for x in bars[si:j + 1])
            else:
                # continuation stop: the extreme of the retest swing, from the
                # retest candle through the entry bar (not the range edge)
                if side == "up":
                    stop = min(x["l"] for x in bars[retest[0]:j + 1])
                else:
                    stop = max(x["h"] for x in bars[retest[0]:j + 1])
            risk = abs(stop - pick["entry"])
            if risk <= 0:
                return None
            tgt = (pick["entry"] - R_MULT * risk if pick["dir"] == "short"
                   else pick["entry"] + R_MULT * risk)
            pick.update({"side": side, "sweep_bar": si, "bar": j, "t": b["t"],
                         "stop": stop, "risk": risk, "target": tgt,
                         "orh": orh, "orl": orl,
                         "conflict": bool(fade and cont)})
            return pick

        if retest is None:
            if side == "up" and b["l"] <= orh:
                retest = (j, b["h"])
            elif side == "dn" and b["h"] >= orl:
                retest = (j, b["l"])
    return None


def resolve(bars, setup, optimistic=False):
    """Walk forward from the entry bar to the stop, the target, or 15:00.

    optimistic=False counts the entry bar's adverse range as live, so a bar that
    touches both is a stop. optimistic=True ignores the adverse side on the
    entry bar only, because that move may have happened before the entry.
    """
    e, stop, tgt = setup["entry"], setup["stop"], setup["target"]
    short = setup["dir"] == "short"
    for k in range(setup["bar"], len(bars)):
        b = bars[k]
        hit_stop = b["h"] >= stop if short else b["l"] <= stop
        hit_tgt = b["l"] <= tgt if short else b["h"] >= tgt
        if k == setup["bar"] and optimistic:
            hit_stop = False
        if hit_stop:
            return "stop", k, stop
        if hit_tgt:
            return "target", k, tgt
    # flat at 15:00: use the 15:00 print (the open of the bar labelled 15:00)
    exit_px = bars[-1]["c"]
    exit_k = len(bars) - 1
    for k, b in enumerate(bars):
        if b["t"] == "15:00":
            exit_px, exit_k = b["o"], k
            break
    r = (e - exit_px) / setup["risk"] if short else (exit_px - e) / setup["risk"]
    return "time", exit_k, exit_px, r


# ---------------------------------------------------------------- watchlist

def config_path(path=None):
    if path:
        return path
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, CONFIG_NAME)


def load_watchlist(path=None):
    """The permanent default watchlist. One source of truth: the config file."""
    p = config_path(path)
    if not os.path.exists(p):
        raise SystemExit(
            "No watchlist config at %s. The stock version takes its default "
            "names from that file, not from the code, so there is only one "
            "place to change them." % p)
    with open(p) as fh:
        cfg = json.load(fh)
    names = cfg.get("watchlist") or []
    names = [str(n).strip().upper() for n in names if str(n).strip()]
    if not names:
        raise SystemExit("watchlist in %s is empty" % p)
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


# ---------------------------------------------------------------- data

def load_yahoo(path):
    """Yahoo chart JSON (5m) -> {date: [bars]} in IST, complete sessions only."""
    d = json.load(open(path))
    r = d["chart"]["result"][0]
    ts, q = r["timestamp"], r["indicators"]["quote"][0]
    days = {}
    for i, t in enumerate(ts):
        if q["close"][i] is None:
            continue
        when = dt.datetime.fromtimestamp(t, IST)
        hm = when.strftime("%H:%M")
        if not ("09:15" <= hm <= "15:25"):
            continue
        days.setdefault(when.strftime("%Y-%m-%d"), []).append(
            {"t": hm, "o": q["open"][i], "h": q["high"][i],
             "l": q["low"][i], "c": q["close"][i]})
    good = {}
    for k, v in days.items():
        stamps = {b["t"] for b in v}
        # the opening range needs all three of its bars; Yahoo drops quiet minutes
        if len(v) >= 70 and {"09:15", "09:20", "09:25"} <= stamps:
            good[k] = v
    return good


def load_csv(path):
    """CSV with timestamp,open,high,low,close -> {date: [bars]} in IST."""
    days = {}
    with open(path) as fh:
        rd = csv.DictReader(fh)
        cols = {c.lower(): c for c in rd.fieldnames}
        for r in rd:
            stamp = r[cols.get("timestamp") or cols.get("date") or cols.get("time")]
            hm = stamp[11:16]
            if not ("09:15" <= hm <= "15:25"):
                continue
            days.setdefault(stamp[:10], []).append(
                {"t": hm, "o": float(r[cols["open"]]), "h": float(r[cols["high"]]),
                 "l": float(r[cols["low"]]), "c": float(r[cols["close"]])})
    return days


def sessions(path):
    return load_csv(path) if path.endswith(".csv") else load_yahoo(path)


# ---------------------------------------------------------------- backtest

def backtest(path, optimistic=False):
    rows = []
    for day, bars in sorted(sessions(path).items()):
        s = find_setup(bars)
        if not s:
            continue
        reason = resolve(bars, s, optimistic)
        r = (R_MULT if reason[0] == "target"
             else -1.0 if reason[0] == "stop" else reason[3])
        rows.append({"day": day, "kind": s["kind"], "dir": s["dir"], "t": s["t"],
                     "entry": s["entry"], "stop": s["stop"], "target": s["target"],
                     "risk": s["risk"], "risk_pct": 100 * s["risk"] / s["entry"],
                     "reason": reason[0], "R": r, "conflict": s["conflict"]})
    return rows


def summarise(rows, label, cost_pct=0.06):
    if not rows:
        print("%-6s no trades" % label)
        return
    tg = sum(1 for r in rows if r["reason"] == "target")
    stp = sum(1 for r in rows if r["reason"] == "stop")
    tm = sum(1 for r in rows if r["reason"] == "time")
    exp = sum(r["R"] for r in rows) / len(rows)
    net = sum(r["R"] - (cost_pct / 100) / (r["risk_pct"] / 100) for r in rows) / len(rows)
    print("%-6s n=%3d  target %3d (%5.1f%%)  stop %3d  time %3d  expR %+0.3f  net@%.2f%% %+0.3f"
          % (label, len(rows), tg, 100 * tg / len(rows), stp, tm, exp, cost_pct, net))


def main(argv=None):
    ap = argparse.ArgumentParser(description="OR Theory, cash equities.")
    ap.add_argument("--backtest", nargs="*", help="5-minute data files (Yahoo JSON or CSV)")
    ap.add_argument("--config", help="watchlist config (default orb_stocks_config.json)")
    ap.add_argument("--data-dir", default="data",
                    help="where the watchlist's data files live (default ./data)")
    ap.add_argument("--backtest-all", help="directory of *.json / *.csv, one file per stock")
    ap.add_argument("--cost", type=float, default=0.06,
                    help="round-trip cost as a percentage of turnover (default 0.06)")
    args = ap.parse_args(argv)

    files = args.backtest or []
    if args.backtest_all:
        files += sorted(glob.glob(os.path.join(args.backtest_all, "*.json")))
        files += sorted(glob.glob(os.path.join(args.backtest_all, "*.csv")))
    if not files:
        # no files given: backtest the permanent watchlist from the config
        names = load_watchlist(args.config)
        print("watchlist: %s" % ", ".join(names))
        for n in names:
            for ext in (".NS.json", ".json", ".csv"):
                p = os.path.join(args.data_dir, n + ext)
                if os.path.exists(p):
                    files.append(p)
                    break

    for opt in (False, True):
        print("\n== %s ==" % ("optimistic (entry bar cannot stop you)" if opt
                              else "conservative (entry bar can stop you)"))
        every = []
        for f in files:
            rows = backtest(f, opt)
            every += rows
            summarise(rows, os.path.basename(f).split(".")[0])
        for kind in ("fade", "cont"):
            summarise([r for r in every if r["kind"] == kind], kind, args.cost)
        summarise(every, "all", args.cost)
    return 0


if __name__ == "__main__":
    sys.exit(main())
