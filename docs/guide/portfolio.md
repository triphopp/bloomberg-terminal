# PORT: the book

Key `5` or `p`. Everything here is worked out by one accounting engine in Rust, so every page shows the same cost, NAV and
exposure.

*All figures in these pictures belong to an invented book.*

## PORTFOLIO

![Positions](../images/positions.png)

| Tab | What it is for |
|---|---|
| **POSITIONS** | Open lots per account: cost, value, today, unrealised, stop. Options sit under the stock they belong to |
| **RECORD** | Enter a stock or option trade, or read a broker slip on this machine |
| **CASH** | Balances, dividends, investing costs, loans, the reserve, and every movement of money |
| **HISTORY** | Past trades in stocks and options |

`m` records money that moved and `Shift+M` a trade, from any view and on a phone. From where, to where, how much, which
day: whether that is a deposit, a transfer or a currency conversion follows from the two places.

### Loans and the reserve

![Loans](../images/loans.png)

A loan's principal is a debt, not a cost and not a profit; interest and fees are the cost. NAV and returns do not move for
a loan. An instalment counts as paid when you record it. *What if* and *Compare offers* only calculate.

![Reserve](../images/reserve.png)

The reserve is a jar for the instalments, kept in cash or in a share you hold. It is a label: putting money in changes
neither cash nor NAV. It tells you how much the coming payments need beyond the least your dividends have paid.

## ANALYTICS

![Analytics](../images/analytics.png)

| Section | What it answers |
|---|---|
| **GROWTH · VALUE · INDEX · REALIZED P&L** | How the book did, by month, and against an index |
| **CAPITAL** | From money put in to NAV, line by line; what is left after loans and investing costs |
| **ROTATION · ALLOCATION** | What the book moved into, by your own themes, sector or account |
| **ACCOUNTS · SECTOR · TOP SYMBOLS** | Where the result came from |
| **DIVIDENDS** | Income by asset, dividend growth, what reinvesting did |

- **Growth is time-weighted:** a deposit is never a gain. **XIRR** beside it counts when the money arrived.
- **Cost is the average cost** of the lots, at the exchange rate of the day each was bought.
- **P&L splits** into price and currency.

## RISK

![Risk: what needs action](../images/risk.png)

Six figures, then what needs action today. **TRADE GUARD** holds your own rules: a stop per position, caps per holding and
sector, a daily loss limit, smaller size after a drawdown. `HOLD` needs a reason and comes back for review. Change the
rules in SETTINGS.

![Risk: each day](../images/risk-each-day.png)

- **Risk each day**: how much the book was likely to move on every past day, beside its usual range and SPY.
- **What moves the book**: each holding's share of the swing beside its share of the money.
- **Can the bad-day figure be trusted**: how often losses went past the line, against how often they should have.
- Options are priced again in every scenario, not approximated by their delta.

## TOOLS

THESES, RESEARCH, QUESTIONS and TRACK are described in [the research workspace](research.md).

- **IMPORT** reads an existing trade history from a spreadsheet.
- **AUDIT** rebuilds stock cards and cash from the journal, matches them with broker evidence, and lists every edit made
  to money.
