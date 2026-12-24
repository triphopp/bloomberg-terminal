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

from typing import Literal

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
    id: str = Field(description="bofa · pulse · jpm · gs")
    label: str
    note: str
    error: str | None
    pulled: str | None
    items: list[ResearchHeadline]


class ResearchOut(_Shape):
    """GET /api/news/research — two Fed surveys with numbers, four sources as headlines."""

    spf: SpfPart
    sme: SmePart
    news: list[ResearchNews]
    pending: list[str] = Field(description="sources being read now — ask again shortly")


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
    quoteSidedShare: float | None = Field(description="share of volume the quote decided (Webull side / NBBO)")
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
    source: str = Field(description="sip (every print, Alpaca) | webull (the recorder)")
    daysStored: int = Field(description="days the recorder kept (GEX readings)")
    daysUsed: int
    groups: HedgeGroups
    difference: HedgeDifference | None
    enough: bool
    minDays: int
    days: list[HedgeDay]
    model: str
    reading: str
    asOf: str
    sipPending: int | None = Field(description="SIP sessions still to pull for the recorded days; null for webull")
    sipProgress: list[OrderflowProgress]
    sipErrors: list[OrderflowDayError]


SCHEMAS: list[type[BaseModel]] = [
    ProvidersOut, RsListOut, RsSymbolOut, RsStatusOut, RatesCurveOut,
    ResearchOut, GexPhaseOut, ChainOrigin, SavedSessionsOut, FootprintOut, DarkFlowOut,
    HedgeTestOut,
]
