# OR Theory, cash equities

`orb_stocks.py` is the stock version of the OR Theory. Same opening range, same
sweep idea, but traded on the stock itself: per share, no options, no strikes,
no hedge, no fixed rupee risk.

The Nifty version in `orb_algo.py` is untouched and keeps its own rules.

## The rule, as built

* 5-minute candles, IST. Opening range 09:15 to 09:30, high and low marked.
* First sweep of the day only. One trade per stock per day. Flat at 15:00.
* **Fade.** High sweep: short at the touch of the sweep candle's low, stop at
  the highest high of the whole sweep leg, from the first candle that breaks
  above the range through to the entry bar. Mirror for a low sweep: long at the
  touch of the sweep candle's high, stop at the lowest low of the leg.
* **Continuation.** Break the range high, retest it, entry on the first close
  above the retest candle's high, long, stop at the lowest low of the retest
  swing. Mirror below the range low: short, stop at the highest high of the
  retest swing.
* Whichever of the two triggers first takes the day.
* Target is 1.5x the stop distance, measured in points from entry.
* Everything per single share. No lot, no sizing, no rupee risk.

Two readings of one ambiguity, as with the Nifty test. The entry bar can contain
the move that would have stopped you, and 5-minute data cannot say whether that
move came before or after your fill. Conservative counts it as a stop, optimistic
ignores the adverse side of the entry bar only.

## The data

Yahoo Finance 5-minute bars for the ten names, 6 October 2026 to 1 January 2027.
Real bars, not a model. 59 sessions per name, 590 name-days, 517 trades.

Two caveats, both material. It is three months, one market regime. And it is
Yahoo's bars, which drop minutes where a stock did not trade, so a handful of
sessions are missing one 5-minute window (days without all three opening-range
bars are dropped).

## What it found

Run on the rule as it stands after the 2 January change: fade stop at the
extreme of the sweep swing, continuation stop at the extreme of the retest
swing.

| Entry | Trades | Target first | Expectancy | Net after costs |
|---|---|---|---|---|
| Fade, conservative | 334 | 36.2% | +0.038 R | -0.124 R |
| Fade, optimistic | 334 | 38.3% | +0.091 R | -0.072 R |
| Continuation, conservative | 183 | 30.1% | -0.140 R | -0.298 R |
| Continuation, optimistic | 183 | 32.2% | -0.083 R | -0.241 R |
| Both, conservative | 517 | 34.0% | -0.025 R | -0.186 R |
| Both, optimistic | 517 | 36.2% | +0.029 R | -0.132 R |

Costs assume a 0.06% round trip on turnover: 0.025% STT on the sell, 0.003%
stamp on the buy, exchange and GST, plus discount brokerage.

The headline: **around break-even at best before costs, negative after them.**
At 1.5 reward to 1 risk the target has to come first about 40% of the time to
break even. The fade manages 36% to 38%, the continuation 30% to 32%.

## What the 2 January stop change did

The continuation stop moved from the far end of the opening range to the
extreme of the retest swing. Same 183 trades, same entries, only the stop moved.

| Continuation | Target first | Stops | Time exits | Avg risk | Expectancy | Net |
|---|---|---|---|---|---|---|
| Range-edge stop | 7.7% | 41 | 128 | 1.51% | -0.010 R | -0.057 R |
| Retest-swing stop | 30.1-32.2% | 105-110 | 18-19 | 0.50% | -0.083 to -0.140 R | -0.241 to -0.298 R |

Three things happened at once.

The target-first rate tripled, 7.7% to 31%, which is what a tighter stop should
do. The 128 trades that used to drift to the 15:00 flat without ever resolving
are gone: only 18 do now. Structurally the new rule is the better one, it
actually trades.

But the average risk fell from 1.51% of price to 0.50%, so every R is worth a
third as much. A 0.06% round trip, which was 0.04 R on the old stop, is 0.12 R
on the new one. Costs tripled as a share of the trade.

And the stop now gets hit on ordinary noise: 110 stops against 41. A 31% hit
rate at 1.5:1 does not cover a 40% break-even, so expectancy got worse, not
better: -0.010 R to -0.14 R before costs.

By name the change is mixed rather than uniformly bad: BSE +0.255 to +0.265,
DIXON -0.016 to +0.098, LAURUSLABS +0.111 to +0.110, against SBIN +0.089 to
-0.365, RELIANCE -0.035 to -0.340 and HAL -0.081 to -0.238.

The honest read: the change fixed the structural fault and made the economics
worse. A stop that tight needs either a bigger target than 1.5x or a cost
structure that does not eat a fifth of the risk.

## The statistical caveat

The result is not distinguishable from zero. 517 trades, mean +0.029 R on the
optimistic reading, standard deviation near 1.0, standard error about 0.045, so
t well under 1. Three months of data cannot settle this either way, in the same
way two live Nifty sessions could not.

## By name, both entries, conservative reading, net of costs

| Name | Trades | Target first | Net R |
|---|---|---|---|
| BSE | 54 | 43% | +0.075 |
| SBIN | 54 | 41% | -0.050 |
| RELIANCE | 53 | 42% | -0.067 |
| BHARTIARTL | 52 | 38% | -0.084 |
| MARUTI | 55 | 35% | -0.198 |
| DIXON | 46 | 28% | -0.232 |
| INFY | 53 | 36% | -0.239 |
| HAL | 50 | 28% | -0.278 |
| LAURUSLABS | 53 | 25% | -0.395 |
| TITAN | 47 | 23% | -0.433 |

One up, nine down. Under the older range-edge stop it was four up and six down,
so the change did not just lower the average, it made the result more uniformly
negative across the book. With this few trades that spread is still noise, but
the sign is consistent, and picking BSE after the fact would be exactly the
mistake this table exists to prevent.

## What would change the answer

* A longer stock intraday history. Three months is a smoke test. Yahoo caps
  intraday history; a paid or broker data feed (Fyers, Dhan, Upstox) is the
  route to years, the same conclusion the Nifty premium test reached.
* A target that fits the stop. On the retest-swing stop, 1.5x needs a 0.75%
  move from entry and lands 31% of the time against the 40% break-even. Either a
  target nearer 1x, or a stop placed outside the noise rather than at the swing,
  would be a different and testable rule.
* A cost model with his actual brokerage rather than a flat 0.06%.

## The watchlist

The ten default names live in `orb_stocks_config.json`, not in the code, so
there is exactly one place to change them:

```json
{"watchlist": ["RELIANCE", "SBIN", "BSE", "LAURUSLABS", "HAL",
               "DIXON", "INFY", "BHARTIARTL", "MARUTI", "TITAN"]}
```

`load_watchlist()` reads it, the backtest uses it when no files are named, and
the live signal run should read the same function. The list is the baseline:
`/add` may extend it at runtime, but nothing should replace or reorder it. If the
file is missing the engine stops and says so rather than falling back to a list
buried in the code.

## Running it

```bash
python3 orb_stocks.py                      # backtest the watchlist from the config
python3 orb_stocks.py --backtest data/RELIANCE.NS.json
python3 orb_stocks.py --backtest-all data --cost 0.10
python3 orb_stocks.py --config /path/to/other.json
```

`data/` holds Yahoo chart JSON; CSV with `timestamp,open,high,low,close` works
too. The engine has no live mode yet: signal generation for the group is being
built separately and should call `find_setup()` and `resolve()` rather than
reimplement the rule.
