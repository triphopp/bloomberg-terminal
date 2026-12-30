"""What ASK may read of the terminal's own pages.

Two levels, cheapest first:

1. The screen — the text of the view the user has open, captured by the browser
   when the question is sent (`components/ceres/ask/screen.ts`). It is what
   the user sees: the tab that is open, the period that is picked, the numbers
   as displayed. No request is made to read it.
2. The data behind a view — one section at a time, from the endpoint the view
   itself reads, with long series cut to the latest `points` observations.

The model starts at 1 and goes to 2 only for what the screen does not hold
(the history behind a chart, a section that is not on screen, more precision).
`_SYSTEM` in routers/news_ai.py says so; the section list below is what it is
shown, so a description here is prompt text — say what the section holds.

Add a view: one entry in PAGES, sections → (backend path, params, description).
A path or a param may hold `{symbol}` (the ticker on screen, or the tool's
`key`), `{market}` (heatmap market code) or `{symbols}` (the watchlist). A
section whose answer is a long table rather than a series — an option chain,
275 heatmap tiles — gets a function in `_SHAPES` that picks what matters;
`shrink` would keep an arbitrary end of it.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

import earnings_briefs

SCREEN_CHARS = 24_000

# Longest series a section may return, and what `points` falls back to.
MAX_POINTS = 260
DEFAULT_POINTS = 20
# A list no longer than this is a table (positions, tenors, KPIs), not a series: kept whole.
_TABLE_ROWS = 30

PAGES: dict[str, dict[str, tuple[str, dict, str]]] = {
    "bonds": {
        "overview": ("/api/bonds/overview", {},
                     "KPI strip (2/10/30Y, real yield, term premium, IG/HY OAS, Baa-Aaa, BBB) and their daily history"),
        "decomposition": ("/api/bonds/decomposition", {},
                          "10Y yield = expected real rate + breakeven + term premium (ACM): snapshot, 20D driver, "
                          "1/5/20/60D attribution, tripwires, daily history"),
        "supply": ("/api/bonds/supply", {},
                   "Treasury auctions (recent and upcoming, bid-to-cover, tails), weekly supply, debt stock (Z.1, C&I, SLOOS)"),
        "issuance": ("/api/bonds/issuance", {},
                     "corporate bond deals from SEC filings: daily and weekly counts, recent deals, heavy-day event study"),
        "conditions": ("/api/crisis", {},
                       "CONDITIONS tab: crisis level L0-3, triggered signals, STL FSI / NFCI, breakevens, mortgage rate, delinquencies"),
        "basis": ("/api/cot/basis", {},
                  "CFTC Treasury futures positioning by tenor and the basis trade (leveraged shorts vs asset-manager longs), weekly"),
    },
    "tail": {
        "signals": ("/api/tail-risk/signals", {},
                    "NOW tab: composite risk level and its six dimensions, named market events and their inputs, event log"),
        "macro": ("/api/macro", {},
                  "BACKDROP tab, MACRO: Fed funds and stance, curve, regime, latest inflation / labour / growth prints"),
        "cycle": ("/api/cycle", {},
                  "BACKDROP tab, BUSINESS CYCLE: official indicators by their published definitions — NBER, Sahm rule, recession "
                  "probability, CFNAI, GDP-based index, yield-curve probit, OECD CLI phase, output and unemployment gap, "
                  "PCE against the 2% goal, policy rate against the SEP longer-run median and Taylor (1993), NFCI; each "
                  "with its rule, source, track record against NBER recessions and the S&P 500 after past signals; "
                  "WHAT FOLLOWS lines (know / do / don't)"),
        "breadth": ("/api/world-breadth", {},
                    "BACKDROP tab, STOCK MARKETS THAT ARE FALLING: of 42 country funds, how many sit below both their "
                    "50-day and 200-day averages (down), above both (up) or between (mixed), in each market's own "
                    "currency (local) and in US dollars (usd), which markets, and the count over the past year. Our own "
                    "count, not BofA's Global Breadth Rule; context, not in the risk level, never a buy or sell signal"),
    },
    "market": {
        "indices": ("/api/market-data", {}, "MARKET MONITOR board: equity indices by region, last and change"),
        "volatility": ("/api/volatility", {}, "VIX-family indices: S&P term structure, vol of vol, equity, global, commodity and rates vol (incl. MOVE, Treasury implied vol)"),
        "fx": ("/api/fx", {"type": "overview"}, "20 currency pairs, last and change"),
        "positioning": ("/api/cot/snapshot", {"window": 156},
                        "CFTC COT by contract: net positions, z-scores and crowding flags, weekly"),
        "rotation_us": ("/api/rotation/table", {"market": "US"},
                        "STRUCTURE → ROT, US: the 11 GICS sectors (each its Select Sector SPDR) and ~24 theme ETFs — "
                        "1D/1W/1M/3M return, 1M vs SPY, RRG quadrant and momentum direction"),
        "rotation_th": ("/api/rotation/table", {"market": "TH"},
                        "STRUCTURE → ROT, Thailand: the SET's own 8 industry groups and 27 sectors (each a cap-weighted "
                        "basket of its largest members), the same returns and quadrant vs SET"),
        "rotation_members": ("/api/rotation/constituents", {"id": "{group}", "market": "US"},
                             "the stocks in one US ROT group (key = the ETF, e.g. XLK, SMH): every holding with its "
                             "weight from the fund's own file (top 10 for non-State-Street themes), name, last price, "
                             "returns and quadrant"),
        "rotation_members_th": ("/api/rotation/constituents", {"id": "{group}", "market": "TH"},
                                "the stocks in one SET industry group or sector (key = the SET code, e.g. BANK, "
                                "PF&REIT, FINCIAL): every member the exchange lists there, share of the group's "
                                "market cap, returns and quadrant"),
        "check": ("/api/prebuy-check/{symbol}", {},
                  "STRUCTURE → CHECK, the pre-buy check of one stock or ETF: each measured fact that disagrees "
                  "with buying it now (sector Lagging in ROT, below its 200-day average, earnings or a high-impact "
                  "macro release within days, the book's weight / sector weight after a size-S buy over the "
                  "TRADE GUARD caps) and the open questions (no thesis, no kill line, no holding rules), tier A/B/C "
                  "and the size it allows, the symbol's events this month. A list of conflicts, never a buy / sell "
                  "call — say which facts conflict, not what to do"),
        "rs": ("/api/rs/list", {"sort": "rs", "liquid": "false", "limit": 100},
               "MKT left panel → RS: S&P 500 members (SPY holdings) ranked by IBD-style relative strength vs SPY, "
               "computed once per session after the close — RS percentile 0–99 among the members only, not the "
               "whole market (99 = stronger than 99% of them), the same 1/3/6 months ago, 12-1 momentum and its "
               "percentile, % from the 52-week high, the price's own 3-month return (ret3m, not against SPY) and "
               "% vs its 200-day average (vs200), sector, industry and the industry's RS, market cap, average "
               "$ volume. Momentum as context — never a buy / sell call or a score"),
        "rs_fall": ("/api/rs/list", {"sort": "fall", "liquid": "false", "limit": 100},
                    "MKT → RS → FALL: the same members, RS dropping fastest (RS now − 3 months ago) first, kept "
                    "only when the price itself is falling too — 3-month return < 0 and below the 200-day average "
                    "(falling: null = under 200 sessions, kept unchecked); not_falling = how many were left out "
                    "because RS fell while the price did not. Weakness as context — never a put / sell call"),
        "rs_th": ("/api/rs/list", {"market": "TH", "sort": "rs", "liquid": "true", "limit": 100},
                  "MKT → RS → TH: SET shares ranked by the same relative strength rule against TDEX (the SET50 ETF); "
                  "RS percentile 0–99 among all SET shares (no funds / REITs, no mai), listed: the liquid ones (market "
                  "cap ≥ 3 billion baht and ≥ 10 million baht traded a day). Money in baht, sector = SET industry "
                  "group, industry = SET sector. A Thai RS and a US RS are different rankings — never compare the "
                  "two numbers. Momentum as context — never a buy / sell call"),
        "rs_th_fall": ("/api/rs/list", {"market": "TH", "sort": "fall", "liquid": "true", "limit": 100},
                       "MKT → RS → TH → FALL: the same Thai shares, RS dropping fastest first, only those whose price "
                       "is falling too (as rs_fall)"),
        "rs_symbol": ("/api/rs/symbol/{symbol}", {"history": 20},
                      "RS Rating of one S&P 500 member or SET share (PTT.BK), in its own market: its row (as in rs), its industry (median member "
                      "percentile, rank among industries, top names) and the last 20 sessions of its RS "
                      "percentile; ranked: false = not in that ranking (or under 120 sessions)"),
        "rs_industries": ("/api/rs/industries", {},
                          "RS by industry inside the S&P 500: Yahoo industries with ≥ 3 members — median RS "
                          "percentile, the same 3 months ago, rank among industries, strongest names"),
        "breadth": ("/api/webull/breadth", {},
                    "STRUCTURE → BRDTH: every US sector — names up, down and unchanged, the sector's move and value — "
                    "and the same counted over the whole market (Webull, today's session)"),
    },
    "portfolio": {
        "summary": ("/api/v2/portfolio/summary", {"base_currency": "THB"},
                    "accounts with NAV, cash, realised and unrealised P&L, totals in THB"),
        "positions": ("/api/v2/portfolio/open-positions", {"base_currency": "THB"},
                      "every open position: quantity, cost, price, market value, P&L, weight; open options"),
        "sigma": ("/api/v2/portfolio/risk/sigma", {"base_currency": "THB"},
                  "how big an ordinary day is: daily sigma (EWMA) of each holding, account, sub-port and the book, "
                  "with 1-day VaR and CVaR at 95% — divide today's % move by sigma_pct to say if the day is unusual"),
        "guard": ("/api/v2/portfolio/risk/guard", {"base_currency": "THB"},
                  "TRADE GUARD: light, required actions, open options (size as shares in % of NAV, days left, what is left to lose), per-position and per-sector risk, heat, drawdown, sizing multiplier"),
        "factors": ("/api/v2/portfolio/risk/factors", {"base_currency": "THB"},
                    "the book's beta to US / Thai equity, size, value, momentum, rates, credit, USD/THB, oil, "
                    "gold, Bitcoin; each factor's share of the book's risk, the effect of a one-SD month, which holdings bring it"),
        "budget": ("/api/v2/portfolio/risk/budget", {"base_currency": "THB", "scope": "symbol"},
                   "Share of the book's risk each holding uses against the budget the user set, "
                   "over / under budget and how much to sell or room to add, the volatility cap"),
        "rebalance": ("/api/v2/portfolio/risk/rebalance", {},
                      "RISK → take-profit list: holdings whose gain pushed their weight past target — TRIM (sell now, how much), "
                      "HOLD (declined for now, with the user's reason and review date), WAIT, WATCH; the rules in force"),
        "bear-paths": ("/api/v2/portfolio/risk/bear-paths", {"base_currency": "THB"},
                       "Down-tilted paths (no page shows it): the book held as is through random paths with more losing days than "
                       "winning ones at 3 / 5 / 7 / 21 / 42 trading days — median, worst 5%, chance of ending down, "
                       "drawdown on the way, the neutral run beside it, which holdings cost most. A stress, not a forecast"),
        "subscriptions": ("/api/v2/portfolio/subscriptions", {},
                          "CASH → investing costs: subscriptions and things paid once (cycle_months 0, status paid) — price, how often, since when, next charge, "
                          "renew_on (paid up, waiting for the user to renew), paid so far, cost per month and year in THB. Paid from their own pocket: not in cash, NAV or P&L"),
        "loans": ("/api/v2/portfolio/loans", {},
                  "CASH → loans: money the user borrowed — owed, rate and the rate with fees, next payment, arrears, what "
                  "was paid split into principal / interest / fees, installments (each due day: "
                  "paid, late, part, missed or next), the payments to come. planned = only an idea, nothing "
                  "is owed on it. A debt, not in NAV; never advise borrowing"),
        "reserve": ("/api/v2/portfolio/reserve", {"months": 12},
                    "CASH → reserve: the jar the loan instalments are paid from — needed (the most the loans can ask for in 12 "
                    "months above the least the dividends have ever been), set_aside (in it now: in_cash, the rest in "
                    "holdings), missing, save (each month), covers "
                    "of payments (how many it is enough for), runs_out, working (the sum), moves (put in, taken out, used for a "
                    "payment), profits (realized this month and last). A label, NAV does not move. The least on record is not a "
                    "guarantee; never advise borrowing"),
        "decisions": ("/api/v2/portfolio/risk/decisions", {"limit": 60},
                      "RISK → decision journal: why a stop-loss or a rebalance was held, followed or changed — the "
                      "reason typed, the numbers at that moment, the review date, whether the hold is still live"),
        "research": ("/api/v2/graphs", {"limit": 60},
                     "TOOLS → RESEARCH: the analysis pages of every thesis, newest first — title, description, symbol, "
                     "thesis, as-of date, version, sources, when last written; the page text itself is not included"),
    },
    "calendar": {
        "events": ("/api/calendar", {},
                   "what is coming up, nearest first — macro releases (FOMC, CPI, NFP …), earnings and ex-dividend "
                   "dates of every thesis symbol and holding, the dated notes, question dates and tracked numbers "
                   "the theses are waiting on, option expiries; each with its source, whether the date is only "
                   "estimated, the theses it belongs to, and for earnings what the company reported and guided to"),
    },
    "stock": {
        "overview": ("/api/stock/{symbol}", {},
                     "the header: price, change, market cap, 52-week range, P/E — and the daily price series of the chart"),
        "compare": ("/api/peers/{symbol}", {"companies": "false", "scope": "business"},
                    "COMPARE: the company against those of the same business (matched by what each says it does; `nearest` "
                    "= the most alike) — `ratings` in the order of `factors` (overall, valuation, growth, profitability, "
                    "balance sheet, momentum; 0-100 = percent of the group it is better than, A from 80, B 60, C 40, D 20, "
                    "F below; a place in this group today, not tested against later returns, never a call to buy or "
                    "sell), and for ~30 measures its figure, the group's middle and quarter marks, the percent of the "
                    "others that are lower, its place (1 = highest); `better` says which end is the good one. A group the "
                    "user changed, and the companies set side by side, are in the screen text only"),
        "compare-who": ("/api/peers/{symbol}", {"scope": "business"},
                        "COMPARE → WHO IS COMPARED: the same with every company of the group — what it does (`about`), the "
                        "words it shares with this one, Yahoo's label, its ratings and figures (`values` in the order of "
                        "`measures`)"),
        "compare-industry": ("/api/peers/{symbol}", {"companies": "false", "scope": "industry"},
                             "COMPARE → the company against its industry by label (Yahoo's; the SET's for a Thai share)"),
        "compare-sector": ("/api/peers/{symbol}", {"companies": "false", "scope": "sector"},
                           "COMPARE → the same against its whole sector"),
        "capital-flow": ("/api/webull/flow", {"symbol": "{symbol}"},
                         "STRUCTURE → FLOW: traded value in and out of the ticker per day for the last 5 sessions, split by "
                         "order size (large / medium / small) — Webull's own split, its size lines are not published; "
                         "US stocks and ETFs only"),
        "options": ("/api/options/{symbol}", {"saved": "auto"},
                    "options of this ticker (shown on the OPT view, not on this page): the nearest expiry's chain around the money (bid, ask, IV, volume, OI), put/call ratio, ATM IV, expiries"),
        "sd-bands": ("/api/options/{symbol}/sd-bands", {},
                     "implied against realised move: 1-2 SD price bands for the next 30 days and how often past bands held"),
        "market-state": ("/api/market-state/{symbol}", {},
                         "market state (shown under NEWS → WATCHLIST → REGIME, not on this page): the regime (probability, expected duration), trend / momentum / volatility scores, what it rests on"),
        "rate-stress": ("/api/ir-stress/{symbol}", {},
                        "DEBT → RATE STRESS: debt ladder and interest cost, equity duration, measured sensitivity to 2Y and 10Y yields"),
        "debt": ("/api/company/debt/{symbol}", {},
                 "DEBT → BONDS (US SEC filers): each bond with coupon, maturity, amount and where it was seen (annual "
                 "report XBRL, a prospectus since, OpenFIGI only — FIGI-only rows have no amount and are not counted), "
                 "the maturity ladder, the counted total against Yahoo's total debt, cash, interest expense"),
        "dcf": ("/api/dcf/{symbol}", {},
                "VALUATION → DCF: intrinsic value per share against price, the EV bridge, the model and its base-case assumptions"),
    },
    "options": {
        "chain": ("/api/options/{symbol}", {"saved": "auto"},
                  "OPT workbench: the nearest expiry's chain around the money (bid, ask, IV, volume, OI), put/call "
                  "ratio, ATM IV, every expiry — the expiry picked on screen is in the screen text"),
        "term": ("/api/options/{symbol}/surface", {"saved": "auto"},
                 "OPT term structure: per expiry (first 10) the ATM IV, 90% put and 110% call IV, skew (put − call, "
                 "vol points) and the ±1 sigma expected move — Yahoo's IV per contract, not the smile panel's CRR/B-76 IV"),
        "cone": ("/api/options/{symbol}/surface", {"saved": "auto", "reach": "47"},
                 "OPT CONE · 45D: the same rows as `term`, read on past the first 10 expiries to the first one 45+ days "
                 "out. The page's ±1 sigma at exactly 45 days lies between the two expiries around it: variance "
                 "(the move in percent, squared) linear in days. How wide the options price the move, never a direction"),
        "sd-bands": ("/api/options/{symbol}/sd-bands", {},
                     "implied against realised move: 1-2 SD price bands for the next 30 days and how often past bands held"),
        "gex": ("/api/options/{symbol}/gex", {},
                "OPT GEX: gamma exposure of expiries within 60 days, USD of underlying per 1% move — net (under the "
                "stated convention dealers long calls / short puts, which OI cannot confirm) and gross, zero-gamma "
                "spot, call / put walls, the largest strikes by net gamma, by expiry; OI as of the last US session"),
        "gex-flow": ("/api/options/{symbol}/gex", {"sign": "flow"},
                     "OPT GEX with SIGN = FLOW: the same figures with the dealers' side estimated per contract from "
                     "the change in OI x the side of the volume traded (quote rule on the last print of each ~hourly "
                     "capture), the convention where nothing was signed; flow.signedShare = how much of the gross "
                     "gamma rests on signed flow, flow.conventionNet = the convention's net beside it. Coarse, "
                     "an estimate of dealer books, never a direction"),
        "iv-min": ("/api/options/{symbol}/iv-minimum", {"saved": "auto"},
                   "OPT VOL SURFACE → SVI SURFACE · LOWEST IV: one raw SVI fit per expiry (within 180 days) on OTM "
                   "quotes, log(K/F), CRR (B-76 for index) IV of the mid; per expiry the strike where the fitted IV "
                   "is lowest (closed form), that IV, ATM IV, fit RMSE, EXTRAP when the bottom lies outside the "
                   "quoted strikes, CAL when a later expiry has less total variance; `lowest` = the lowest covered "
                   "one; the highest IV inside each expiry's quoted strikes (an end of the quotes) and `highest` over all. Where vol is set lowest / highest — never that an option is cheap or dear"),
        "dte": ("/api/options/{symbol}/dte-buckets", {},
                "OPT 0DTE · 30-45D: 0-1 DTE against 30-45 DTE expiries from the last OI snapshot — GEX by open "
                "interest (net under the dealers-long-calls convention, gross, share of every expiry within 60 "
                "days, zero-gamma, walls) and gamma traded today by volume (gross only — volume is not a "
                "position); per expiry ATM IV, 25-delta call / put IV, skew (call - put) and the +-1 sigma move. "
                "IVs and shares are fractions; money in USD of underlying per 1% move"),
        "tape": ("/api/tape/{symbol}/hedge-test", {},
                 "OPT TAPE · HEDGE CHECK: do the stock's own prints (every SIP print) show the hedging the GEX sign "
                 "assumes — next-bar order flow on the last move (b) on long- vs short-gamma days, short − long "
                 "with its t, whether there are enough days (20 a group), per-day rows (newest first). A check on "
                 "an assumption, never a direction"),
        "tape-power": ("/api/tape/{symbol}/hedge-power", {},
                       "OPT TAPE → POWER: how much weight that hedge check bears — a Monte Carlo (Rust) of a bar "
                       "model calibrated on the stock's recorded days: falseAlarm = share of studies with t > 2 when "
                       "there is no gamma difference, power rows = the same when a given share of the convention's "
                       "hedge reaches this tape (byDays = days a group), confound = momentum that rises on "
                       "short-gamma days alone; detectable = the smallest share seen 80% of the time; permutation "
                       "= the real days' labels shuffled (p, number of distinct labelings). Never a direction"),
        "gex-phase": ("/api/tape/{symbol}/phase", {},
                      "OPT GEX → PHASE (the Ising analogy, measured): per recorded day M = dealers' net gamma ÷ "
                      "gross (x convention, xFlow flow-signed, posterior mean), chi = lambda (bp of a bar's return "
                      "per unit of its flow imbalance, Kyle's lambda) and vr (5-bar variance ratio: > 1 moves run "
                      "on, < 1 reverse), noise = flow noise (T), toZero = spot's distance from the zero-gamma "
                      "level (where the hedging feedback changes sign — NOT a critical point); lambdaUsual = the "
                      "lambda to quote: mean lambda/sigma of the earlier days × this day's sigma (one day's own "
                      "lambda is mostly noise: it explained < 1% of the next hour's price response, the usual one "
                      "~7%; neither was found to predict volatility); lambdaNorm = "
                      "lambda ÷ sigma (sd of the same bars' returns, takes out the day's volatility); lambdaQuote = "
                      "lambda on quote-sided prints only (the tick rule lifts lambda — trust lambda less the "
                      "further the two are apart); lambdaOpen / lambdaRest = lambda over the first openMinutes / "
                      "the rest of the session (impact is 2–4× higher after the open; compare days on lambdaRest); "
                      "lambda is per unit of flow share, so it grows with the bar and one day's value is only a "
                      "rough level (wide se); live = today's session, re-read every minute; distance = "
                      "D = 1 + lambda·gamma, the linear feedback model's distance to its singularity "
                      "(lambda_eff = lambda / D; gamma = hedging that reaches this tape from the dealer-sign "
                      "posterior; lo/hi band; convention = D if all the convention's gamma were hedged on this "
                      "tape): > 1 damps, < 1 amplifies, 0 = the model blows up — not a forecast of a squeeze; "
                      "distance.measured false = NOT a measurement (gap: too few days / band too wide): quote no "
                      "number from it; "
                      "relation / relationNorm = slope of lambda / lambdaNorm on M across days (M is the feedback's "
                      "sign and share, so the model has the response rise as M turns negative and peak where D "
                      "nears 0, not at M = 0; a negative slope agrees, weakly). H (customer "
                      "gamma demand) not built. Never a direction"),
        "gex-map": ("/api/options/{symbol}/gex", {"cells": "true", "sign": "flow"},
                    "OPT GEX → PHASE dealer map: cells = dealers' net and gross GEX per (expiry, strike) inside "
                    "±15% of spot, flow-signed where the record has a side, else the convention (USD per 1% move)"),
        "tape-sign": ("/api/tape/{symbol}/dealer-posterior", {},
                      "OPT TAPE → DEALER SIGN: per recorded day the probability dealers were net long gamma "
                      "(pLong) — prior from the options (flow-signed GEX where signedShare covers it, else half way "
                      "to the convention), posterior after the stock's own tape (that day's b against simulated "
                      "days); reach = posterior share of the dealers' hedging that reaches this tape, from all "
                      "days. Posterior ≈ prior while reach is near 0. Never a direction"),
    },
    "heatmap": {
        "market": ("/api/market-heatmap", {"market": "{market}"},
                   "one equity market by sector: breadth, cap-weighted move of each sector, biggest gainers and losers, largest names"),
    },
    "news": {
        "watchlist": ("/api/news/watchlist", {"symbols": "{symbols}", "per_symbol": 4, "polymarket": 0},
                      "WATCHLIST tab: the latest headlines of every watchlist ticker"),
        "feed": ("/api/news/feed", {"topics": "economy,Fed", "limit": 60},
                 "MACRO tab: the general market newswire — RSS front pages plus topic searches (the tab's own topics and its hiding of watchlist-only stories are what the screen shows)"),
        "themes": ("/api/news/themes/counts", {"days": 7},
                   "MACRO tab THEMES strip: MACRO headlines per UTC day and how many each theme's keywords find (themes designed from nothing by a model each week; the user can drop words or switch it off) — what the newswire is busy with, never a signal"),
        "polymarket": ("/api/polymarket/board", {},
                       "POLYMARKET column: prediction markets that bear on stocks, filed under Polymarket's own tags "
                       "(RATES = Fed / central-bank decisions, MACRO, TRADE, GEO, COMPANIES, AI, POLITICS, CRYPTO), "
                       "busiest by 24h volume; each event with its outcomes — p = market-implied probability "
                       "(midpoint, or last trade past a 10c spread), d1 / d7 = Polymarket's own 1-day / 1-week change "
                       "of that outcome — plus `movers` (outcomes that moved >= 5pp in 24h). A price, not a forecast "
                       "of fact; for a topic not on the board use search_prediction_markets"),
        "rotation_us": ("/api/news/rotation", {"market": "US", "kind": "sector"},
                        "ROTATION tab of the right column: headlines of each US GICS sector beside its ROT quadrant, headline tone counted (POS/NEG/NEU word list, not meaning) and whether tone CONFIRMS or DIVERGES from the quadrant"),
        "rotation_th": ("/api/news/rotation", {"market": "TH", "kind": "industry"},
                        "ROTATION tab, Thai market: headlines naming the largest members of each SET industry group, tone and its read against the group's ROT quadrant"),
        "research": ("/api/news/research", {},
                     "RESEARCH tab: survey medians against the survey before — sme = NY Fed Survey of Market "
                     "Expectations (fed funds path by meeting, PCE, GDP, unemployment, recession odds; %, p25/p75 = "
                     "middle half; published weeks after it was taken), spf = Philadelphia Fed Survey of Professional "
                     "Forecasters (quarterly) — and headlines about the BofA Fund Manager Survey, Bloomberg Markets "
                     "Pulse, JPMorgan's Treasury client survey (stories that mention it), Goldman Sachs Insights and BofA's "
                     "weekly note. bofa_as_printed = the fund managers' cash level (%) and the Bull & Bear Indicator "
                     "(0 fear – 10 greed) as news stories printed them: name the outlet and the day, and say so when "
                     "outlets disagree or only one printed it — never call it BofA's own number. "
                     "The headlines are secondary: the reports themselves are not read here. Opinions, not a signal"),
    },
}

# Said under a view's section list: where the rest of what the view shows comes from.
_ALSO = {
    "stock": "Statements, ratios, estimates, analyst and ownership data of the same ticker: get_company_data.",
    "news": "Headlines of chosen tickers or topics: get_watchlist_news, get_topic_news. One ROT group's headlines and tone, or another market: get_rotation_news; the stocks behind a group and their own news: get_rotation_stock_news.",
}

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,19}$")
_MARKET_RE = re.compile(r"^[A-Z]{2,3}$")
_GROUP_RE = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,9}$")  # XLK, BANK, PF&REIT

_DATE_KEYS = ("date", "d", "t", "time", "week", "period", "month", "as_of", "auction_date", "filed", "published_at")


def section_index(page: str | None) -> str:
    """The sections of one view, as lines for the model's context note. '' for a view with none."""
    sections = PAGES.get(page or "")
    if not sections:
        return ""
    lines = [f"  {name} — {desc}" for name, (_, _, desc) in sections.items()]
    if any("{symbol}" in path for path, _, _ in sections.values()):
        lines.append("  (key = the ticker; left empty it is the one on screen)")
    if any("{market}" in str(params) for _, params, _ in sections.values()):
        lines.append("  (key = the market code on screen, e.g. US, TH, JP)")
    if any("{group}" in str(params) for _, params, _ in sections.values()):
        lines.append("  (rotation_members key = the group: an ETF such as XLK, or a SET code such as BANK)")
    if page in _ALSO:
        lines.append(f"  {_ALSO[page]}")
    return "\n".join(lines)


def all_sections() -> str:
    """`page: section, section` for every view — the tool description."""
    return "; ".join(f"{page}: {', '.join(sections)}" for page, sections in PAGES.items())


Shape = Callable[[Any, int], Any]


def lookup(page: str, section: str, key: str = "", focus: list[str] | None = None,
           symbols: list[str] | None = None) -> tuple[str, dict, Shape | None]:
    """Backend path, params and shaping function of one section, its placeholders filled.

    `key` is what the model named (a ticker, a market), `focus` the tickers on
    screen, `symbols` the watchlist. Raises with what does exist, or with what is
    missing — the text goes back to the model.
    """
    page = page.strip().lower()
    section = section.strip().lower()
    sections = PAGES.get(page)
    if not sections:
        raise RuntimeError(f"no page '{page}' — pages with data: {', '.join(PAGES)}")
    entry = sections.get(section)
    if not entry:
        raise RuntimeError(f"no section '{section}' on {page} — sections: {', '.join(sections)}")
    path, params, _ = entry
    key = key.strip().upper()

    values: dict[str, str] = {}
    wanted = path + " " + " ".join(str(v) for v in params.values())
    if "{symbol}" in wanted:
        symbol = key or (focus[0].strip().upper() if focus else "")
        if not symbol:
            raise RuntimeError("which ticker? pass key=<symbol> — no ticker is on screen")
        # It becomes part of a URL on this machine: a ticker and nothing else.
        if not _SYMBOL_RE.match(symbol):
            raise RuntimeError(f"'{symbol}' is not a ticker")
        values["{symbol}"] = symbol
    if "{market}" in wanted:
        market = key or "US"
        if not _MARKET_RE.match(market):
            raise RuntimeError(f"'{market}' is not a market code — e.g. US, TH, JP")
        values["{market}"] = market
    if "{group}" in wanted:
        if not key:
            raise RuntimeError("which group? pass key=<ETF or SET code>, e.g. XLK or BANK")
        if not _GROUP_RE.match(key):
            raise RuntimeError(f"'{key}' is not a ROT group code")
        values["{group}"] = key
    if "{symbols}" in wanted:
        if not symbols:
            raise RuntimeError("the watchlist is empty — use get_watchlist_news with the tickers you mean")
        values["{symbols}"] = ",".join(symbols[:30])

    def fill(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        for name, replacement in values.items():
            value = value.replace(name, replacement)
        return value

    return fill(path), {k: fill(v) for k, v in params.items()}, _SHAPES.get((page, section))


# ── Shapes: a long table cut down to what a question is about ────────────────

_TILE = ("s", "sec", "d1", "w52", "d50", "d200", "hi", "rv", "pe")


def _heatmap(data: Any, points: int) -> Any:
    """~275 tiles → the market in a page: breadth, each sector, the movers, the giants."""
    tiles = [t for t in (data.get("tiles") or []) if isinstance(t, dict) and t.get("d1") is not None]
    if not tiles:
        return data

    def row(t: dict) -> dict:
        out = {k: t[k] for k in _TILE if t.get(k) is not None}
        if t.get("cap"):
            out["cap_bn"] = round(t["cap"] / 1e9, 1)
        return out

    sectors: dict[str, dict] = {}
    for name in sorted({t.get("sec") or "?" for t in tiles}):
        members = [t for t in tiles if (t.get("sec") or "?") == name]
        cap = sum(t.get("cap") or 0 for t in members)
        best = max(members, key=lambda t: t["d1"])
        worst = min(members, key=lambda t: t["d1"])
        sectors[name] = {
            "names": len(members),
            "d1_cap_weighted": round(sum((t.get("cap") or 0) * t["d1"] for t in members) / cap, 2) if cap else None,
            "up": sum(t["d1"] > 0 for t in members),
            "down": sum(t["d1"] < 0 for t in members),
            "best": f"{best['s']} {best['d1']:+.2f}",
            "worst": f"{worst['s']} {worst['d1']:+.2f}",
        }
    by_move = sorted(tiles, key=lambda t: t["d1"], reverse=True)
    n = max(3, points // 2)
    return {
        "market": data.get("market"), "currency": data.get("currency"), "as_of": data.get("asOf"),
        "partial": data.get("partial"), "names": len(tiles),
        "breadth": {"up": sum(t["d1"] > 0 for t in tiles), "down": sum(t["d1"] < 0 for t in tiles)},
        "fields": "d1 = 1-day %, w52 = 52-week %, d50 / d200 = % from the 50 / 200-day average, "
                  "hi = % from the 52-week high, rv = relative volume, cap_bn = market cap, billions",
        "sectors": sectors,
        "gainers": [row(t) for t in by_move[:n]],
        "losers": [row(t) for t in by_move[-n:][::-1]],
        "largest": [row(t) for t in sorted(tiles, key=lambda t: t.get("cap") or 0, reverse=True)[:10]],
        "_note": f"{n} gainers and {n} losers of {len(tiles)} names — ask for more points for more of them",
    }


_OPTION = ("strike", "lastPrice", "bid", "ask", "impliedVolatility", "volume", "openInterest")


def _options(data: Any, points: int) -> Any:
    """A chain of ~100 contracts → the `points` strikes nearest the money, each side."""
    if not isinstance(data, dict):
        return data
    money = data.get("atmStrike") or data.get("spot") or 0

    def near(rows: Any) -> list[dict]:
        rows = [r for r in (rows or []) if isinstance(r, dict) and r.get("strike") is not None]
        kept = sorted(sorted(rows, key=lambda r: abs(r["strike"] - money))[:points], key=lambda r: r["strike"])
        return [{k: r[k] for k in _OPTION if r.get(k) is not None} for r in kept]

    out = {k: v for k, v in data.items() if k not in ("calls", "puts", "expirations")}
    out["expirations"] = (data.get("expirations") or [])[:12]
    out["calls"], out["puts"] = near(data.get("calls")), near(data.get("puts"))
    total = len(data.get("calls") or []) + len(data.get("puts") or [])
    out["_note"] = f"the {points} strikes nearest the money of each side, of {total} contracts — more points for the wings"
    return out


def _iv_at(rows: list[dict], m: float, reach: float = 0.0) -> float | None:
    """IV at moneyness `m` between the bracketing strikes — lib/options-term.ts ivAtMoneyness."""
    below = above = None
    for r in rows:
        iv, mo = r.get("iv"), r.get("moneyness")
        if not isinstance(iv, (int, float)) or not isinstance(mo, (int, float)) or iv <= 0:
            continue
        if mo <= m and (below is None or mo > below["moneyness"]):
            below = r
        if mo >= m and (above is None or mo < above["moneyness"]):
            above = r
    if below and above:
        if above["moneyness"] == below["moneyness"]:
            return (below["iv"] + above["iv"]) / 2
        w = (m - below["moneyness"]) / (above["moneyness"] - below["moneyness"])
        return below["iv"] + w * (above["iv"] - below["iv"])
    lone = below or above
    if lone and reach > 0 and abs(lone["moneyness"] - m) <= reach:
        return lone["iv"]
    return None


def _origin(data: dict) -> dict:
    """Said first when the figures are not live: the saved session they were read from."""
    return {k: data[k] for k in ("asOf", "saved") if data.get(k)}


def _surface(data: Any, points: int) -> Any:
    """~1,000 contracts of the surface → one row per expiry, as the OPT term panel reads it."""
    if not isinstance(data, dict):
        return data
    from datetime import date

    spot = data.get("spot") or 0
    today = date.fromisoformat(data["saved"]["session"]) if data.get("saved") else date.today()
    # Two-sided quotes only: outside US hours Yahoo zeroes bid/ask and leaves placeholder IVs.
    every = [r for r in (data.get("surface") or []) if isinstance(r, dict)]
    rows = [r for r in every if "bid" not in r or ((r.get("bid") or 0) > 0 and (r.get("ask") or 0) > 0)]
    term = []
    for exp in data.get("expirations") or []:
        try:
            days = (date.fromisoformat(exp) - today).days
        except (TypeError, ValueError):
            continue
        mine = [r for r in rows if r.get("expiry") == exp]
        calls = [r for r in mine if r.get("type") == "call"]
        puts = [r for r in mine if r.get("type") == "put"]
        sides = [v for v in (_iv_at(calls, 0, 2.5), _iv_at(puts, 0, 2.5)) if v is not None]
        atm = sum(sides) / len(sides) if sides else None
        p90, c110 = _iv_at(puts, -10), _iv_at(calls, 10)
        move = spot * atm / 100 * (days / 365) ** 0.5 if atm is not None and spot and days > 0 else None
        term.append({
            "expiry": exp, "days": days, "contracts": len(mine),
            "atm_iv_pct": None if atm is None else round(atm, 2),
            "put90_iv_pct": None if p90 is None else round(p90, 2),
            "call110_iv_pct": None if c110 is None else round(c110, 2),
            "skew_vol_pts": None if p90 is None or c110 is None else round(p90 - c110, 2),
            "move_1sd": None if move is None else round(move, 4),
            "move_1sd_pct": None if move is None or not spot else round(move / spot * 100, 2),
        })
    return {
        "symbol": data.get("symbol"), "spot": spot, "term": term, **_origin(data),
        "unquoted_contracts_dropped": len(every) - len(rows),
        "_note": "ATM = IV at moneyness 0 between the bracketing strikes, mean of call and put; "
                 "90/110 = put IV at -10%, call IV at +10%; move = spot * ATM * sqrt(days/365)",
    }


def _gex(data: Any, points: int) -> Any:
    """GEX payload → key levels, the `points` strikes with the largest |net|, expiries, a thin profile."""
    if not isinstance(data, dict) or not data.get("available"):
        return data
    out = {k: v for k, v in data.items() if k not in ("strikes", "profile")}
    strikes = sorted(data.get("strikes") or [], key=lambda s: abs(s.get("netGex") or 0), reverse=True)
    out["strikes_largest"] = sorted(strikes[:points], key=lambda s: s["strike"])
    profile = data.get("profile") or []
    out["profile_every_5th"] = profile[::5]
    out["_note"] = (f"the {min(points, len(strikes))} strikes with the largest net gamma of {len(strikes)} "
                    "within ±20% — more points for more; money in USD of underlying per 1% move")
    return out


def _dte(data: Any, points: int) -> Any:
    """DTE groups → every figure, each profile thinned to every 5th point."""
    if not isinstance(data, dict) or not data.get("available"):
        return data
    out = dict(data)
    out["buckets"] = [
        {**b, "oi": {**b["oi"], "profile": (b["oi"].get("profile") or [])[::5]}}
        for b in data.get("buckets") or []
    ]
    out["_note"] = "profile = net GEX (OI) if spot moved, every 5th of 61 points over spot ±15%"
    return out


def _tape(data: Any, points: int) -> Any:
    """Hedge test → the fit, the verdict inputs, the `points` newest days."""
    if not isinstance(data, dict) or "groups" not in data:
        return data
    out = {k: v for k, v in data.items() if k != "days"}
    days = list(reversed(data.get("days") or []))
    out["days_newest"] = days[:points]
    out["_note"] = (f"the {min(points, len(days))} newest of {len(days)} days — more points for more; "
                    "b = change in next-bar flow imbalance per 1 bp of the last bar's move")
    return out


_ARTICLE = ("symbol", "primary_symbol", "title", "url", "source", "published_at", "summary", "topic")


def _articles(data: Any, points: int) -> Any:
    """News rows without the fields only the panel uses."""
    if not isinstance(data, dict):
        return data
    rows = [{k: (a[k][:300] if k == "summary" else a[k]) for k in _ARTICLE if a.get(k)} for a in data.get("articles", [])]
    return {"as_of": data.get("as_of"), "articles": rows}


def _poly_event(ev: dict, outcomes: int) -> dict:
    outs = ev.get("outcomes") or []
    # One of N: the likeliest (sorted so). A ladder: the rungs nearest 50 %.
    keep = (list(range(min(outcomes, len(outs)))) if ev.get("neg_risk")
            else (ev.get("headline") or list(range(len(outs))))[:outcomes])
    return {
        "title": ev.get("title"), "theme": ev.get("theme"), "ends": (ev.get("end") or "")[:10],
        "vol24": round(ev.get("vol24") or 0), "n_outcomes": ev.get("n_outcomes"), "url": ev.get("url"),
        "outcomes": [{k: outs[i].get(k) for k in ("label", "p", "d1", "d7")} for i in keep if i < len(outs)],
        # Other events of the same series (FOMC March, April …): lead outcome only.
        "series": [{k: sb.get(k) for k in ("title", "label", "p", "d1")} for sb in (ev.get("siblings") or [])[:6]],
    }


def _poly_board(data: Any, points: int) -> Any:
    """The board without the fields only the cards use: per theme the busiest
    events, each with the outcomes a card shows (one of N: the likeliest; a
    ladder: the rungs nearest 50 %)."""
    if not isinstance(data, dict):
        return data
    per_theme = max(3, min(12, points // 5))
    return {
        "as_of": data.get("as_of"),
        "movers": [_poly_event(e, 4) for e in data.get("movers") or []],
        "themes": {t.get("id"): [_poly_event(e, 5) for e in (t.get("events") or [])[:per_theme]]
                   for t in data.get("themes") or [] if t.get("events")},
    }


_EVENT = ("date", "category", "kind", "tag", "title", "symbol", "impact", "detail", "source")


def _calendar(data: Any, points: int) -> Any:
    """~70 dated events → what is still ahead, nearest first. `shrink` reads a
    dated list as a series and would keep its far end: next month, not this week."""
    if not isinstance(data, dict):
        return data
    events = [e for e in (data.get("events") or []) if isinstance(e, dict)]
    today = str(data.get("as_of") or "")
    ahead = [e for e in events if str(e.get("date") or "") >= today or e.get("due")]
    n = max(points, 10) * 2

    def row(e: dict) -> dict:
        out = {k: e[k] for k in _EVENT if e.get(k)}
        if e.get("estimated"):
            out["date_is_estimated"] = True
        if e.get("due"):
            out["due_unread"] = True
        if e.get("done"):
            out["done"] = True
        if e.get("theses"):
            out["theses"] = [t.get("symbol") for t in e["theses"]]
        return {**out, **earnings_briefs.short(e)}

    return {
        "as_of": today, "window": [data.get("start"), data.get("end")],
        "events": [row(e) for e in ahead[:n]],
        "sources": data.get("sources"),
        "_note": f"the nearest {min(n, len(ahead))} of {len(ahead)} events from today on "
                 f"({len(events) - len(ahead)} earlier ones left out) — ask for more points for more of them",
    }


_ROT = ("id", "name", "kind", "industry", "d1", "w1", "m1", "m3", "m1_vs_bench", "quadrant", "mom_dir",
        "n_members", "coverage_pct")
_MEMBER = ("symbol", "name", "sector", "weight", "market_cap", "price", "d1", "w1", "m1", "m3",
           "m1_vs_bench", "quadrant")


def _rotation(data: Any, points: int) -> Any:
    """35 TH groups / 35 US rows → split by kind, so no list is long enough for
    `shrink` to cut (it would keep the bottom of a table sorted by return)."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        return data
    out: dict[str, Any] = {k: data[k] for k in ("bench", "bench_m1", "as_of", "definition") if data.get(k)}
    for r in data["rows"]:
        out.setdefault(f"{r.get('kind')}s", []).append({k: r[k] for k in _ROT if r.get(k) is not None})
    return out


def _rotation_members(data: Any, points: int) -> Any:
    """Up to ~75 holdings → the largest by weight, with what the group is."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        return data
    n = max(points, _TABLE_ROWS)
    rows = data["rows"]
    return {
        **{k: data[k] for k in ("group", "bench", "bench_m1", "as_of", "currency", "error") if data.get(k)},
        "members": [{k: r[k] for k in _MEMBER if r.get(k) is not None} for r in rows[:n]],
        "_note": f"largest {min(n, len(rows))} of {len(rows)} members by weight — ask for more points for the rest",
    }


def _breadth(data: Any, points: int) -> Any:
    """Names by state instead of 42 rows, and one day in ten of the year."""
    b = data.get("breadth") if isinstance(data, dict) else None
    if not b:
        return data
    names = {way: {state: ", ".join(m["name"] for m in b["markets"] if m[way] == state)
                   for state in ("down", "mixed", "up")} for way in ("local", "usd")}
    return {**{k: b[k] for k in ("as_of", "total", "missing")}, "local": b["local"], "usd": b["usd"],
            "markets": names, "falling_by_day": {d["date"]: f"local {d['local']}, usd {d['usd']}"
                                                 for d in b["history"][::-1][::10]}}


def _iv_minimum(data: Any, points: int) -> Any:
    """Per expiry one row (fit parameters dropped — the minimum and its quality are the answer)."""
    if not isinstance(data, dict) or not isinstance(data.get("slices"), list):
        return data
    rows = []
    for s in data["slices"]:
        m, fit, cal = s.get("minimum") or {}, s.get("fit") or {}, s.get("calendar") or {}
        row = {"expiry": s.get("expiry"), "days": s.get("days"), "forward": s.get("forward")}
        if m:
            row.update(strikeLowest=m.get("strike"), vsForwardPct=m.get("distancePct"),
                       ivLowestPct=m.get("ivPct"), atmIvPct=m.get("atmIvPct"),
                       quotedRange=m.get("inRange"), rmseIvPct=fit.get("rmseIvPct"),
                       points=fit.get("usedPoints"))
            top = s.get("maximum") or {}
            if top:
                row.update(strikeHighest=top.get("strike"), ivHighestPct=top.get("ivPct"),
                           highestWing=top.get("wing"))
            if cal and not cal.get("ok"):
                row["calendarArbitrageVs"] = cal.get("vs")
        else:
            row["unavailable"] = s.get("reason")
        rows.append(row)
    return {**_origin(data), **{k: data[k] for k in ("symbol", "spot", "ivModel", "sample", "coordinate", "rangePct",
                                    "lowest", "highest", "fitted", "calendarFlags") if k in data},
            "slices": rows}


def _research(data: Any, points: int) -> Any:
    """Survey tables as label → figures (no list for `shrink` to cut: a median without its
    neighbours misleads), and the newest few headlines of each source."""
    if not isinstance(data, dict) or "news" not in data:
        return data
    spf, sme = data["spf"].get("survey"), data["sme"].get("survey")
    out: dict[str, Any] = {"pending": data.get("pending") or None}
    if sme:
        out["ny_fed_sme"] = {
            **{k: sme.get(k) for k in ("period", "prev_period", "released", "url")},
            "unit": "%; [median, previous survey's median, p25, p75]",
            **{g["title"]: {r["label"]: str([r["median"], r["prev"], r["p25"], r["p75"]]) for r in g["rows"]}
               for g in sme["groups"]},
        }
    if spf:
        out["philly_fed_spf"] = {
            **{k: spf.get(k) for k in ("period", "released", "url")},
            "changes": " | ".join(spf["headlines"]), "unit": "new (previous survey)",
            **{t["title"]: {f"{r['group']} {r['label']}": ", ".join(
                f"{c} {v['new']} ({v['prev']})" for c, v in zip(t["columns"], r["values"])) for r in t["rows"]}
               for t in spf["tables"]},
        }
    out["bofa_as_printed"] = {r["id"]: {
        **{k: r[k] for k in ("state", "value", "prev", "values", "day", "age_days", "old")},
        "outlets": ", ".join(f"{p['outlet']} {p['value']} <{p['url']}>" for p in r["reports"]) or None,
    } for r in data["figures"]["rows"]}
    for n in data["news"]:
        out[n["id"]] = {"source": n["label"], "note": n["note"], "error": n["error"],
                        "total": len(n["items"]),
                        "newest": {f"{a['published_at'][:10]} {a['outlet']} #{i + 1}": f"{a['title']} <{a['url']}>"
                                   for i, a in enumerate(n["items"][:6])}}
    return out


_SHAPES: dict[tuple[str, str], Shape] = {
    ("news", "research"): _research,
    ("tail", "breadth"): _breadth,
    ("options", "iv-min"): _iv_minimum,
    ("market", "rotation_us"): _rotation,
    ("market", "rotation_th"): _rotation,
    ("market", "rotation_members"): _rotation_members,
    ("market", "rotation_members_th"): _rotation_members,
    ("calendar", "events"): _calendar,
    ("heatmap", "market"): _heatmap,
    ("stock", "options"): _options,
    ("options", "chain"): _options,
    ("options", "term"): _surface,
    ("options", "cone"): _surface,
    ("options", "gex"): _gex,
    ("options", "gex-flow"): _gex,
    ("options", "dte"): _dte,
    ("options", "tape"): _tape,
    ("news", "watchlist"): _articles,
    ("news", "feed"): _articles,
    ("news", "polymarket"): _poly_board,
}


def _stamp(item: Any) -> str | None:
    """The date of one observation, when it carries one."""
    if isinstance(item, dict):
        for key in _DATE_KEYS:
            value = item.get(key)
            if isinstance(value, str) and value[:4].isdigit():
                return value
    if isinstance(item, (list, tuple)) and item and isinstance(item[0], str) and item[0][:4].isdigit():
        return item[0]
    return None


def fit(data: Any, points: int, max_chars: int) -> Any:
    """`shrink`, with fewer points when the answer would not fit in one tool result.

    A result cut off at the character limit loses its end — for a series, the
    newest observations. Halving the points keeps the latest ones and says so.
    """
    asked = points
    while True:
        out = shrink(data, points)
        size = len(json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":")))
        if size <= max_chars or points <= 5:
            break
        points = max(5, points // 2)
    if points != asked and isinstance(out, dict):
        out = {"_note": f"{asked} points did not fit in one result; showing the latest {points}", **out}
    return out


def shrink(data: Any, points: int) -> Any:
    """Cut every long series in a response to its latest `points` observations.

    A 573-day history is most of a section's size and almost never what a
    question needs; the model asks for more points when it does. Which end is
    "latest" is read from the dates (newest-first lists keep their head). The
    cut is stated in place, so the model knows the series goes further back.
    """
    if isinstance(data, dict):
        # Empty fields say nothing and a wide table has many of them.
        return {
            k: shrink(v, points) for k, v in data.items()
            if v is not None and v != "" and v != [] and v != {}
        }
    if isinstance(data, float):
        return round(data, 6)       # 0.9137000000000001 is noise, and it is paid for per character
    if not isinstance(data, list):
        return data
    if len(data) <= max(points, _TABLE_ROWS):
        return [shrink(v, points) for v in data]
    first, last = _stamp(data[0]), _stamp(data[-1])
    newest_first = bool(first and last and first > last)
    kept = data[:points] if newest_first else data[-points:]
    return {
        "_series": f"latest {points} of {len(data)} observations — ask for more points to go further back",
        "rows": [shrink(v, points) for v in kept],
    }
