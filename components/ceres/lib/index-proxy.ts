/**
 * Index / futures → a traded fund that tracks it (2026-12-08).
 *
 * Some screens need things an index or a future does not have: CHECK needs a
 * holding, a trend and an earnings calendar to measure; OPT needs an option
 * chain (Yahoo lists none for ^GSPC, ^IXIC, ^DJI or any future). For those, the
 * screen runs on the fund instead and says so (`^GSPC → SPY`).
 *
 * Twin of `INDEX_PROXY` in backend/config.py — tests/test_index_proxy.py holds
 * the two equal. Only a fund that moves WITH the index belongs here: no yield
 * (^TNX → TLT runs the other way), no VIX (VIX ETPs decay, they do not track it),
 * no USD/JPY-style pair (FXY rises when JPY=X falls).
 */

export const INDEX_PROXY: Readonly<Record<string, string>> = {
  // US indices
  "^GSPC": "SPY",
  "^SPX": "SPY",
  "^IXIC": "QQQ",
  "^NDX": "QQQ",
  "^DJI": "DIA",
  "^RUT": "IWM",
  "^XSP": "SPY",
  "^OEX": "OEF",
  "^NYA": "VTI",
  "^W5000": "VTI",
  "^SP400": "MDY",
  "^MID": "MDY",
  "^SP600": "IJR",
  "^DJT": "IYT",
  "^DJU": "IDU",
  "^SOX": "SOXX",
  "^BKX": "KBE",
  "^HGX": "ITB",
  "^XAU": "GDX",
  "^OSX": "OIH",
  "^NBI": "IBB",
  // S&P 500 sectors → the Select Sector SPDR
  "^SP500-45": "XLK",
  "^SP500-40": "XLF",
  "^SP500-35": "XLV",
  "^SP500-25": "XLY",
  "^SP500-30": "XLP",
  "^SP500-10": "XLE",
  "^SP500-20": "XLI",
  "^SP500-15": "XLB",
  "^SP500-55": "XLU",
  "^SP500-60": "XLRE",
  "^SP500-50": "XLC",
  // US index futures
  "ES=F": "SPY",
  "MES=F": "SPY",
  "NQ=F": "QQQ",
  "MNQ=F": "QQQ",
  "YM=F": "DIA",
  "MYM=F": "DIA",
  "RTY=F": "IWM",
  "M2K=F": "IWM",
  // Treasury futures (price, not yield — same direction as the fund)
  "ZT=F": "SHY",
  "ZF=F": "IEI",
  "ZN=F": "IEF",
  "ZB=F": "TLT",
  "UB=F": "TLT",
  // Commodity futures
  "GC=F": "GLD",
  "MGC=F": "GLD",
  "SI=F": "SLV",
  "PL=F": "PPLT",
  "PA=F": "PALL",
  "HG=F": "CPER",
  "CL=F": "USO",
  "MCL=F": "USO",
  "BZ=F": "BNO",
  "NG=F": "UNG",
  "RB=F": "UGA",
  "ZC=F": "CORN",
  "ZW=F": "WEAT",
  "ZS=F": "SOYB",
  // Dollar and currencies quoted as USD per unit (the fund rises with the pair).
  // USD/JPY, USD/CAD … are left out: their funds (FXY, FXC) move the other way.
  "DX-Y.NYB": "UUP",
  "DX=F": "UUP",
  "EURUSD=X": "FXE",
  "GBPUSD=X": "FXB",
  "AUDUSD=X": "FXA",
  "6E=F": "FXE",
  "6B=F": "FXB",
  "6A=F": "FXA",
  // Crypto → the spot ETF
  "BTC-USD": "IBIT",
  "BTC=F": "IBIT",
  "MBT=F": "IBIT",
  "ETH-USD": "ETHA",
  "ETH=F": "ETHA",
  // Other markets (the country fund listed in the US)
  "^STOXX": "VGK",
  "^N100": "VGK",
  "^AEX": "EWN",
  "^BFX": "EWK",
  "^ATX": "EWO",
  "OSEBX.OL": "ENOR",
  "^TWII": "EWT",
  "^STI": "EWS",
  "^JKSE": "EIDO",
  "^KLSE": "EWM",
  "^NSEI": "INDA",
  "^BSESN": "INDA",
  "^PSEI.PS": "EPHE",
  "^NZ50": "ENZL",
  "000001.SS": "ASHR",
  "^HSCE": "FXI",
  "^TA125.TA": "EIS",
  "^MERV": "ARGT",
  "^IPSA": "ECH",
  "^J203.JO": "EZA",
  "^GSPTSE": "EWC",
  "^MXX": "EWW",
  "^BVSP": "EWZ",
  "^STOXX50E": "FEZ",
  "^FTSE": "EWU",
  "^FCHI": "EWQ",
  "^GDAXI": "EWG",
  "^IBEX": "EWP",
  "FTSEMIB.MI": "EWI",
  "^OMX": "EWD",
  "^SSMI": "EWL",
  "^N225": "EWJ",
  "^HSI": "EWH",
  "000300.SS": "FXI",
  "^AXJO": "EWA",
  "^SET.BK": "THD",
  "^KS11": "EWY",
};

/** Indices Yahoo lists options for — OPT keeps their own chain. */
const OPTIONABLE_INDEX = new Set(["^SPX", "^NDX", "^RUT", "^VIX", "^XSP", "^OEX", "^DJX"]);

/** An index whose own option chain Yahoo lists (^SPX, ^VIX …). */
export function hasOwnIndexChain(symbol: string): boolean {
  return OPTIONABLE_INDEX.has(symbol.toUpperCase());
}

/** The fund that stands in for `symbol`, or null when it needs none / has none. */
export function proxyFor(symbol: string | null | undefined): string | null {
  if (!symbol) return null;
  return INDEX_PROXY[symbol.toUpperCase()] ?? null;
}

/** What OPT reads for `symbol`: its own chain when it has one, else the proxy's. */
export function optionsUnderlying(symbol: string): { symbol: string; proxyOf: string | null } {
  const s = symbol.toUpperCase();
  const p = OPTIONABLE_INDEX.has(s) ? null : proxyFor(s);
  return p ? { symbol: p, proxyOf: s } : { symbol: s, proxyOf: null };
}
