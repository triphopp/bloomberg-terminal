# OPT: what options price in

Key `4`. `Shift+O` opens it on the symbol of the chart; `options(NVDA)` in the search box works from anywhere.

*The pictures use `TSTK`, a chain with altered numbers that also serves as a test case.*

![OPT: smile and term structure](../images/opt-smile.png)

One expiry drives the whole page: pick it once and the smile, the panel beside it and the chain follow.

## Volatility

- **SMILE**: implied volatility by strike, with American exercise and dividends (CRR tree). Shaded bands show in, at and
  out of the money; lines mark ±1, 2 or 3 standard deviations.
- **SURFACE**: a fitted volatility for every listed strike and expiry, or a Greek. `▼` marks the lowest point of an
  expiry, `▲` the highest quoted one. Click a cell to see its call and put quotes and jump to it in the chain.

![OPT: surface and gamma exposure](../images/opt.png)

## The panel beside it

| Tab | What it shows |
|---|---|
| **TERM · MOVE** | At-the-money volatility by expiry, skew, and the ±1σ range each expiry prices in |
| **CONE · 45D** | That range day by day for 45 days, after the last 45 days of closes. It has no direction |
| **GEX · DEALER Γ** | Gamma by strike, zero-gamma level, call and put walls |
| **0DTE · 30–45D** | The nearest expiries beside the monthly ones |
| **TAPE · HEDGE CHECK** | Whether the stock's own prints show the hedging that GEX assumes; needs Alpaca |

**GEX rests on an assumption.** Open interest does not say who holds what. The usual reading, dealers long calls and short
puts, is one choice; `FLOW` estimates the side from traded volume instead. The panel shows gross beside net, and TAPE
tests the claim against what was traded.

## Below: the workbench

CHAIN, STRATEGIES, BUILDER and GREEKS: build a position, see its payoff today and at expiry.

## When the US market is shut

Yahoo clears its option quotes for much of the night. ceres keeps the raw chain of recent sessions and replays it, with
the clock, rate and dividends of that moment. The header says which session you are looking at, and **DATA** picks another.
