// Pure part of the PAYOFF CALCULATOR: its input state, and how an open
// option position becomes one leg of it. No React — tested by node --test.

export interface LegInput {
  id: string;
  side: "BUY" | "SELL";
  option_type: "call" | "put";
  strike: string;
  expiry: string;
  premium: string;
  contracts: string;
  multiplier: string;
}

export interface CalcState {
  underlying: string;
  spot: string;
  legs: LegInput[];
}

export const newLeg = (from?: LegInput): LegInput => ({
  id: `l${Date.now()}${Math.random().toString(36).slice(2, 6)}`,
  side: "BUY",
  option_type: from?.option_type ?? "call",
  strike: "",
  expiry: from?.expiry ?? "",
  premium: "",
  contracts: from?.contracts ?? "1",
  multiplier: from?.multiplier ?? "100",
});

/** One leg handed in from outside — an open position clicked in the table
 *  below. Numbers are passed unrounded; the inputs show them as they are. */
export interface PayoffCalcFill {
  underlying: string;
  side: "BUY" | "SELL";
  option_type: "call" | "put";
  strike: number;
  expiry: string;
  premium: number;
  contracts: number;
  multiplier: number;
}

/** Pure: the calculator state a fill describes. Spot is left empty so the
 *  chart uses the latest price. */
export function calcStateFromFill(f: PayoffCalcFill): CalcState {
  return {
    underlying: f.underlying.trim().toUpperCase(),
    spot: "",
    legs: [
      {
        ...newLeg(),
        side: f.side,
        option_type: f.option_type,
        strike: String(f.strike),
        expiry: f.expiry.slice(0, 10),
        premium: String(f.premium),
        contracts: String(f.contracts),
        multiplier: String(f.multiplier > 0 ? f.multiplier : 100),
      },
    ],
  };
}

/** The fields of an open lot (`OptionLot`) a fill needs. */
export interface LotLike {
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  expiry: string;
  quantity: number;
  entry_price: number;
  multiplier: number;
}

/** An open lot as a calculator leg: long qty = BUY, short = SELL, premium =
 *  the entry price, contracts = |qty|. */
export function fillFromLot(lot: LotLike): PayoffCalcFill {
  return {
    underlying: lot.underlying,
    side: lot.quantity < 0 ? "SELL" : "BUY",
    option_type: lot.option_type,
    strike: lot.strike,
    expiry: lot.expiry,
    premium: lot.entry_price,
    contracts: Math.abs(lot.quantity),
    multiplier: lot.multiplier,
  };
}
