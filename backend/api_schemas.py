"""
Response shapes the frontend gets as generated TypeScript (2026-12-11).

Until now every response type was written twice — the backend returns a dict,
and a hand-written `interface` in the frontend guesses its fields. Nothing kept
the two together. A model here is the one place a shape is written:

1. The route names it with `responses={200: {"model": X}}`. That puts it in
   the OpenAPI document and changes nothing at run time: unlike
   `response_model`, the response is not validated, filtered or re-serialised,
   so adding a model can never break an endpoint.
2. `python backend/scripts/dump_api_schema.py` writes `lib/api-schema.json`
   (the models of `SCHEMAS`, as OpenAPI components), and
   `npm run gen:api-types` turns it into `lib/api-types.gen.ts`.
3. `tests/test_api_schemas.py` holds it honest: the committed JSON must equal
   what the models produce, and each route in `CONTRACTS` is called and its
   real answer validated against the model with extra fields forbidden — a
   field added to, renamed in or dropped from the response fails the test
   until the model (and so the TypeScript) follows. CI's frontend job checks
   the generated TypeScript is up to date with the JSON.

Adding a shape: a model here (+ `SCHEMAS`), the route's `responses=`, a row in
`CONTRACTS` with how the test can call it offline, then run the two
generators. A frontend type for that response imports from
`@/lib/api-types.gen` — never hand-write it again.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Shape(BaseModel):
    # forbid = the contract test fails on a field the model does not know.
    model_config = ConfigDict(extra="forbid")


# ── /api/providers ──────────────────────────────────────────────────────────


class ProviderStatus(_Shape):
    """One quote vendor as `sources.registry.status()` reports it."""

    name: str
    label: str
    healthy: bool
    active: bool
    auto_failover: bool
    last_served: bool = Field(
        description="True when this vendor served (part of) the latest quote batch."
    )


class ProvidersOut(_Shape):
    """GET /api/providers — also the `providers` part of the heartbeat."""

    active: str
    providers: list[ProviderStatus]


# ── /api/rs/* (backend/rs_rating.py) ────────────────────────────────────────


class RsRow(_Shape):
    """One ranked share of a session. Percentiles are 0–99 over the ranked names of its own market."""

    symbol: str = Field(description="Yahoo spelling (BRK-B, PTT.BK)")
    name: str | None
    sector: str | None
    industry: str | None
    exch: str | None
    mcap: float | None
    close: float | None = Field(description="last adjusted close of the session")
    rs_raw: float | None = Field(description="(1+S_stock)/(1+S_reference)*100 over the same dates")
    rs: int | None = Field(description="RS percentile today")
    rs_1m: int | None = Field(description="RS percentile with data cut 20 sessions back")
    rs_3m: int | None
    rs_6m: int | None
    mom12_1: float | None = Field(description="12-month return skipping the last 21 sessions, %")
    mom_pct: int | None
    from_high: float | None = Field(description="% from the 52-week high (≤ 0)")
    ret3m: float | None = Field(
        None, description="price return over the last 63 sessions, %, NOT against the reference "
        "(absent in files computed before 2026-12-15)")
    vs200: float | None = Field(
        None, description="% the last close is above (+) / below (−) its 200-session average; "
        "null under 200 sessions of history")
    adv50: float | None = Field(description="average traded value, 50 sessions, in the market's currency")
    liquid: bool


class RsListItem(RsRow):
    industry_rs: int | None = Field(description="the industry's percentile among industries")
    falling: bool | None = Field(
        None, description="the price itself is falling: ret3m < 0 and below the 200-session "
        "average; null when one of them is unknown")


class _RsMarket(_Shape):
    market: str = Field(description="US · TH — each market is ranked on its own")
    reference: str = Field(description="what every share is measured against: SPY · TDEX (SET50)")
    currency: str = Field(description="USD · THB — of close, mcap and adv50")


class RsUniverse(_Shape):
    id: str = Field(description="sp500 · set")
    name: str
    source: str
    as_of: str | None = Field(description="date of the member list used")


class RsCounts(_Shape):
    members: int = Field(description="index members in the holdings file")
    universe: int
    downloaded: int
    ranked: int
    liquid: int


class RsIndustry(_Shape):
    industry: str
    sector: str | None
    n: int
    median: float = Field(description="median member RS percentile")
    median_3m: float | None
    top: list[str]
    rs: int | None = Field(description="percentile among industries")


class RsListOut(_RsMarket):
    """GET /api/rs/list — one session's rows, filtered and sorted."""

    session: str | None
    computed_at: str | None
    sort: str
    liquid: bool
    total_matching: int
    returned: int
    offset: int
    complete: bool
    universe: RsUniverse | None = None
    counts: RsCounts | None
    price_fields: bool | None = Field(
        None, description="the session's rows carry ret3m / vs200 (false = computed before 2026-12-15)")
    not_falling: int | None = Field(
        None, description="sort=fall only: names left out because their price is not falling")
    items: list[RsListItem]
    error: str | None = None


class RsHistoryPoint(_Shape):
    session: str
    rs: int | None
    rs_raw: float | None


class RsSymbolOut(_RsMarket):
    """GET /api/rs/symbol/{symbol} — the latest row of one symbol (ranked: false when not)."""

    symbol: str
    session: str | None
    computed_at: str | None
    ranked: bool
    universe: RsUniverse | None = None
    counts: RsCounts | None
    row: RsRow | None = None
    industry: RsIndustry | None = None
    history: list[RsHistoryPoint] | None = None
    error: str | None = None


class RsStatusOut(_RsMarket):
    """GET /api/rs/status — the nightly job on this machine and the latest file."""

    mode: str = Field(description="auto · never · off (RS_RATING)")
    root: str = Field(description="drive (shared folder) or local")
    device: str
    expected_session: str = Field(description="the latest session whose data should be out (TH: a weekday, holiday or not)")
    latest_session: str | None
    sessions: int
    universe: RsUniverse | None = None
    counts: RsCounts | None
    computed_at: str | None
    computed_by: str | None
    claim: dict | None = Field(description="who is computing expected_session (device, heartbeat)")
    running: bool
    phase: str | None = Field(description="session · universe · metadata · prices · compute")
    done: int
    total: int
    waiting: str | None = Field(description="why the run is paused (Yahoo cooldown, or another market first)")
    last_error: str | None
    last_run: dict | None
    last_check: str | None


# ── /api/rates/curve (backend/routers/rates.py) ─────────────────────────────


class RateRow(_Shape):
    """One tenor of a government bond curve on the MARKET MONITOR board."""

    id: str = Field(description='"US 10Y" — the row key (hide / select), never shown')
    country: str = Field(description="US · JP")
    tenor: str = Field(description='"10Y"')
    label: str = Field(description='what the row shows: "10Y Note", "3M Bill", "30Y Bond", "10Y JGB"')
    source: str = Field(description='where the value is read: "FRED DGS10", "MOF"')
    value: float = Field(description="yield, %")
    changeBp: float | None = Field(description="bp vs the previous observation")
    ytdBp: float = Field(description="bp vs the first observation of the year")
    sparkline1: list[float]
    chartSymbol: str | None = Field(
        description="what the chart opens: a Yahoo yield index (^TNX, intraday) or a daily "
        "series of this row's own source (UST:7Y, JGB:10Y — rate_series.py); null when none"
    )
    chartNote: str | None = Field(description="what that chart draws, in words")
    asOf: str = Field(description="date of the value")


class RatesCurveOut(_Shape):
    """GET /api/rates/curve — US Treasury (FRED) + JGB (MOF) curves as board rows."""

    us: list[RateRow]
    jp: list[RateRow]
    usError: str | None = Field(description="set when FRED_API_KEY is missing")
    jpSource: str = Field(description="mof · fred (OECD monthly 10Y, when MOF is down)")
    jpStale: bool
    asOf: str


# ── /api/news/research (backend/research_feed.py) ───────────────────────────


class SpfPair(_Shape):
    prev: float | None = Field(description="the previous survey's figure; null = not asked then")
    new: float | None


class SpfRow(_Shape):
    group: str = Field(description='"Quarterly data", "Annual data (…)"')
    label: str = Field(description='"2026:Q4"')
    values: list[SpfPair] = Field(description="one per entry of the table's columns")


class SpfTable(_Shape):
    title: str
    columns: list[str]
    rows: list[SpfRow]


class SpfSurvey(_Shape):
    period: str = Field(description='"2026 Q4"')
    released: str | None
    url: str
    headlines: list[str] = Field(description="the release's own section headings")
    tables: list[SpfTable]


class SpfPart(_Shape):
    error: str | None
    pulled: str | None
    survey: SpfSurvey | None


class SmeRow(_Shape):
    label: str
    median: float = Field(description="%")
    p25: float | None
    p75: float | None
    prev: float | None = Field(description="median of the survey before; null = not asked then")
    n: int | None = Field(description="respondents who answered")


class SmeGroup(_Shape):
    title: str
    rows: list[SmeRow]


class SmeSurvey(_Shape):
    period: str = Field(description='"October 2026"')
    prev_period: str | None
    released: str | None = Field(description="the day the questions went out")
    url: str
    data_url: str
    groups: list[SmeGroup]


class SmePart(_Shape):
    error: str | None
    pulled: str | None
    survey: SmeSurvey | None


class ResearchHeadline(_Shape):
    title: str
    outlet: str
    url: str
    published_at: str


class ResearchNews(_Shape):
    id: str = Field(description="bofa · bull_bear · pulse · jpm · gs")
    label: str
    note: str
    error: str | None
    pulled: str | None
    items: list[ResearchHeadline]


class PressReport(_Shape):
    outlet: str
    title: str
    url: str
    day: str = Field(description="the day the story was written")
    value: float = Field(description="the figure this story printed")


class PressFigure(_Shape):
    """A BofA figure as news stories printed it; never BofA's own number."""

    id: Literal["cash", "bull_bear"]
    state: Literal["confirmed", "single", "disagree", "none"] = Field(
        description="confirmed = two or more outlets print it; single = one story; disagree = no figure is ahead")
    value: float | None = Field(description="cash: %, bull_bear: 0–10; null = nothing to stand on, `values` says what was printed")
    prev: float | None = Field(description="the figure before it, as the same stories print it")
    period: str | None = Field(description="cash: the survey's month; bull_bear: the Friday of the weekly note")
    day: str | None = Field(description="the day it was first printed")
    age_days: int | None
    old: bool = Field(description="older than its next issue should be")
    values: list[float] = Field(description="every figure printed for this issue")
    reports: list[PressReport]


class PressFigures(_Shape):
    error: str | None
    pulled: str | None
    rows: list[PressFigure]


class ResearchOut(_Shape):
    """GET /api/news/research — two Fed surveys with numbers, five sources as headlines,
    and two BofA figures as the press printed them."""

    spf: SpfPart
    sme: SmePart
    news: list[ResearchNews]
    figures: PressFigures
    pending: list[str] = Field(description="sources being read now — ask again shortly")


# ── /api/world-breadth (backend/world_breadth.py) ───────────────────────────


class BreadthCount(_Shape):
    down: int = Field(description="below both the 50-day and the 200-day average")
    mixed: int = Field(description="between the two")
    up: int = Field(description="above both")


class BreadthMarket(_Shape):
    symbol: str = Field(description="the US-listed country fund that stands for the market")
    name: str
    local: Literal["down", "mixed", "up"]
    usd: Literal["down", "mixed", "up"]


class BreadthDay(_Shape):
    date: str
    local: int = Field(description="markets falling, each in its own currency")
    usd: int = Field(description="markets falling, counted in US dollars")


class WorldBreadth(_Shape):
    as_of: str = Field(description="the closed US session the counts are of")
    total: int
    local: BreadthCount
    usd: BreadthCount
    markets: list[BreadthMarket]
    missing: list[str] = Field(description="markets without enough prices")
    history: list[BreadthDay] = Field(description="the last 252 sessions, oldest first")


class WorldBreadthOut(_Shape):
    """GET /api/world-breadth — our own count, context only: not in the TAIL risk level."""

    breadth: WorldBreadth | None = Field(description="null until the first pull is in")
    error: str | None
    pulled: str | None
    pending: bool = Field(description="prices are being read now — ask again shortly")


# ── /api/tape/{symbol}/phase (backend/analytics/gex_phase.py) ───────────────


class GexPhaseLambda(_Shape):
    """λ over one slice of a day's bars."""

    lambda_: float = Field(alias="lambda", description="bp of return per unit of flow imbalance")
    se: float
    n: int = Field(description="bars used")


class GexPhaseUsual(_Shape):
    """The stock's usual λ for a day, from the days before it."""

    lambda_: float = Field(alias="lambda", description="mean λ/σ of the earlier days × this day's σ")
    se: float = Field(description="standard error of that mean")
    days: int = Field(description="earlier days averaged (≥ 3)")
    scaled: bool = Field(description="false = the day has no σ yet, plain mean of the earlier λ")


class GexPhaseReading(_Shape):
    """One GEX reading the tape recorder kept."""

    at: str | None
    spot: float | None
    net: float | None
    gross: float | None
    x: float | None = Field(description="net ÷ gross, convention sign")
    xFlow: float | None
    signedShare: float | None
    zeroGamma: float | None
    toZero: float | None


class GexPhasePosterior(_Shape):
    mean: float
    sd: float
    pLong: float


class GexPhaseGamma(_Shape):
    mean: float
    q05: float
    q95: float
    convention: float


class GexPhaseDistance(_Shape):
    """D = 1 + λ·γ with its band."""

    mean: float
    lo: float
    hi: float
    convention: float
    loopGain: float
    gamma: GexPhaseGamma
    measured: bool = Field(description="false = read no number off this D, see gap")
    gap: str | None = Field(description="why not: days (too few) · band (too wide to tell) · null")
    days: int = Field(description="days with a posterior γ")
    daysNeeded: int


class GexPhaseDay(_Shape):
    date: str
    rows: int
    volume: float
    readings: list[GexPhaseReading]
    x: float | None
    xFlow: float | None
    toZero: float | None
    lambda_: float | None = Field(alias="lambda", description="this day's own λ — mostly noise")
    lambdaSe: float | None
    sigma: float | None = Field(description="sd of the same bars' returns, bp")
    lambdaUsual: GexPhaseUsual | None = Field(description="the λ to read first")
    lambdaQuote: GexPhaseLambda | None = Field(description="Webull-sided prints only")
    lambdaOpen: GexPhaseLambda | None = Field(description="first openMinutes of the session")
    lambdaRest: GexPhaseLambda | None
    lambdaNorm: float | None = Field(description="λ ÷ σ")
    distance: GexPhaseDistance | None
    vr: float | None
    vrBlocks: int | None
    noise: float | None
    posterior: GexPhasePosterior | None


class GexPhaseRelation(_Shape):
    days: int
    slope: float
    intercept: float
    corr: float


class GexPhaseOut(_Shape):
    """GET /api/tape/{symbol}/phase — newest day first."""

    symbol: str
    barSeconds: int
    flow: str = Field(description="all · quote")
    source: str = Field(description="sip (every print, Alpaca, NBBO quote rule) · webull (the recorder)")
    daysUsed: int
    live: bool = Field(description="today's session is open and its tape still growing")
    openMinutes: int
    days: list[GexPhaseDay]
    relation: GexPhaseRelation | None
    relationNorm: GexPhaseRelation | None
    notes: list[str]
    legend: dict[str, str]
    reading: str
    asOf: str


#: Every model that goes into lib/api-schema.json, in a stable order.
# ── /api/options/* read from a saved session (backend/chain_source.py) ──────


class SavedChainStamp(_Shape):
    """Which saved chain an options answer was made from."""

    session: str = Field(description="US session, YYYY-MM-DD")
    slot: str | None = Field(description="last | open | mid")
    at: str = Field(description="when the quotes are from, UTC (the close, when read after it)")
    readAt: str | None
    quotedShare: float | None = Field(description="near-the-money contracts with a bid and an ask, 0–1")
    reason: str = Field(description="blank | failed (Yahoo, market shut) | picked | scenario")
    note: str
    scenario: str | None = None


class ChainQuotes(_Shape):
    nearShare: float | None = Field(description="near-the-money contracts with a bid and an ask, 0–1")
    thin: bool = Field(description="under half of them: the minutes after the open, or a shut market")


class ChainOrigin(_Shape):
    """The part every options answer shares: from which moment its quotes are."""

    asOf: str | None = Field(description="UTC moment of a saved chain's quotes; null = read now")
    saved: SavedChainStamp | None
    quotes: ChainQuotes | None


class OptionsLastVerified(_Shape):
    session: str
    at: str
    sameCode: bool


class OptionsLiveCheck(_Shape):
    """backend/chain_canary.py: has the code that is running been seen to work on Yahoo?"""

    state: str = Field(description="verified | failed | pending_live")
    codeHash: str
    lastVerified: OptionsLastVerified | None
    session: str | None = None
    at: str | None = None
    failed: list[str] = []


class SavedSession(_Shape):
    session: str
    slots: list[str]
    at: str
    quotedShare: float | None
    expiries: int


class SavedScenario(_Shape):
    name: str
    at: str
    why: str


class OptionRate(_Shape):
    """The short rate options are priced at (risk_free.py)."""

    continuous: float
    quoted: float
    source: str | None
    asOf: str | None


class OptionTermsOut(_Shape):
    """GET /api/options/{symbol}/terms"""

    symbol: str
    exercise: Literal["american", "european"]
    rate: OptionRate


class SavedSessionsOut(_Shape):
    """GET /api/options/{symbol}/saved-sessions"""

    symbol: str
    keepSessions: int
    sessions: list[SavedSession]
    scenarios: list[SavedScenario]
    liveCheck: OptionsLiveCheck


# ── Order flow: footprint (crypto + US SIP) and DARK (US SIP) ───────────────

class FootprintLevel(_Shape):
    """One row of a candle: [priceLow, priceHigh) on the response's grid."""

    priceLow: float
    priceHigh: float
    buyVol: float
    sellVol: float
    offVol: float | None = Field(description="US: off-exchange (FINRA ADF/TRF) volume in the row, either side; null for crypto")
    neutralVol: float | None = Field(description="US: volume without a side (auction crosses), on top of buyVol + sellVol; null for crypto")


class FootprintCandle(_Shape):
    openTime: int = Field(description="ms; crypto = UTC, US = exchange wall clock read as UTC (the chart's own stamp)")
    open: float
    high: float
    low: float
    close: float
    volume: float
    trades: int | None
    levels: list[FootprintLevel] = Field(description="empty when the candle's rows are not read")
    totalBuyVol: float
    totalSellVol: float
    coverage: float | None = Field(description="share of the volume the rows hold (US: the signed share); null without rows")
    minDelta: float | None
    maxDelta: float | None
    offVol: float | None = Field(description="US: off-exchange volume of the candle; null for crypto")
    sweepBuyVol: float | None = Field(description="US: intermarket-sweep volume, buyer side; null for crypto")
    sweepSellVol: float | None = Field(description="US: intermarket-sweep volume, seller side; null for crypto")


class OrderflowProgress(_Shape):
    day: str
    pages: int
    prints: int


class OrderflowDayError(_Shape):
    day: str
    error: str | None


class FootprintOut(_Shape):
    """GET /api/crypto/footprint/{symbol} (Binance) and GET /api/orderflow/{symbol}/footprint (US, SIP)."""

    symbol: str
    interval: str
    step: float
    pending: int = Field(description="candles (crypto) / sessions (US) still being read")
    candles: list[FootprintCandle]
    source: str
    signing: str = Field(description="how each print's side was decided")
    plan: str | None = Field(description="US: basic (15 min behind) | plus (real-time); null for crypto")
    delayedMinutes: int
    live: bool = Field(description="US: the websocket is extending today's session (sip_stream.py); false for crypto")
    through: int | None = Field(description="US: how far the data reaches, ms on the exchange wall clock read as UTC; null for crypto")
    progress: list[OrderflowProgress]
    errors: list[OrderflowDayError]
    days: list[str] = Field(description="US: sessions held, oldest first; empty for crypto")


class DarkLevel(_Shape):
    price: float
    priceLow: float
    priceHigh: float
    offVol: float
    share: float | None = Field(description="of all off-exchange volume in the window")
    buyVol: float
    sellVol: float
    days: list[str]


class DarkPrint(_Shape):
    time: int = Field(description="ms, exchange wall clock read as UTC")
    price: float
    size: float
    notional: float
    side: int = Field(description="+1 buy, −1 sell, 0 unsigned")
    off: bool


class DarkSweep(_Shape):
    time: int
    side: int
    size: float
    notional: float
    priceLow: float
    priceHigh: float
    prints: int


class DarkDay(_Shape):
    day: str
    volume: float
    off: float
    offShare: float | None
    complete: bool


class DarkFlowOut(_Shape):
    """GET /api/orderflow/{symbol}/dark — context for where size traded, never a signal."""

    symbol: str
    step: float
    levels: list[DarkLevel]
    blocks: list[DarkPrint]
    sweeps: list[DarkSweep]
    days: list[DarkDay]
    blockMin: float
    sweepMin: float
    source: str
    signing: str
    plan: str
    delayedMinutes: int
    live: bool = Field(description="US: the websocket is extending today's session (sip_stream.py); false for crypto")
    through: int | None = Field(description="US: how far the data reaches, ms on the exchange wall clock read as UTC; null for crypto")
    pending: int
    progress: list[OrderflowProgress]
    errors: list[OrderflowDayError]


# ── OPT → TAPE · HEDGE CHECK (analytics/tape_flow.py) ───────────────────────

class HedgeGroupFit(_Shape):
    """f[k+1] = a_day + b·r[k] + c·f[k] + e over one group of days; HC1 errors."""

    b: float
    seB: float
    tB: float | None
    c: float
    seC: float
    bars: int
    days: int


class HedgeGroups(_Shape):
    long: HedgeGroupFit | None
    short: HedgeGroupFit | None
    unknown: HedgeGroupFit | None
    all: HedgeGroupFit | None


class HedgeDifference(_Shape):
    shortMinusLong: float
    se: float
    t: float | None


class HedgeDay(_Shape):
    date: str
    group: Literal["long", "short", "unknown"] = Field(description="sign of the day's first GEX reading")
    gexNet: float | None
    gexGross: float | None
    spot: float | None
    rows: int
    b: float | None
    seB: float | None
    coveredShare: float
    holes: int
    prints: int
    volume: float
    quoteSidedShare: float | None = Field(description="share of volume the best bid / ask decided")
    retAutocorr: float | None
    hedgeSharesPer1Pct: float | None
    hedgeShareOfVolume: float | None


class HedgeTestOut(_Shape):
    """GET /api/tape/{symbol}/hedge-test — context for how moves may behave, never a direction."""

    symbol: str
    barSeconds: int
    flow: Literal["all", "quote"]
    gexBy: Literal["all", "0-1", "30-45"]
    engine: str
    source: str = Field(description="sip (every print, Alpaca) | webull (prints recorded until 2026-12-24)")
    daysStored: int = Field(description="days with a GEX reading")
    daysUsed: int
    groups: HedgeGroups
    difference: HedgeDifference | None
    enough: bool
    minDays: int
    days: list[HedgeDay]
    model: str
    reading: str
    asOf: str
    sipPending: int | None = Field(description="SIP sessions still to pull for those days; null for webull")
    sipProgress: list[OrderflowProgress]
    sipErrors: list[OrderflowDayError]


# ── /api/v2/portfolio/risk/line ─────────────────────────────────────────────

RiskState = Literal["NORMAL", "AFTER_GAIN", "DRAWDOWN"]


class RiskLinePoint(_Shape):
    """One day of the book. Fractions of NAV unless named _thb; σ annualised."""

    date: str
    nav: float
    gross: float | None = Field(description="Σ|exposure| ÷ NAV, options as delta × underlying")
    net: float | None = Field(description="Σ exposure ÷ NAV, signed: below 0 the book is short")
    beta: float | None = Field(description="beta-adjusted exposure, × NAV: the book's move when SPY moves 1%; "
                               "60 days of returns on SPY's same day + day before")
    beta_se: float | None = Field(description="standard error of beta")
    top1: float | None
    top5: float | None
    eff_n: float | None = Field(description="(Σ|e|)² ÷ Σe² — how many equal positions the book is like")
    options_share: float = Field(description="share of gross exposure that is option delta")
    sigma: float | None = Field(description="ex-ante σ: today's weights × the last 60 days of returns")
    sigma_hold: float | None = Field(description="σ of yesterday's quantities at today's prices")
    decision: float | None = Field(description="sigma − sigma_hold: what that day's trades did to σ")
    cvar: float | None = Field(description="1-day CVaR 95% from the last 250 days, fraction of NAV; "
                               "every option priced again in every scenario")
    cvar_iv: Literal["HELD", "MOVED"] | None = Field(
        description="which case gave cvar: the options' IV held, or moved with the VIX; null with no options")
    cvar_thb: float | None
    gain_thb: float | None = Field(description="gain since the first day, net of flows")
    cvar_of_gain: float | None = Field(description="cvar_thb ÷ gain_thb when the gain is positive")
    bench_sigma: float | None = Field(description="the same σ of SPY in THB")
    twr_index: float
    drawdown: float | None
    r_back: float | None = Field(description="TWR return of the last 20 days")
    state: RiskState | None
    iv_assumed: bool


class RiskLineParams(_Shape):
    vol_window: int
    tail_window: int
    alpha: float
    lookback: int
    ahead: int
    gain_quantile: float
    dd_cut: float
    bench: str


class RiskLineBehaviour(_Shape):
    state: RiskState
    days: int
    mean_added: float | None = Field(description="mean σ the next 10 days' trades added")
    share_added: float | None = Field(description="share of days after which trades added σ")
    ratio_ahead: float | None = Field(description="σ 10 days later ÷ the book's median σ")


class RiskLineTopDay(_Shape):
    date: str
    decision: float
    sigma: float | None
    state: RiskState | None
    symbols: list[str]


class RiskLineLot(_Shape):
    """One option lot at the close of `latest.date`. Fractions of NAV unless named _thb."""

    id: str = Field(description="the trade that opened the lot, as in /open-positions options[].id")
    cvar: float | None = Field(description="1-day CVaR 95% of the lot by itself; never added across lots")
    cvar_thb: float | None
    part: float | None = Field(description="mean loss of the lot on the book's worst days: the parts add up "
                               "to latest.cvar with the shares' own; below 0 = it pays on those days")
    part_thb: float | None


class RiskLineOut(_Shape):
    """GET /api/v2/portfolio/risk/line — the book's own past, never a signal."""

    scope: str | None = None
    start: str | None = None
    end: str | None = None
    engine: str
    params: RiskLineParams | None = None
    sigma_median: float | None = None
    gain_cut: float | None = None
    latest: RiskLinePoint | None = None
    lots: list[RiskLineLot] = Field([], description="the option lots held at the close of latest.date")
    behaviour: list[RiskLineBehaviour] = []
    top_days: list[RiskLineTopDay] = []
    points: list[RiskLinePoint]
    warnings: list[str]
    twr_pct: float | None = None
    live_deltas: int = Field(0, description="option lots of the newest day priced with POSITIONS' delta")
    note: str | None = None


# ── GET /api/v2/portfolio/summary ────────────────────────────────────────────


class PortfolioAccount(_Shape):
    """A row of portfolio_accounts."""

    id: str
    name: str
    broker: str | None = None
    country: str
    currency: str
    account_type: str | None = None
    is_active: int | None = None
    created_at: str | None = None
    updated_at: str | None = None
    markets: str | None = None
    ledger_mode: str
    ledger_cutover: str | None = None
    ledger_cutover_baseline: str | None = None
    ledger_cutover_at: str | None = None
    fund_id: str | None = None


class SubCash(_Shape):
    """An account's cash by sub-account, carried on from the day it was stated (sub_cash.py)."""

    day: str = Field(description="the day of the EDIT that stated it")
    balances: dict[str, float] = Field(description="{sub-port id: its cash now}")
    unassigned: float = Field(description="cash of the account no sub-account can be named for")


class AccountStatOut(_Shape):
    """One account. `*_base` is in the report currency, `*_native` in the account's own."""

    account: PortfolioAccount
    total_trades: int
    open_count: int
    wins: int
    losses: int
    win_rate: float
    pnl_native: float
    pnl_base: float = Field(description="realized P&L, closed options included")
    pnl_economic_native: float
    pnl_economic_base: float
    ytd_realized_native: float
    ytd_realized_base: float
    ytd_economic_realized_native: float
    ytd_economic_realized_base: float
    ytd_closed: int
    total_income: float
    total_income_base: float
    total_invested: float
    total_invested_base: float
    total_dividends: float
    total_dividends_base: float = Field(description="received: its pay date has come")
    pending_dividends: float
    pending_dividends_base: float = Field(description="declared, not paid yet: in no cash, NAV or return")
    options_open_count: int
    options_mv_base: float = Field(description="what the options are worth; counts toward NAV")
    options_cost_base: float
    options_unrealized_base: float
    options_realized_base: float
    options_delta_notional_base: float = Field(description="what the options are exposed to; never NAV")
    open_cost_base: float = Field(description="cost of everything still open, entry-date FX")
    cash_base: float = Field(description="idle cash: derived + adjustment + fx, summed in THB (a USD report shows it at the "
                             "live rate). An estimate, not a broker balance, "
                             "until cash_opening_day is set: then the broker's balances + the entries since")
    cash_derived_base: float = Field(description="invested + realized + dividends received - open cost")
    entry_fees_base: float
    cash_adjustment_base: float = Field(description="sum of the cash reconciliation offsets: in THB each at the FX "
                                        "of its own day, in a USD report at today's")
    cash_fx_base: float = Field(description="FX gain of foreign cash since the ledger cutover (cash_fx.py). In a USD report: "
                                "what the THB cash at the live rate differs from its USD parts by. Set from the broker: whatever else the wallets hold (FX, conversion cost, fees)")
    cash_reconciled_at: str | None = Field(description="date of the latest reconciliation, null if never")
    cash_opening_day: str | None = Field(description="the day its cash was set from the broker (broker_opening.py)")
    sub_cash: SubCash | None = Field(description="null until the balance of each sub-account was stated once")


class PortfolioSummaryOut(_Shape):
    accounts: list[AccountStatOut]
    total_pnl_base: float
    total_economic_pnl_base: float
    total_ytd_realized_base: float
    total_ytd_economic_realized_base: float
    total_options_mv_base: float
    total_options_unrealized_base: float
    total_options_realized_base: float
    total_options_delta_notional_base: float
    total_open_cost_base: float
    total_cash_base: float
    total_cash_derived_base: float
    total_cash_adjustment_base: float
    total_cash_fx_base: float
    cash_is_estimate: bool = Field(description="false once every active account has been reconciled at least once")
    ytd_year: int
    global_win_rate: float
    base_currency: str
    thb_per_usd: float
    thb_per_usd_status: Literal["live", "last", "assumed"] = Field(
        description="last = no live rate, the last one known; assumed = none was ever read on this machine")
    thb_per_usd_as_of: str | None = Field(description="the day of a `last` rate, else null")


# ── /api/v2/portfolio/open-positions ────────────────────────────────────────
# The totals of the book engine (bt_core::book, backend/book_core.py). The lots
# themselves are `trades` / option rows with computed columns, not modelled yet.

class BookExposureOut(_Shape):
    key: str = Field(description="provider symbol, upper case")
    quoted: bool = Field(description="false = the holding has no provider symbol, so no price history")
    label: str
    currency: str
    stock: float = Field(description="market value of the shares, shorts negative")
    options: float = Field(description="delta notional of its options")
    net: float = Field(description="stock + options")
    price: float | None = Field(description="last price of the shares, native")
    entry_value: float = Field(description="entry price x shares of the long lots, native")
    shares: float


class BookLeverageOut(_Shape):
    stocks: float
    options: float
    total: float = Field(description="shares and options of one symbol netted first")


class NetDeltaOut(_Shape):
    underlying: str
    shares: float = Field(description="as if this many shares were held")
    usd: float


class OptionTotalsOut(_Shape):
    lots: int
    longs: int
    shorts: int
    short_calls: int
    no_greeks: int = Field(description="lots without a delta: the delta figures leave them out")
    delta_notional: float | None
    known_value: float = Field(description="market value of the lots that have a delta")
    long_value: float
    delta_usd: float | None = Field(description="delta exposure")
    gamma_usd: float | None = Field(description="delta exposure added per 1% move")
    theta_usd: float | None = Field(description="per calendar day")
    vega_usd: float | None = Field(description="per 1 point of IV")
    long_premium_usd: float
    net_delta: list[NetDeltaOut] = Field(description="per underlying, largest first")
    delta_notional_up1: float | None = Field(description="after the one underlying rises 1%; null with several")


class HeldOut(_Shape):
    lots: int
    cost: float = Field(description="what was paid, at the rate of each entry day")
    value: float = Field(description="as it counts in NAV")
    pnl: float = Field(description="value - cost = price_pnl + fx_pnl")
    pnl_pct: float | None = Field(description="percent of the cost; null when nothing was paid")
    price_pnl: float = Field(description="the price move, at today's rate")
    fx_pnl: float = Field(description="the currency's move on the entry value")
    day_pnl: float | None = Field(description="today's move of the day_lots lots that have one; null = not known")
    day_lots: int = Field(description="fewer than lots = day_pnl leaves some out; an option lot never has one")
    day_prior: float = Field(description="what those lots were worth at the previous close")


class HeldBookOut(_Shape):
    stocks: HeldOut
    options: HeldOut
    total: HeldOut


class AccountHeldOut(HeldBookOut):
    account_id: str


class BookTotalsOut(_Shape):
    base_currency: str
    stocks: float = Field(description="market value, shorts negative; a lot without a quote at its entry price")
    options: float = Field(description="market value (premium), short lots negative")
    cash: float
    cash_known: bool
    nav: float = Field(description="stocks + options + cash; never delta notional")
    unpriced: int = Field(description="stock lots carried at entry for want of a quote")
    gross: float
    net: float
    short: float
    risk_nav: float = Field(description="nav, or gross when nav <= 0: what risk weights divide by")
    exposure: list[BookExposureOut]
    leverage: BookLeverageOut | None = Field(description="multiples of NAV; null until the cash is known")
    option_totals: OptionTotalsOut
    held: HeldBookOut = Field(description="cost, value and P&L of what is held")
    accounts: list[AccountHeldOut] = Field(description="the same per account that holds something")


class OpenPositionsOut(_Shape):
    positions: list[dict[str, Any]]
    options: list[dict[str, Any]]
    book: BookTotalsOut
    thb_per_usd: float


class OpenPositionsLastOut(_Shape):
    """GET /api/v2/portfolio/open-positions/last (book_last.py)."""
    as_of: str | None = Field(description="when these prices were read; null = nothing saved for today's book")
    payload: OpenPositionsOut | None


# ── /api/v2/ledger/broker-opening ────────────────────────────────────────────


class BrokerWallet(_Shape):
    wallet: str
    currency: str
    label: str | None = Field(description="the wallet's name in the broker's app")


class BrokerBalance(_Shape):
    wallet: str
    currency: str
    balance: str = Field(description="decimal string, as the broker showed it")


class BrokerOpening(_Shape):
    as_of: str
    source_ref: str
    note: str
    adjustment_thb: float | None = Field(description="broker's total - the cash PORT had on that day; not a gain")
    balances: list[BrokerBalance]


class BrokerYearEnd(_Shape):
    as_of: str
    state: Literal["soon", "due"]


class BrokerOpeningAccount(_Shape):
    account_id: str
    name: str
    currency: str
    wallets: list[BrokerWallet]
    openings: list[BrokerOpening] = Field(description="newest first")
    locked: bool = Field(description="the period up to the newest opening is closed")
    year_end: BrokerYearEnd | None = Field(description="the year-end still to be set, 28 Dec to 31 Jan")


class BrokerOpeningsOut(_Shape):
    accounts: list[BrokerOpeningAccount]
    suggested_as_of: str = Field(description="the last US session that has closed")


class BrokerOpeningWallet(_Shape):
    wallet: str
    currency: str
    broker: str
    journal: str
    difference: str


class BrokerOpeningEntry(_Shape):
    book_date: str
    trade_date: str
    type: str
    symbol: str | None
    wallet: str
    currency: str
    net_cash: str


class BrokerOpeningResult(_Shape):
    account_id: str
    as_of: str
    wallets: list[BrokerOpeningWallet]
    replaces: bool = Field(description="the same day was set before")
    starts_journal: bool = Field(description="the account kept no cash journal until now")
    broker_total_thb: float
    cash_before_thb: float = Field(description="PORT's cash at the end of that day before this")
    adjustment_thb: float
    entries_after: int = Field(description="entries dated later, which move the balance from there")
    latest_after: list[BrokerOpeningEntry]


class ClosingBalance(_Shape):
    wallet: str
    currency: str
    label: str | None
    balance: str = Field(description="decimal string, as the broker showed it")
    before: str | None = Field(description="what the close of the same day before this one said")


class ClosingItem(_Shape):
    label: str
    amount_thb: float


class ClosingGap(_Shape):
    broker_total_thb: float
    cash_before_thb: float
    adjustment_thb: float = Field(description="broker_total_thb - cash_before_thb; never a gain")
    explained: list[ClosingItem] = Field(description="what the user says it was made of")
    unexplained_thb: float
    sub_balances: dict[str, float] | None = Field(description="{sub-account: what it held}; null = one total")


class ClosingField(_Shape):
    field: str
    old: str | None
    new: str | None


class ClosingEntryRow(_Shape):
    at: str
    action: Literal["INSERT", "UPDATE", "DELETE"]
    table: Literal["trades", "cash_ledger", "dividends", "option_trades", "cash_adjustments"]
    day: str
    label: str
    fields: list[ClosingField] = Field(description="of an UPDATE: what it changed")


class ClosingChanged(_Shape):
    count: int
    entries: list[ClosingEntryRow] = Field(description="the first 20")


class ClosingEntry(_Shape):
    id: str
    account_id: str
    name: str
    kind: Literal["CLOSE", "UNLOCK", "TAKE_BACK"]
    day: str = Field(description="the day closed through, or the one that was opened again")
    at: str = Field(description="when it was done, UTC")
    state: Literal["locked", "unlocked", "replaced", "taken_back"] | None = Field(description="of a CLOSE, now")
    reason: str
    source_ref: str
    balances: list[ClosingBalance]
    gap: ClosingGap | None = Field(description="null: not set from the broker, or replaced before the gap was kept")
    changed: ClosingChanged | None = Field(description="entries of the closed days added, changed or deleted since the close before this one")


class ClosingHistoryOut(_Shape):
    entries: list[ClosingEntry] = Field(description="newest first")


# ── /api/v2/portfolio/subscriptions (backend/subscriptions.py) ───────────────


class SubscriptionPrice(_Shape):
    from_: str = Field(alias="from", description="the first charge at this price")
    price: float


class SubscriptionCostOut(_Shape):
    id: str
    status: Literal["upcoming", "active", "ended", "paid"] = Field(description="paid = paid once, done")
    price: float = Field(description="today's price, in the subscription's currency")
    charges: int = Field(description="how many times it has been charged")
    paid_thb: float = Field(description="each charge at the rate of its own day")
    paid_this_year_thb: float
    per_month_thb: float = Field(description="0 once nothing more is charged for")
    next_date: str | None
    renew_on: str | None = Field(description="a term paid in full: the day of the next charge if the user renews; not counted until then")
    next_price: float | None = Field(description="the price on next_date, or else on renew_on")
    days_left: int | None = Field(description="days to next_date, or else to renew_on; below 0 = waiting to be renewed")
    usable_until: str | None = Field(description="paid up to this day; only when no charge follows")
    can_resume: bool = Field(description="cancelled, and undoing it adds no charge of a past day")


class SubscriptionOut(SubscriptionCostOut):
    name: str
    currency: Literal["THB", "USD"]
    cycle_months: int = Field(description="0 = paid once, on start_date")
    start_date: str
    months: int | None = Field(description="taken for this many months; null = until cancelled")
    cancelled_on: str | None
    prices: list[SubscriptionPrice] = Field(description="oldest first")
    note: str


class SubscriptionTotalsOut(_Shape):
    active: int
    per_month_thb: float
    per_year_thb: float
    paid_thb: float
    paid_this_year_thb: float


class SubscriptionsOut(_Shape):
    as_of: str
    items: list[SubscriptionOut] = Field(description="the soonest charge first")
    totals: SubscriptionTotalsOut


# ── /api/v2/portfolio/loans (backend/loans.py) ───────────────────────────────


class LoanRate(_Shape):
    from_: str = Field(alias="from", description="the first day at this rate")
    rate: float = Field(description="percent a year")


class LoanPlanned(_Shape):
    date: str
    amount: float
    principal: float
    interest: float
    fees: float
    balance: float = Field(description="principal owed after it")


class LoanInstallment(_Shape):
    """One due day. Money goes to the oldest one still short, then to the one coming."""

    date: str
    amount: float = Field(description="of this day alone: what was late before it stays with its own day")
    paid: float
    left: float
    paid_on: str | None = Field(description="the day it was paid in full")
    status: Literal["paid", "late", "part", "missed", "next"] = Field(
        description="late = in full, after its day; next = its day is not over")
    days_late: int = Field(description="after its day: until it was paid, else until today")


class LoanEntry(_Shape):
    id: str
    date: str
    kind: Literal["DRAW", "PAYMENT", "FEE", "CHECK"] = Field(description="CHECK = the lender's own balance")
    amount: float
    fee: float = Field(description="DRAW: kept back by the lender")
    book_amount: float = Field(description="how much of it went into or came out of the portfolio")
    prepay_effect: Literal["SMALLER"] | None
    paid_from: Literal["POCKET", "BOOK"] | None
    account_id: str | None
    note: str
    reversed: bool = Field(description="undone: counted nowhere, the split is null")
    principal: float | None
    interest: float | None
    fees: float | None
    balance: float | None = Field(description="principal owed after it")
    adjusted: float | None = Field(description="CHECK: the lender's figure less ours")
    statement_interest: float | None = Field(description="CHECK: the interest on it, null = not shown")
    replaces: str | None = Field(description="the undone entry this one corrects")
    from_reserve: float = Field(description="PAYMENT: how much of it came out of the reserve")
    saved_on: str = Field(description="the day it was typed")


class LoanPeriod(_Shape):
    months: int
    rate: float = Field(description="percent a year")
    how: Literal["ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "NOTHING", "FIXED"]
    amount: float | None = Field(description="FIXED: paid each time; interest above it joins the debt")


class LoanExtra(_Shape):
    month: int = Field(description="months after the money came")
    amount: float


class LoanPart(_Shape):
    """One period of a PERIODS loan, as it went or is planned to go."""

    from_: str = Field(alias="from")
    to: str = Field(description="its last payment day; the next period starts then")
    rate: float
    how: Literal["ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "NOTHING", "FIXED"]
    payment: float | None = Field(description="the first one asked for in it; null = paid off before")
    balance: float | None = Field(description="principal owed when it is over; null = paid off before")


class LoanCostOut(_Shape):
    id: str
    status: Literal["planned", "upcoming", "open", "overdue", "closed"] = Field(
        description="planned = not borrowed: nothing is owed, only the plan is worked out")
    principal: float
    interest_due: float
    fees_due: float
    owed: float = Field(description="principal + interest + fees, today")
    drawn: float
    paid: float
    paid_principal: float
    paid_interest: float
    paid_fees: float
    interest_cost: float = Field(description="all interest so far, paid or not")
    fee_cost: float
    rate: float = Field(description="percent a year today, as a reducing rate")
    effective_rate: float | None = Field(description="with the fees kept back, over the agreed plan")
    installment: float | None
    next_date: str | None
    next_amount: float | None
    days_left: int | None
    arrears: float
    overdue_since: str | None
    payoff_date: str | None = Field(description="FLEXIBLE: an estimate from `pace`")
    interest_left: float | None = Field(description="still to come until payoff_date")
    interest_month: float = Field(description="a month's interest now: pay less and the debt grows")
    paid_this_month: float
    pace: float | None = Field(description="FLEXIBLE: paid a month lately; null = under 3 months of record")
    needed_per_month: float | None = Field(description="FLEXIBLE with a due date: to be done by then")
    available: float | None = Field(description="left of the credit limit")
    overpaid: float = Field(description="paid above all that was owed: an entry must be wrong")
    to_pay: float | None = Field(description="all the payments still to come until payoff_date")
    whole_cost: float | None = Field(description="interest and fees from the first day to payoff_date")
    share: float = Field(description="how much of the money received went into the portfolio, 0 to 1")
    parts: list[LoanPart] = Field(description="PERIODS, oldest first; empty for every other method")
    installments: list[LoanInstallment] = Field(
        description="every due day so far and the one coming, oldest first; the later ones are in `schedule`")
    schedule: list[LoanPlanned] = Field(description="the payments still to come")


class LoanOut(LoanCostOut):
    name: str
    lender: str
    method: Literal["ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "BULLET", "FLEXIBLE", "PERIODS"]
    frequency_months: int
    term_months: int | None
    first_payment: str | None
    rates: list[LoanRate] = Field(description="oldest first, as agreed (a flat rate stays flat here)")
    rate_basis: Literal["REDUCING", "FLAT"]
    day_count: Literal["ACTUAL", "MONTHLY"]
    compound_unpaid: bool
    contract_installment: float | None = Field(description="typed from the contract; null = worked out")
    min_payment: float | None
    credit_limit: float | None
    due_date: str | None
    planned: bool
    periods: list[LoanPeriod] = Field(description="PERIODS, as agreed")
    extras: list[LoanExtra] = Field(description="PERIODS: payments on top meant to be made")
    note: str
    entries: list[LoanEntry] = Field(description="oldest first")
    pays_from: str | None = Field(description="the account the last payment came out of; null = the user's own pocket")
    checked_on: str | None = Field(description="the last day the lender's balance was entered")
    check_due: bool = Field(description="6 months without the lender's balance")


class LoanInvested(_Shape):
    """The part of all loans that is in the portfolio, each by its `share`."""

    principal: float
    owed: float = Field(description="principal + interest + fees not paid yet")
    cost: float = Field(description="interest and fees so far, paid or not")
    rate: float | None = Field(description="percent a year with fees, weighted by principal; null = nothing owed")


class LoanTotalsOut(_Shape):
    open: int
    owed: float
    principal: float
    interest_cost: float
    fee_cost: float
    invested: LoanInvested


class LoansOut(_Shape):
    as_of: str
    items: list[LoanOut] = Field(description="late first, then the soonest payment, closed last")
    totals: LoanTotalsOut
    reserve: float | None = Field(description="in the reserve, for the next payment; null = not known without the Rust build")


class LoanCase(_Shape):
    case: Literal["NOW", "ONCE", "ONCE_SMALLER", "EACH", "CLOSE", "RATE"] = Field(description="NOW = carrying on")
    rate: float = Field(description="percent a year from tomorrow, as a reducing rate")
    change: float = Field(description="RATE: points on every rate from tomorrow on, never below 0 %; else 0")
    payment: float | None = Field(description="each payment after today; FLEXIBLE: a month")
    payments: int
    payoff_date: str | None
    paid_now: float = Field(description="today, the penalty with it")
    penalty: float
    to_pay: float | None = Field(description="from today to the end, paid_now with it")
    interest: float | None = Field(description="still to come")
    saved: float | None = Field(description="interest and penalty less than NOW; negative = more")
    months_sooner: int | None = Field(description="negative = later")


class LoanWhatIfOut(_Shape):
    items: list[LoanCase] = Field(description="NOW first")


class LoanPaymentPreview(_Shape):
    principal: float
    interest: float
    fees: float
    overpaid: float
    owed: float = Field(description="after it")
    interest_due: float
    owed_before: float
    arrears: float
    arrears_before: float
    payoff_date: str | None
    payoff_before: str | None
    interest_left: float | None
    interest_left_before: float | None


# ── /api/v2/portfolio/reserve (backend/cash_reserve.py) ──────────────────────

class ReserveLoan(_Shape):
    id: str
    name: str
    state: Literal["counted", "planned", "no_plan"] = Field(description="no_plan = no agreed payments; only counted ones are")


class ReservePaid(_Shape):
    id: str
    payments: int
    each: float | None = Field(description="null = they are not all the same")
    amount: float


class ReserveWorking(_Shape):
    """The day that asks for the most, line by line."""

    date: str
    month: int = Field(description="monthly savings made by then")
    loans: list[ReservePaid]
    due: float
    income: float = Field(description="the least the shares held have ever paid in a stretch that long, after tax")
    short: float = Field(description="due less income; negative = income covers it")
    set_aside: float
    gap: float
    save: float


class ReserveMove(_Shape):
    id: str
    date: str
    kind: Literal["SET_ASIDE", "USED", "RELEASED"] = Field(description="USED = went into a loan payment, undone with it")
    amount: float
    held_in: str = Field(description="Yahoo symbol of the share it was put in as or taken out of; empty = cash")
    note: str
    reversed: bool
    balance: float | None = Field(description="in the jar once it was made; null = undone")


class ReserveHolding(_Shape):
    symbol: str = Field(description="Yahoo symbol")
    name: str
    amount: float = Field(description="in the jar as this share, never more than it is worth now")
    less: float = Field(description="put in as this share and not worth that any more (sold, or its price fell): asked of the cash")
    room: float | None = Field(description="worth now and not in the jar; null = no price")
    units: float = Field(description="units that make up `amount`, over every account of the book")
    units_left: float = Field(description="units held that are not in the jar")


class ReserveProfit(_Shape):
    month: str = Field(description="YYYY-MM")
    realized: float = Field(description="made by what was sold in it, options with it; negative = a loss")
    closed: int


class ReserveOut(_Shape):
    """GET /reserve. Baht."""

    as_of: str
    months_ahead: int | None = Field(description="null = until the loans are paid")
    needed: float
    set_aside: float = Field(description="in the jar now")
    save: float = Field(description="each month from now on, whole baht")
    missing: float = Field(description="needed and not in the jar yet")
    in_cash: float = Field(description="the part of set_aside that has to be there in cash")
    holdings: list[ReserveHolding] = Field(description="every share held, the most worth first; the rest of set_aside is in these")
    free: float = Field(description="cash less in_cash; negative = some of it is spent")
    runs_out: str | None = Field(description="the first payment that could not be made if nothing more is put in")
    covers: int = Field(description="how many of `payments` come before that one")
    payments: int
    due: float
    working: ReserveWorking | None = Field(description="null = nothing to pay")
    cash: float
    loans: list[ReserveLoan]
    income_since: str | None = Field(description="first month on record of the dividends, YYYY-MM; null = not measured")
    young: list[str] = Field(description="shares under a year on record: not counted")
    reading: list[str] = Field(description="symbols whose dividends are on their way")
    unread: list[str] = Field(description="symbols whose dividends could not be read: not counted")
    moves: list[ReserveMove] = Field(description="oldest first")
    profits: list[ReserveProfit] = Field(description="this month so far, then the last one")


# ── /api/v2/portfolio/rotation, /themes (PORT → ANALYTICS → ROTATION) ────────


class RotationSeries(_Shape):
    key: str
    values: list[float] = Field(description="open cost at each week-end")
    latest: float
    peak: float
    flow_in: list[float] = Field(alias="in", description="cost of lots opened that week")
    out: list[float] = Field(description="cost of lots closed that week")
    open_symbols: list[str]


class RotationFlows(_Shape):
    flow_in: list[float] = Field(alias="in")
    out: list[float]
    switch: list[float] = Field(description="moved between rows, not in or out of the book")


class RotationMarker(_Shape):
    date: str
    kind: Literal["cut"]
    pct: float
    value_from: float = Field(alias="from")
    to: float
    label: str


class RotationOptions(_Shape):
    premium_paid: list[float]
    premium_received: list[float]
    realized: list[float]
    delta_notional: list[float]
    delta_known: list[int] = Field(description="opens of the week whose greeks were captured")
    opens: list[int]
    closes: list[int]
    keys: list[list[str]]
    underlyings: list[list[str]]
    outside: int


class RotationPlacement(_Shape):
    symbol: str
    key: str = Field(description="the row it is drawn on")
    placed: bool = Field(description="false = nobody has said where it belongs")
    open: bool = Field(description="a lot of it is held now")


class RotationOut(_Shape):
    weeks: list[str]
    series: list[RotationSeries]
    total: list[float]
    base: list[float]
    base_key: str | None
    base_open_symbols: list[str]
    flows: RotationFlows
    markers: list[RotationMarker]
    options: RotationOptions
    excluded: int
    flat_since: str | None = Field(description="first week of a flat opening run cut from the chart")
    base_currency: Literal["USD", "THB"]
    group: Literal["theme", "sector", "account"]
    base_mode: Literal["legacy", "none"]
    basis: Literal["open_lot_entry_cost"]
    views: dict[str, str] = Field(description="theme → the view it stands for; empty by sector / account")
    placements: list[RotationPlacement] = Field(description="empty by account")
    choices: list[str] = Field(description="rows a symbol can be put on")


class RotationTheme(_Shape):
    name: str
    view: str


class RotationThemesOut(_Shape):
    v: int
    updated: str
    themes: list[RotationTheme]
    symbols: dict[str, str] = Field(description="symbol → theme")
    sectors: dict[str, str] = Field(description="ETF / future → what it holds")


class DividendAmounts(_Shape):
    """Received = the pay date has come; pending = declared, not paid yet."""

    received: float
    pending: float
    received_native: dict[str, float] = Field(description="per currency paid in, never added together")
    pending_native: dict[str, float]
    pending_count: int
    next_day: str | None = Field(description="the first day more money arrives")


class DividendPayout(_Shape):
    asset: str
    amount: float = Field(description="received + pending")
    pending: float
    per_unit: float = Field(description="in `currency`, each ex-date once")
    currency: str
    payments: int
    last_day: str


class DividendPeriod(_Shape):
    period: str = Field(description="2026-12 / 2026-Q4 / 2026")
    total: float
    received: float
    pending: float
    received_native: dict[str, float]
    payouts: list[DividendPayout] = Field(description="largest first")


class CashAdjustmentOut(_Shape):
    """One row of /cash/adjustments: what an EDIT of the cash balance stored."""

    id: str
    account_id: str
    date: str
    amount: float = Field(description="the broker's balance minus the cash on screen, in `currency`")
    currency: str
    target_balance: float | None = Field(description="what the broker showed")
    derived_before: float | None
    category: str
    note: str
    sub_balances: dict[str, float] | None = Field(
        description="{sub-port id: what it held}, in `currency`; null when the edit was one total")
    created_at: str | None
    updated_at: str | None


class DividendTotalsOut(_Shape):
    """/dividends/totals — bt_core::dividend, the one place dividends are added up."""

    base_currency: str
    today: str
    total: DividendAmounts
    accounts: dict[str, DividendAmounts]
    months: list[DividendPeriod]
    quarters: list[DividendPeriod]
    years: list[DividendPeriod]


class SessionQuoteOut(_Shape):
    """Extended-hours quote of one symbol. A side whose print is not of the
    exchange's today is null; its date stays."""

    market_state: str | None
    regular_price: float | None
    pre_price: float | None
    pre_change: float | None
    pre_change_pct: float | None = Field(description="% from the last close")
    pre_date: str | None
    post_price: float | None
    post_change: float | None
    post_change_pct: float | None
    post_date: str | None
    ovn_price: float | None = Field(description="20:00-04:00 ET, only when a source has a print")
    ovn_change: float | None
    ovn_change_pct: float | None


class PremarketOut(_Shape):
    """/premarket. Two maps: a Thai holding and a US underlying can share a ticker."""

    quotes: dict[str, SessionQuoteOut] = Field(description="open stock positions, by bare symbol")
    underlyings: dict[str, SessionQuoteOut] = Field(description="stocks behind the open options, by ticker")


class ProxyRatio(_Shape):
    ratio: float = Field(description="future ÷ fund, median of the last bars both traded")
    bars: int
    spread: float = Field(description="(highest − lowest) ÷ median of those bars")
    asOf: str = Field(description="UTC start of the latest bar both traded")


class ProxyLevel(_Shape):
    price: float = Field(description="on the future")
    proxyPrice: float = Field(description="on the fund: the strike, or the zero-gamma price")
    callOi: float
    putOi: float
    rank: int | None = Field(description="1 = most open interest in the band; null = not ranked")
    callWall: bool
    putWall: bool
    zeroGamma: bool


class ProxyLevelsOut(_Shape):
    """GET /api/options/{symbol}/proxy-levels (GC=F ← GLD), ascending by price."""

    symbol: str
    proxy: str
    available: bool
    reason: str | None
    ratio: ProxyRatio | None
    oiAsOf: str | None = Field(description="US session the open interest is of")
    capturedAt: str | None = Field(description="UTC, YYYY-MM-DD HH:MM:SS")
    live: bool
    maxDte: int
    bandPct: float
    levels: list[ProxyLevel]
    notes: list[str]


# ── /api/v2/portfolio/nav-index (nav_history.py, bt_core::perf) ─────


class NavIndexPoint(_Shape):
    """One day of the time-weighted equity curve."""

    date: str
    nav: float
    flow: float = Field(description="capital_flow + adjustment_flow")
    capital_flow: float = Field(description="deposits / withdrawals")
    adjustment_flow: float = Field(description="cash reconciliation offsets — not money moved")
    return_pct: float
    port_index: float = Field(description="100 on the first day")
    bench_index: float | None = Field(description="100 on the first day, in base_currency")
    suspect: bool = Field(description="|return| > 50% in a day: usually a flow nobody recorded")
    estimated: bool = Field(description="rebuilt later from closing prices, not captured that day")
    observed: bool = Field(description="restated basis: the day was also observed")
    restate_gap_pct: float | None = Field(description="restated against observed, %")


class NavIndexOut(_Shape):
    """GET /api/v2/portfolio/nav-index — the book against an index, flows removed."""

    benchmark: str = Field(description="empty = no index line asked for")
    benchmark_currency: str | None
    benchmark_available: bool = Field(
        description="false = no closes that cover the span: no line, no return, no excess")
    benchmark_resampled_from: Literal["1h"] | None = Field(
        description="the index's daily closes were rebuilt from these bars (Yahoo sent too few)")
    base_currency: str
    points: list[NavIndexPoint]
    n_days: int
    suspect_days: int
    start: str | None
    end: str | None
    port_twr_pct: float | None
    bench_pct: float | None
    excess_pct: float | None
    net_flow: float
    net_capital_flow: float
    net_adjustment_flow: float
    estimated_until: str | None
    observed_days: int = Field(description="restated: days that also have an observation")
    gap_days: int = Field(description="restated: days further than 0.5% from what was observed")
    basis: Literal["observed", "restated"] = Field(description="the layer the curve is drawn from")
    note: str | None = Field(None, description="why there is no curve, or no index line")


# ── /api/v2/portfolio/years (book_years.py, bt_core::years) ─────


class BookYear(_Shape):
    """One calendar year of the book. No NAV on record = null, never 0."""

    year: str = Field(description="'2026', or 'ALL' for the whole")
    start: str | None = Field(description="the day it is measured from: the last one of an earlier year")
    end: str | None
    from_first_day: bool = Field(description="measured from the book's first day with a NAV instead")
    start_nav: float | None
    end_nav: float | None
    net_flow: float | None = Field(description="deposits less withdrawals")
    adjustment: float | None = Field(description="corrections of the cash figure: neither money moved nor profit")
    profit: float | None = Field(description="end_nav - start_nav - net_flow - adjustment")
    return_pct: float | None = Field(description="time-weighted, as the GROWTH curve")
    bench_pct: float | None
    excess_pct: float | None
    std_pct: float | None = Field(
        description="annualised sample deviation of its daily returns (x sqrt 252); null under two returns")
    bench_std_pct: float | None
    estimated: bool = Field(description="a day of it was rebuilt from closing prices")
    realized: float = Field(description="closes of the year less `entry_fees`, as /summary")
    entry_fees: float = Field(description="buy fees paid in the year")
    closed: int
    wins: int
    losses: int
    win_rate: float | None
    dividends: float = Field(description="received in the year, by pay date")


class BookYearsOut(_Shape):
    """GET /api/v2/portfolio/years — newest year first; the current one is always there."""

    base_currency: str
    years: list[BookYear]
    total: BookYear
    basis: Literal["observed", "restated"]
    benchmark: str
    benchmark_available: bool


# ── /api/health/errors ──────────────────────────────────────────────────────


class AppError(_Shape):
    """One problem of ours in logs/errors.jsonl, however often it happened."""

    id: str
    group: str = Field(description="logger, our deepest frame and the exception, or the page's panel")
    level: Literal["CRITICAL", "ERROR", "WARNING"]
    count: int
    first: str = Field(description="first time in the window, this machine's clock")
    last: str
    message: str


class AppErrorsOut(_Shape):
    """GET /api/health/errors — newest problem first."""

    hours: float
    errors: list[AppError]


# ── parts of a /api/calendar event ──────────────────────────────────────────


class BriefLine(_Shape):
    """One sentence of an earnings brief and the lines of the release it rests on."""

    th: str
    source: list[str]


class BriefResult(_Shape):
    key: str
    basis: Literal["", "GAAP", "non-GAAP"]
    name: str
    value: str
    prev: str = Field(description="the quarter before; empty = not in the release")
    year_ago: str
    guided: str = Field(description="what the release a quarter earlier guided to for this quarter; empty = nothing to compare")
    source: list[str]


class BriefGuidance(_Shape):
    key: str
    basis: Literal["", "GAAP", "non-GAAP"]
    name: str
    period: str
    scope: Literal["quarter", "year", "later"]
    value: str
    now: str = Field(description="the same figure of the quarter just reported; empty = none")
    also: str = Field(description="the same guidance on the other basis, when it differs")
    source: list[str]


class EarningsBrief(_Shape):
    """What a company said when it reported, in Thai (backend/earnings_briefs.py)."""

    symbol: str
    filed: str
    url: str
    model: str
    period: str
    next_period: str
    overview: list[BriefLine]
    results: list[BriefResult]
    guidance: list[BriefGuidance]
    outlook: list[BriefLine]
    watch: list[BriefLine]


class CompanyGuided(_Shape):
    """Before the day: what the company itself guided to for the quarter it will report."""

    period: str
    filed: str
    url: str
    rows: list[BriefGuidance]


class CalMetric(_Shape):
    """A tracked number that waits on a date of the question calendar."""

    id: str
    ref: str | None
    title: str
    role: str
    thesis_id: str | None
    period: str
    expected: str
    value: str | None = Field(description="null = not recorded yet")
    verdict: str | None = Field(description="IN_LINE · ABOVE · BELOW · OFF")
    kill: bool


class CalNote(_Shape):
    """A date's own note: why it is there, and what to read on the day."""

    lead: str
    reads: list[str]


class SettingOption(_Shape):
    value: str
    label: str


class SettingRow(_Shape):
    """One line of backend/.env the SETTINGS window may change (backend/app_settings.py)."""

    name: str
    label: str
    hint: str
    kind: Literal["toggle", "choice", "number", "symbols", "date"]
    value: str
    default: str
    options: list[SettingOption]
    low: float
    high: float
    decimals: int
    unit: str
    head: str = Field(description="the heading it stands under; empty = none")
    locked: bool = Field(description="set in the machine's environment, which outranks the file")
    pending: bool = Field(description="saved, and read at the backend's next start")


class SettingKey(_Shape):
    """An API key: whether there is one, never what it is."""

    name: str
    label: str
    hint: str
    url: str
    is_set: bool
    locked: bool
    pending: bool


class SettingGroup(_Shape):
    id: str
    title: str
    settings: list[SettingRow]


class SettingsOut(_Shape):
    """GET and POST /api/settings."""

    groups: list[SettingGroup]
    keys: list[SettingKey]
    pending: int
    restart: Literal["reload", "launcher"] | None = Field(description="null = only its terminal can restart it")
    started_at: str


# ── /api/peers ──────────────────────────────────────────────────────────────


class PeerMeasure(_Shape):
    """What is compared (`peers.MEASURES`): the page writes labels, groups and directions from it."""

    key: str
    group: str
    label: str
    unit: Literal["times", "percent", "years", "money", "number"]
    better: Literal["high", "low"] | None = Field(description="which end is the good one; null = neither")
    says: str


class PeerCompany(_Shape):
    symbol: str
    name: str
    currency: str | None
    books: str | None = Field(description="currency of its statements: that of `revenue`")
    industry: str | None = Field(description="Yahoo's label")
    about: str | None = Field(description="how its own description begins; null = not read yet")
    alike: float | None = Field(description="0-100, how much its description shares with the company's; business scope only")
    shared: list[str] = Field(description="the words they share, the most telling first")
    ratings: list[float | None] = Field(description="in the order of `factors`, 0-100; empty for a company of no group")
    values: list[float | None] = Field(description="in the order of `measures`; null = none, or one without meaning")


class PeerGroup(_Shape):
    name: str
    by: Literal["SET", "Yahoo", "words"] = Field(description="whose classification; words = by what each company says it does")
    where: str
    floor: float | None = Field(description="the least market value of a company in it")
    as_of: str | None
    companies: int
    counted: int = Field(description="lines the source lists, before share classes are merged")
    stale: bool
    unread: int = Field(description="descriptions still to be read: the group can change until 0")
    resting: bool = Field(description="Yahoo refused more of them for now")


class PeerFactor(_Shape):
    """What is rated (`peers.FACTORS`), overall first."""

    key: str
    group: str | None = Field(description="the `group` of the measures it is made of; null = overall")
    label: str
    says: str


class PeerStanding(_Shape):
    key: str
    value: float | None
    n: int = Field(description="companies that have the figure")
    low: float | None = Field(description="a quarter of them are below this")
    middle: float | None
    high: float | None = Field(description="a quarter of them are above this")
    below: float | None = Field(description="percent of the other companies that are lower")
    place: int | None = Field(description="1 = the highest")


class PeerScopes(_Shape):
    business: str
    industry: str
    sector: str | None = Field(description="null when it holds the same companies")


class PeersOut(_Shape):
    """GET /api/peers/{symbol} — a company against those of its business, industry or sector."""

    symbol: str
    scope: Literal["business", "industry", "sector"]
    group: PeerGroup
    scopes: PeerScopes
    measures: list[PeerMeasure]
    factors: list[PeerFactor]
    ratings: list[float | None] = Field(description="0-100: its place in the group per factor; null = too few figures")
    standing: list[PeerStanding]
    nearest: list[str] = Field(description="the closest in market value; in the business scope the likest")
    companies: list[PeerCompany]
    read_at: str


class CompareOut(_Shape):
    """GET /api/peers?symbols= — named companies, any market."""

    measures: list[PeerMeasure]
    companies: list[PeerCompany]
    missing: list[str]
    read_at: str


# ── /api/company/eps ────────────────────────────────────────────────────────

class EpsQuarter(_Shape):
    start: str | None
    end: str | None = Field(description="null = reported, but no filing on record belongs to it")
    gaap: float | None = Field(description="diluted, as last filed")
    gaap_first: float | None = Field(description="as first filed: what was known on `filed`")
    filed: str | None
    worked: bool = Field(description="not filed as a quarter: the year less nine months, mostly within 3 cents, further off when the share count moved a lot")
    reported: str | None = Field(description="day of the report")
    street: float | None = Field(description="the figure estimates are measured against; what it is = `basis`")
    expected: float | None
    same: bool | None = Field(description="`street` is the GAAP figure; null = one of them is missing")
    year_gaap: float | None = Field(description="twelve months to this quarter: the sum of four quarters")
    year_street: float | None


class EpsYear(_Shape):
    start: str
    end: str
    filed: str
    gaap: float | None
    gaap_first: float | None
    street: float | None = Field(description="sum of its four quarters")


class EpsTwelveMonths(_Shape):
    value: float
    to: str = Field(description="GAAP: end of the last quarter in it; street: day of the last report in it")


class EpsSplit(_Shape):
    date: str
    ratio: float
    counted: bool = Field(description="false = a spin-off Yahoo lists as a split: the share count did not move")


class EpsSeriesOut(_Shape):
    """GET /api/company/eps/{symbol} — EPS by quarter, in today's shares, oldest first."""

    symbol: str
    basis: Literal["GAAP", "non-GAAP", "unknown"] = Field(description="what `street` is, read from the last 8 quarters")
    compared: int = Field(description="quarters of those that have both figures")
    agreed: int = Field(description="… in which they are the same")
    gaap: Literal["SEC", "none", "failed"] = Field(description="where GAAP comes from; none = no EPS on file at the SEC")
    note: str | None
    year_gaap: EpsTwelveMonths | None
    year_street: EpsTwelveMonths | None
    quarters: list[EpsQuarter]
    years: list[EpsYear]
    splits: list[EpsSplit]


SCHEMAS: list[type[BaseModel]] = [
    EpsSeriesOut,
    PeersOut, CompareOut,
    SettingsOut,
    EarningsBrief, CompanyGuided, CalMetric, CalNote,
    ProvidersOut, RsListOut, RsSymbolOut, RsStatusOut, RatesCurveOut,
    ResearchOut, WorldBreadthOut, GexPhaseOut, ChainOrigin, OptionTermsOut, SavedSessionsOut, FootprintOut, DarkFlowOut,
    HedgeTestOut, RiskLineOut, PortfolioSummaryOut, OpenPositionsOut, OpenPositionsLastOut,
    BrokerOpeningsOut, BrokerOpeningResult, ClosingHistoryOut, SubscriptionsOut, SubscriptionCostOut,
    LoansOut, LoanCostOut, LoanPaymentPreview, LoanWhatIfOut, ReserveOut, RotationOut, RotationThemesOut,
    DividendTotalsOut, CashAdjustmentOut, PremarketOut, ProxyLevelsOut, NavIndexOut, BookYearsOut,
    AppErrorsOut,
]
