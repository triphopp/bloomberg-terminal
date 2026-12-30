# MKT: watch, chart, check

Key `1`. Three columns: lists and STRUCTURE on the left, the chart in the middle, the market monitor on the right.
SETTINGS can hide or reorder them.

![MKT with the CHECK panel](../images/mkt.png)

## Lists

| Tab | What it holds |
|---|---|
| **WATCH** | Your pinned symbols in groups, with signals from daily bars (trend, MACD, breakouts, volume) |
| **FREQ** | The symbols you open most from a search box |
| **ACTIVE** | The most traded US stocks today |
| **RS** | Relative strength, 0 to 99. US: the S&P 500 against SPY. TH: every SET-board share against TDEX. Ranked once a session after the close |

`FALL` in RS shows shares whose ranking drops while the price itself falls. The two markets are ranked apart and are not
comparable. RS is context, not a buy or sell call.

**Alerts:** right-click a symbol to set one on price or an indicator. The backend checks them, so they work with the page
closed; the bell in WATCH counts them.

## STRUCTURE

The panel under the lists follows the chart you clicked last.

| Mode | What it shows | Needs |
|---|---|---|
| **DEPTH** | Order book, time and sales, volume by price | Webull key; US stocks and ETFs |
| **BRDTH** | Shares rising against falling, by sector | Webull key; ask for access in DEPTH first |
| **FLOW** | Traded value in and out by order size, last sessions | The same |
| **CORR** · **GEOM** | How alike the 11 US sectors move ([method](../regime-detection/README.md)) | |
| **ROT** | Rotation of sectors and themes against SPY, and Thai groups; as a table or a map | |
| **IV** | The volatility smile of the chart's symbol; `↗` opens it in [OPT](options.md) | |
| **CHECK** | What argues against buying this symbol now | |

![Watchlist and the rotation table](../images/mkt-rotation.png)

### CHECK: before you buy

CHECK lists what can be measured and disagrees with the trade: a sector that lags, a price under a falling average,
earnings or a major release within days, a weight over your own cap after the buy, a thesis that is missing. It says in
words what each one means for the holder, and gives a **size cap**.

It is not a score and not a signal. The limits are yours: SETTINGS → risk rules.

## The chart

- **Bars and range** along the bottom; `↑` `↓` change the bar size, `←` `→` the range.
- **INDICATOR** has moving averages, Bollinger, Ichimoku, VWAP, RSI, MACD, ADX, realised volatility, volume heat,
  supply and demand zones, [flow toxicity](../flow-toxicity/README.md) and more.
- **Tool folders:** VOLUME (volume profile, order flow, dark-pool share) · OPTIONS (open interest and levels on the
  price axis) · DRAW (regression, trend line, price range) · ANALYSIS.
- **Event rail** under the bars marks earnings, dividends, splits and market-wide releases.
- **Split view:** `Alt`-click (Mac: `⌘`-click) a symbol to open it beside, up to eight charts. `POP` floats a chart
  over any view.
- **Compare:** `compare(AAPL, CAT, JPM)` in the search box starts every line at 0% on the left edge.

![Three symbols compared from the left edge](../images/chart-compare.png)

Order flow for US stocks comes from Alpaca and needs a key; the free plan runs 15 minutes behind. Crypto uses Binance.

## MARKET MONITOR

One board across assets: indices, US and Japanese government yields, the volatility family and currencies, with the US
session clock on top. Every row opens a chart. `✎` lets you add sections and symbols and hide rows, for this browser.

Yields move in basis points. A small `▲p98` marks futures positioning at an extreme of its history.

## HMAP: the whole market on one page

Key `h`, or `heatmap(TH)`, `heatmap(US, 52w)` in the search box.

![Heatmap of the US market](../images/heatmap.png)

A tile's size is market value. Colour can be the day, the year, the distance from the 50- or 200-day average, the
distance from the high, or relative volume. Click a sector to zoom, a tile to open its [company page](equity.md), and
`Shift`-click to float its chart. It knows US, TH, JP, HK, CN, KR, TW, IN, UK, DE, FR, SG, AU, CA and others.

## Search

`/` or `Ctrl+K`, from anywhere.

![Search](../images/search.png)

- Tickers and names of Thai, US and Japanese shares and ETFs answer from a list kept on this machine; Yahoo adds the rest.
- A bare ticker listed on both the SET and in the US is read as the **Thai** share. `PG` in a command means `PG.BK`.
- The same box takes [commands](../terminal-commands/README.md), and money that moved: `ฝาก 50000` and the name of an account
  opens the [money form](portfolio.md#portfolio) filled in.
