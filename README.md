# Nifty 50 Opening Range Theory - algo

`orb_algo.py` runs your rule on Kotak Neo's API. By default it watches the
session and prints what the rule would do. It places an order only when you
start it with `--live` **and** point it at a session file you created yourself.

Python 3.9 or newer, which is what Windows 10 and 11 machines usually already
have. There is nothing to install: both scripts use only the standard library,
no packages, no virtual environment. If `python --version` says 3.9 or higher,
you are ready.

---

## Read this before you run it with money

Nine years of testing this rule came out negative after costs. That is not a
bug in the code, it is what the backtest found, and you should have it in front
of you before the first live order:

| Reading | Trades | Target first | Expectancy | Total |
|---|---|---|---|---|
| Conservative, 9 years | 2,130 | 34.5% | -0.128 R | -273 R |
| Optimistic, 9 years | 2,130 | 42.6% | +0.073 R | +155 R |
| Conservative, 2026 | 217 | 36.9% | -0.055 R | - |
| Optimistic, 2026 | 217 | 43.3% | +0.107 R | - |

At 1.5 reward to 1 risk the target has to come first about 40% of the time to
break even before costs. The rule lands between 34% and 43%. A round trip costs
about Rs 145, which on the flat 900 rupee stop is roughly a sixth of the risk.
Net of that, the nine-year record is negative under both readings.

Two sessions of live logging (30 and 31 December 2026) gave +0.5 R on the index
rule, one target and one stop. Two sessions is two sessions.

Signal mode carries none of that risk because it places nothing. Use it first,
for a few weeks, and compare what it prints against what you actually do.

---

## The rule as coded

* Nifty 50, 5-minute candles, IST.
* Opening range 09:15 to 09:30. Mark the high and the low.
* Sweep of the high: the first candle that trades above the range high is the
  sweep candle. Entry when price later trades back down to that candle's low.
  Short, selling calls. Mirror for a sweep of the low, selling puts.
* The sweep is never cancelled if price closes back inside the range.
* Strike: current expiry, the strike whose premium is nearest Rs 100. On expiry
  day, the next expiry.
* Hedge: same expiry and side, the strike nearest Rs 10 premium.
* Stop: Rs 900, which is 13.85 premium points on a lot of 65. Target 1.5x that,
  20.77 points.
* One trade a day, the first qualifying signal. Close everything at 15:00.
* A bar that touches both stop and target counts as the stop.

The algo detects the sweep on completed 5-minute bars and the entry touch on
1-minute bars, so it reacts in the minute price touches the level rather than at
the end of the 5-minute bar. Entry price is the sweep candle's extreme itself.

---

## What is in this folder

| File | What it is |
|---|---|
| `orb_algo.py` | the algo. Signal mode by default, live mode behind `--live` |
| `make_session.py` | creates the session file live mode needs. Run it on your own machine |
| `orb_config.example.json` | every setting, with the shipped defaults |
| `README.md` | this |

The write-up of the rule, its corrections, the test results and the live log is
the Google Doc in this same folder.

---

## What you need

1. **The API access token** from the Neo app (Neo app -> Trade API). Market data
   needs the token and nothing else: no MPIN, no TOTP, no static IP.
2. **For live orders only:** the static IP you registered with Kotak. There is
   still nothing to install: `make_session.py` does Kotak's TOTP and MPIN login
   itself with the standard library.

---

## Step 1 - put the token in a file

```bash
mkdir -p ~/.orb_algo
printf '%s' 'PASTE_THE_TOKEN' > ~/.orb_algo/token.txt
chmod 600 ~/.orb_algo/token.txt
```

Or set `KOTAK_ACCESS_TOKEN` in the environment. Do not put the token in the
config file, and do not paste it into a chat.

## Step 2 - check the token and the endpoints

```bash
python3 orb_algo.py --token-file ~/.orb_algo/token.txt --check
```

You should see the expiries, the expiry the rule would use today, the chain size
and spot, the strikes it would sell and hedge on both sides, and how many index
candles it can see for today. If the token is wrong you get a one-line error
saying so, not a traceback.

## Step 3 - replay a day and compare it with the log

```bash
python3 orb_algo.py --token-file ~/.orb_algo/token.txt --replay 2026-12-31
```

That should print exactly what the published log says for 31 December:

```
  opening range   high 25144.65  low 25045.10  (99.55 points)
  sweep candle    10:05, low 25090.20
  entry           10:30 at 25090.20, short calls
  index stop      25129.76  (39.56 points)
  index target    25030.86  (59.34 points)
  exit            stop at 10:50
```

and `--replay 2026-12-30` gives the 25,468.40 / 25,284.80 range, the 09:30 sweep
candle, the 10:20 entry at 25,420.15 and the target at 10:45. If those two days
match, the engine is reading the same tape the log reads.

You can replay with no token at all from a CSV of 1-minute bars:

```bash
python3 orb_algo.py --replay-csv nifty_1min.csv --replay 2026-12-31
```

The public set the backtest used is
`https://github.com/technovusin/nifty50-historical-data` - take
`1min/<year>/NIFTY50_1min_<year>-<month>.csv`. Columns are
`Epoch,Timestamp,Open,High,Low,Close,Volume`.

## Step 4 - run it in signal mode

On a trading day, before 09:15:

```bash
python3 orb_algo.py --token-file ~/.orb_algo/token.txt
```

It waits for the open, builds the range, and then does one of these every poll
(default 20 seconds):

```
[09:31:20] opening range 25144.65 / 25045.10, no sweep yet, index 25,110.40
[10:06:00] sweep armed: call at 25090.20 (candle 10:05); waiting for the touch
```

and when the touch happens:

```
[10:31:12] ==================================================================
[10:31:12] SIGNAL  2026-12-31  10:31 IST  NIFTY 25,090.20
[10:31:12] Sweep of the opening range high (25144.65 / 25045.10). Sweep candle 10:05, low 25090.20.
[10:31:12] Direction: short calls. Expiry 2027-01-05.
[10:31:12] SELL the 25250 CALL at 94.00; BUY the 25750 CALL at 10.15
[10:31:12] Credit 83.85 points. Stop 107.85 on the sold leg (+13.85), target 73.23 (-20.77).
[10:31:12] Risk about Rs 900, target about Rs 1350 on 65 units.
[10:31:12] Index stop equivalent 25129.77 (39.57 points at delta 0.35).
[10:31:12] Signal mode. Nothing was sent. Orders would be:
[10:31:12]   SELL NIFTY2710525250CE x65 at about 93.50
[10:31:12]   BUY  NIFTY2710525750CE x65 at about 10.65
[10:31:12] ==================================================================
```

After that it tracks the sold leg's premium against the stop and the target,
prints a line each poll, and exits at 15:00 if neither was hit. Everything it
says also lands in `~/.orb_algo/orb-<date>.jsonl`.

Stop it with Ctrl-C. It does not close anything on the way out; if you had a
live trade open, square it off yourself.

---

## Live mode

Live mode sends two entry orders and, later, two exit orders. It is off unless
`--live` is on the command line. No config file can turn it on: if the config
file contains `mode`, `live`, `place_orders`, `orders`, `enable_live` or
`trade`, the program refuses to start.

1. Create the session on your own machine, on the whitelisted static IP:

```bash
python3 make_session.py --token-file ~/.orb_algo/token.txt
```

   It asks for your mobile with the country code, your UCC, a TOTP and your
   MPIN. No SDK, no `pip install`, nothing to download. The MPIN is
   typed at a prompt, is not echoed and is not stored. It writes
   `~/.orb_algo/session.json` with owner-only permissions. Sessions usually die
   at logout or at the end of the trading day, so make a fresh one each morning.

2. Start it:

```bash
python3 orb_algo.py --live --token-file ~/.orb_algo/token.txt \
                    --session-file ~/.orb_algo/session.json
```

Before it does anything it calls a read-only endpoint to prove the session is
alive. If the session is missing, expired or not authorised, it stops with a
message that says which, and places nothing.

What it sends, when the rule fires:

* `SELL <sold strike> 65 @ last price - 0.50` and `BUY <hedge strike> 65 @ last
  price + 0.50`, both LIMIT, product MIS, validity DAY, tag `orb-entry`.
* On the exit: `BUY` the sold leg and `SELL` the hedge at the same treatment,
  tag `orb-exit`.
* At most 6 orders in one run. One trade a day, enforced by
  `~/.orb_algo/state-<date>.json`, so restarting the program cannot open a
  second position.

It does not know your fill prices. The row it logs carries the premium it saw
when it acted; check the order book for the real fills, the way you did on 31
December.

---

## Settings

Pass flags, or copy `orb_config.example.json` and pass `--config`. Flags win.

| Setting | Default | Meaning |
|---|---|---|
| `lot` | 65 | units per lot |
| `strike_premium_target` | 100 | premium for the sold strike |
| `hedge_premium_target` | 10 | premium for the hedge strike |
| `stop_rupees` | 900 | stop in rupees, converted to premium points by `lot` |
| `target_r` | 1.5 | target as a multiple of the stop |
| `product` | MIS | order product. MIS is intraday; NRML carries |
| `order_type` | L | `L` limit, or `MKT` for market orders |
| `slippage` | 0.5 | premium points added to the limit price so it fills |
| `poll_seconds` | 20 | how often it looks. Lower reacts sooner, more API calls |
| `chain_count` | 80 | strikes pulled from the chain. Widened automatically if no hedge is found |
| `stale_minutes` | 6 | how far behind the candle feed may fall before switching to quote polling |
| `delta` | 0.35 | used only to print the index-stop equivalent |

---

## What the code already handles

These are the Kotak traps that cost time on 30 and 31 December. They are baked
in, so you do not have to rediscover them:

* A plain `curl` User-Agent gets a 303 from their WAF. This sends a browser one.
* The option chain response is **not** wrapped in `.data`, and the fields are
  `inst.neoSymbol`, `inst.strkPrc` and `quote.ltp`. Both shapes are accepted.
* `quote.c` is the **previous** close, not today's. It is never used for a price.
* Candle rows are positional, six fields in practice (seven in their docs).
  Only the first five are read.
* `nse_cm|NIFTY` returns a successful response with zeros. Any non-positive
  price raises an error instead of being treated as a price.
* Historical data allows about one call a second. Every call is paced.
* Order endpoints take the payload form-encoded in a `jData` field, not as JSON.
  That is what `make_session.py` and the order path send.
* The neosymbol pipe is URL-encoded, which the historical endpoint needs.

---

## What it cannot do

* **The stop is checked once per poll**, default every 20 seconds. Between polls
  price can gap through the stop and fill worse. A resting SL-M order would
  close that gap; this does not place one.
* **It does not know your fills.** Live rows record the premium it saw.
* **The candle feed may lag during the session.** If the newest candle falls
  more than `stale_minutes` behind the clock, it switches to polling the quote
  endpoint and says so in the log. Quote-built bars are sampled, so their
  high/low can be slightly narrower than the true ones. `--feed historical`
  refuses the fallback; `--feed quote` uses polling from the start.
* **Expiry day**: the rule takes the next expiry, and the code does that by
  comparing dates. If Kotak lists an expiry mid-session, restart the program.
* **Holidays**: no candles appear. Signal mode keeps printing "no sweep yet" and
  does nothing. There is no holiday calendar in the code.
* **Option premiums cannot be backtested** through this API: Kotak serves
  candles only for contracts that are still live.

---

## Troubleshooting

| What you see | What it means |
|---|---|
| `HTTP 303` or a redirect error | WAF. Check you are not behind a proxy that rewrites requests |
| `HTTP 401 / 403` on market data | token wrong or expired. Fresh one from the Neo app. If the token is fresh, try prefixing it with `Bearer ` in the token file |
| `HTTP 401 / 403` on an order | session dead. Re-run `make_session.py` |
| `HTTP 424`, "consumer key ... does not exist" | the token itself is wrong. Fresh one from the Neo app |
| `MPIN check failed` in `make_session.py` | wrong MPIN, or the TOTP expired while you typed. Run it again with a fresh code |
| `no session file at ...` | live mode needs `--session-file`, and only you can create it |
| `no candles for today yet` | market holiday, or the feed has not caught up. It retries |
| `index quote came back as '0.0000'` | the zeros case. A data failure, not a price |
| `HTTP 429` | rate limited. Raise `--poll` |
| `order rejected for ...` | the body is echoed in the message. Most often the static IP or the session |

---

## Files it writes

All in `~/.orb_algo/` unless `--log-dir` says otherwise:

* `orb-<date>.jsonl` - every event: entry, exit, errors, the numbers behind them.
* `state-<date>.json` - whether a trade was taken today, and its legs.
* `session.json` - only from `make_session.py`. Owner-only. Delete it when you
  are done for the day.

---

## What this is not

Not advice, not a signal service, and not a claim that the rule makes money. It
is your rule, written down as code so it can be tested and run consistently.
The testing says it is negative after costs. Trade it with that in mind, or
don't.
