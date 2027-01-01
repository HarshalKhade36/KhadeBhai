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
  above the retest candle's high, long, stop at the opening range low. Mirror
  below the range low: short, stop at the range high.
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

| Entry | Trades | Target first | Expectancy | Net after costs |
|---|---|---|---|---|
| Fade, conservative | 334 | 36.2% | +0.038 R | -0.124 R |
| Fade, optimistic | 334 | 38.3% | +0.091 R | -0.072 R |
| Continuation, both | 183 | 7.7% | -0.010 R | -0.057 R |
| Both entries, conservative | 517 | 26.1% | +0.021 R | -0.100 R |
| Both entries, optimistic | 517 | 27.5% | +0.055 R | -0.067 R |

Costs assume a 0.06% round trip on turnover: 0.025% STT on the sell, 0.003%
stamp on the buy, exchange and GST, plus discount brokerage.

The headline: **around break-even before costs, negative after them.** At 1.5
reward to 1 risk the target has to come first about 40% of the time to break
even. The fade manages 36% to 38%.

The result is not statistically distinguishable from zero. 517 trades, mean
+0.021 R, standard deviation 1.04, standard error 0.046, so t = 0.46. Three
months cannot settle this either way, in the same way two live Nifty sessions
could not.

## Two things the numbers say clearly

**The continuation is structurally mismatched.** Its stop is the far side of the
opening range, so average risk is 1.51% of price against 0.51% for the fade. The
target then sits 2.3% away, and it is reached 7.7% of the time. 128 of 183
continuation trades just drift to the 15:00 flat. It is not a bad idea, it is a
1.5x target on a stop that is three times wider than the fade's.

**Costs are a much bigger share of R than on Nifty.** The median fade stop is
0.43% of the share price. A 0.06% round trip is therefore about 0.14 R per trade,
against roughly 0.16 R on the Nifty premium version, but with a stop that is hit
far more often by ordinary noise. On the fade the whole gross edge is +0.04 to
+0.09 R, so costs take all of it.

## By name, conservative reading, net of costs

| Name | Trades | Net R |
|---|---|---|
| BSE | 54 | +0.162 |
| RELIANCE | 53 | +0.125 |
| SBIN | 54 | +0.087 |
| BHARTIARTL | 52 | +0.048 |
| INFY | 53 | -0.135 |
| DIXON | 46 | -0.188 |
| MARUTI | 55 | -0.196 |
| HAL | 50 | -0.200 |
| LAURUSLABS | 53 | -0.377 |
| TITAN | 47 | -0.379 |

Four up, six down, with a spread wide enough to be noise rather than signal.
Picking the winners after the fact would be exactly the mistake this table
exists to prevent.

## What would change the answer

* A longer stock intraday history. Three months is a smoke test. Yahoo caps
  intraday history; a paid or broker data feed (Fyers, Dhan, Upstox) is the
  route to years, the same conclusion the Nifty premium test reached.
* A target that fits the stop. 1.5x on a range-width stop is unreachable in a
  day; either a tighter stop or a 1x target on the continuation would be a
  different, testable rule.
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
