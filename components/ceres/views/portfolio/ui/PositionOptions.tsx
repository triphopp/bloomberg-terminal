"use client";

/**
 * Options on PORT → POSITIONS (2026-12-24). POSITIONS answers "what do I hold, and
 * how much does the whole book carry"; raw Greeks, entry detail and actions of a lot are
 * PORT → OPTIONS. One line of exposure is always shown; a lot whose stock is in the
 * same account sits under that stock (`PairedOptionRows`), the others at the top of
 * the same table (`AloneOptionRows`; ui/option-pairing.ts decides), so every figure
 * keeps the stocks' columns. Every total is the book
 * engine's (`book` of /open-positions): nothing is added up here but the lots' own
 * value and P&L.
 */

import { useSetAtom } from "jotai";
import { Clock } from "lucide-react";
import type { ReactNode } from "react";
import { currentViewAtom, optionsSymbolAtom } from "../../../atoms";
import { fmtX } from "../../../lib/option-leverage";
import { daysTo } from "../../../lib/options-term";
import { nyDate } from "../../../lib/us-trade-date";
import { fmt, fmtAmt, fmtPct, fmtPx, fmtQty } from "../helpers";
import type { BookTotals } from "../queries";
import { SESSION_CLASS, type SessionQuote, activeSession } from "../session-quote";
import type { OptionLot } from "../tabs/OptionsTab";
import { fmtWeight } from "../weights";
import { toneClass } from "./MobilePort";
import { type BadDay, badDayText } from "./lot-bad-day";
import { byCostDesc } from "./option-order";
import { heaviest } from "./option-pairing";

type Pct = (v: number | null | undefined) => number | null;

const signed = (v: number, sym = "") => `${v >= 0 ? "+" : "-"}${sym}${fmtAmt(Math.abs(v))}`;

const HINT = {
  spot: "Price of the underlying in the regular session; PRE / POST / OVN beside it while one runs. Delta Exp and the Greeks stay on the regular price. Mark is the option's own price, about 15 minutes late",
  days: "Calendar days to expiry, New York date",
  port: "Premium market value ÷ NAV (holdings + options + cash)",
  delta: "Delta notional ÷ NAV — the stock this lot stands for, signed",
  deltaExp:
    "Δ × qty × multiplier × spot, USD — the stock this lot moves like. As of the last refresh",
  noDelta: "No IV — delta undefined, exposure unknown",
  stale: "No quote — held at entry cost",
  unreal:
    "In the currency on screen (y switches). In baht it holds the dollar's move since the entry day too, so its % differs from the one in dollars",
  cvar: "This lot by itself, one day: the average loss of its worst 5% of days in the currency on screen (y switches), and in brackets the same loss ÷ NAV (the whole portfolio, not the lot's value). Hover a figure for its part of the book's CVaR95",
};

/** What stands behind a mark: no quote at all, or when its chain was read (this machine's clock). */
function markHint(l: OptionLot): string | undefined {
  if (l.mark_stale) return HINT.stale;
  if (!l.quote_as_of) return undefined;
  const at = new Date(l.quote_as_of).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `Option prices read at ${at}`;
}

/** "465.00 C 2027-01-15" + days left. The strike opens OPT on the underlying. */
function Contract({ lot, withSymbol }: { lot: OptionLot; withSymbol?: boolean }) {
  const setOptionsSymbol = useSetAtom(optionsSymbolAtom);
  const setCurrentView = useSetAtom(currentViewAtom);
  return (
    <span className="inline-flex items-baseline gap-1.5">
      <button
        type="button"
        className="font-bold text-bb-text hover:underline"
        title={`Open OPT on ${lot.underlying}`}
        onClick={(e) => {
          e.stopPropagation();
          setOptionsSymbol(lot.underlying.toUpperCase());
          setCurrentView("options");
        }}
      >
        {withSymbol && `${lot.underlying} `}
        {fmtPx(lot.strike)}
      </button>
      <span className={lot.option_type === "call" ? "text-bb-up-soft" : "text-bb-down-soft"}>
        {lot.option_type.toUpperCase()}
      </span>
      <span className="text-bb-text-sec">{lot.expiry}</span>
    </span>
  );
}

function DaysLeft({ lot }: { lot: OptionLot }) {
  if (lot.expired) return <span className="text-bb-down-soft">EXPIRED</span>;
  return <span title={HINT.days}>{daysTo(lot.expiry, nyDate())}D</span>;
}

function DeltaWeight({ lot, pct }: { lot: OptionLot; pct: Pct }) {
  const known = lot.delta_notional_base != null;
  return (
    <span
      className={known ? toneClass(lot.delta_notional_base) : "text-bb-text-sec"}
      title={known ? HINT.delta : HINT.noDelta}
    >
      {fmtWeight(pct(lot.delta_notional_base))}
    </span>
  );
}

/** A greek in dollars, as the book engine sent it; unknown is a dash, never 0. */
function GreekUsd({ value }: { value: number | null }) {
  if (value == null)
    return (
      <span className="text-bb-text-sec" title={HINT.noDelta}>
        —
      </span>
    );
  return <span className={toneClass(value)}>{signed(value, "$")}</span>;
}

/** The lot's own bad day (`lots` of the risk line), in the money of its row. */
function LotCvar95({
  lot,
  day,
  sym,
  show,
  value,
  named,
}: {
  lot: OptionLot;
  day?: BadDay;
  sym: string;
  /** Baht → the money of the row; null without a rate. */
  show: (thb: number) => number | null;
  /** What the lot is worth now, in the same money. */
  value: number;
  /** No heading above the figure: name what the % is of beside it. */
  named?: boolean;
}) {
  const own = day?.lots[lot.id];
  const loss = own?.cvar_thb == null ? null : show(own.cvar_thb);
  const title = badDayText(own, day, {
    bought: lot.quantity > 0,
    ofValue: loss != null && value > 0 ? loss / value : null,
  });
  if (loss == null || own?.cvar == null)
    return (
      <span className="text-bb-text-dim" title={title}>
        —
      </span>
    );
  return (
    <span className="text-bb-text" title={title}>
      {sym}
      {fmtAmt(loss)}
      <span className="ml-0.5 text-[8px]">
        ({fmtWeight(own.cvar * 100)}
        {named && " NAV"})
      </span>
    </span>
  );
}

/** The underlying's regular price, then the extended-hours one while a session runs. */
function Spot({ lot, quote }: { lot: OptionLot; quote?: SessionQuote }) {
  const sign = lot.currency === "USD" ? "$" : "";
  const ext = activeSession(quote);
  return (
    <span className="inline-flex items-baseline gap-1.5">
      {lot.spot == null ? (
        <span className="text-bb-text-dim">—</span>
      ) : (
        <span>
          {sign}
          {fmtPx(lot.spot)}
        </span>
      )}
      {ext && (
        <span className={toneClass(ext.change)}>
          <span className={`mr-1 text-[7px] font-bold ${SESSION_CLASS[ext.label]}`}>
            {ext.label}
          </span>
          {sign}
          {fmtPx(ext.price)}
          {ext.pct != null && <span className="ml-0.5 text-[8px]">({fmtPct(ext.pct)})</span>}
        </span>
      )}
    </span>
  );
}

function Figure({
  label,
  title,
  children,
}: { label: string; title?: string; children: ReactNode }) {
  return (
    <span className="font-normal text-bb-text-sec" title={title}>
      {label} <span className="text-bb-text">{children}</span>
    </span>
  );
}

/** The heading a lot's figure has, by the stock column it stands in. Position only:
 *  the option columns keep their own names and order, and end where the stocks' do. */
const ALONE_HEAD: Record<string, { label: string; title?: string }> = {
  SYMBOL: { label: "Contract" },
  ENTRY: { label: "Spot", title: HINT.spot },
  CURRENT: { label: "Qty" },
  VOL: { label: "Mark" },
  COST: { label: "Value" },
  "% PORT": { label: "% PORT", title: HINT.port },
  "DAY P&L": { label: "Unrealized", title: HINT.unreal },
  UNREAL: { label: "Delta Exp", title: HINT.deltaExp },
  "% RTN": { label: "Δ % NAV", title: HINT.delta },
  "S/L": { label: "CVaR95 1D (% NAV)", title: HINT.cvar },
};

/** The exposure line of the whole book. It opens and closes the lots with no stock
 *  beside them, which are rows of the positions table (`AloneOptionRows`). */
export function OptionsBlock({
  lots,
  hasRows,
  collapsed,
  onToggle,
  book,
  pct,
  onOpenOptions,
}: {
  /** Every open lot of the scope. */
  lots: OptionLot[];
  /** Some lots have no stock beside them: the line opens and closes their rows. */
  hasRows: boolean;
  collapsed: boolean;
  onToggle: () => void;
  book?: BookTotals;
  /** value (display currency) → % of NAV for the selected scope. */
  pct: Pct;
  /** Where the line leads when it has no rows to open: PORT → OPTIONS. */
  onOpenOptions?: () => void;
}) {
  if (lots.length === 0) return null;

  // USD, the contracts' own currency, as on PORT → OPTIONS.
  const value = lots.reduce((a, l) => a + (l.market_value_usd ?? 0), 0);
  const unreal = lots.reduce((a, l) => a + (l.unrealized_pnl_usd ?? 0), 0);
  const x = book?.leverage;
  const theta = book?.option_totals.theta_usd;
  const noGreeks = book?.option_totals.no_greeks ?? 0;
  const top = heaviest(book?.exposure);

  return (
    <div className="flex-shrink-0 border-b border-bb-border font-mono">
      <button
        aria-expanded={hasRows ? !collapsed : undefined}
        type="button"
        // Wraps by whole figures on a narrow screen (nowrap inside each one).
        className="flex w-full flex-wrap items-center gap-x-3 gap-y-0.5 whitespace-nowrap py-1 pl-[14px] pr-3 text-left text-[9px]"
        onClick={() => (hasRows ? onToggle() : onOpenOptions?.())}
      >
        <span className="font-bold text-bb-accent">
          <span className="inline-block w-3 text-[7px]">
            {hasRows ? (collapsed ? "▶" : "▼") : ""}
          </span>
          EXPOSURE ÷ NAV
        </span>
        <Figure label="STOCKS" title="Market value of the stocks ÷ NAV">
          {fmtX(x?.stocks)}
        </Figure>
        <Figure
          label="OPTIONS"
          title="Delta notional ÷ NAV — the stock these options stand for, in portfolios"
        >
          {fmtX(x?.options)}
        </Figure>
        <Figure
          label="TOTAL"
          title="Stocks and options together ÷ NAV. Netted inside each symbol first, so a put against its own stock lowers it. Above 1× the book moves harder than the money in it."
        >
          <span className="font-bold">{fmtX(x?.total)}</span>
        </Figure>
        {top && (
          <Figure
            label="HEAVIEST"
            title="The one symbol the book leans on most: its stock and its options netted, ÷ NAV"
          >
            {top.label.replace(" (options Δ)", "")}{" "}
            <span className="font-bold">{fmtWeight(pct(top.net))}</span>
          </Figure>
        )}
        {theta != null && (
          <span
            className="font-normal text-bb-text-sec"
            title="Θ × qty × 100 — dollars per calendar day. Negative while long options"
          >
            Θ/day <span className={toneClass(theta)}>{signed(theta, "$")}</span>
          </span>
        )}
        {noGreeks > 0 && (
          <span className="font-normal text-amber-500" title={HINT.noDelta}>
            {noGreeks} no-IV excluded
          </span>
        )}
        <span
          className="ml-auto flex items-center gap-x-3 font-normal text-bb-text-sec max-xl:gap-x-2"
          title="All open options: market value and unrealized P&L, USD. Option prices are about 15 minutes delayed."
        >
          <span className="flex gap-1">
            {lots.length} option{lots.length > 1 ? "s" : ""}
            <span className="text-bb-text">${fmtAmt(value)}</span>
            <span className={toneClass(unreal)}>{signed(unreal, "$")}</span>
          </span>
          {/* As wide as the CLOSED slot of the account lines, so the P&L ends
              where theirs does. */}
          <span className="flex min-w-[9ch] items-center gap-1">
            <Clock className="h-2.5 w-2.5" /> ~15m
          </span>
        </span>
      </button>
    </div>
  );
}

const LEFT_COLS = new Set(["SYMBOL", "SECTOR", "STRATEGY"]);

const CELL_PAD = "px-2 max-xl:px-1";
const FIRST_PAD = "pl-[27px] pr-2 max-xl:pr-1";

/** The lots with no stock beside them: rows of the positions table's <thead>, above
 *  the stocks' own headings. The contract runs over SYMBOL and SECTOR. Value,
 *  Unrealized and CVaR95 are in the display currency (`y`); Spot, Mark and Delta Exp stay in
 *  the contracts' own, USD. */
export function AloneOptionRows({
  lots,
  cols,
  sessions,
  pct,
  badDay,
  sym,
  thbToBase,
  onOpenOptions,
}: {
  lots: OptionLot[];
  /** The table's columns, in order (its action column comes after them). */
  cols: readonly string[];
  /** Extended-hours quotes of the underlyings, by ticker. */
  sessions?: Record<string, SessionQuote>;
  /** value (display currency) → % of NAV for the selected scope. */
  pct: Pct;
  badDay?: BadDay;
  /** Display currency sign. */
  sym: string;
  /** Baht → the display currency; null without a rate. */
  thbToBase: (thb: number) => number | null;
  /** A click on a row → PORT → OPTIONS. Absent = rows do nothing. */
  onOpenOptions?: () => void;
}) {
  const shown = cols.filter((c) => c !== "SECTOR");
  const nameSpan = 1 + cols.length - shown.length;
  return (
    <>
      <tr className="text-[9px] text-bb-text-sec">
        {shown.map((c) => (
          <th
            key={c}
            colSpan={c === "SYMBOL" ? nameSpan : undefined}
            title={ALONE_HEAD[c]?.title}
            className={`whitespace-nowrap py-0.5 font-bold ${c === "SYMBOL" ? `sticky left-0 z-[1] bg-black text-left ${FIRST_PAD}` : `text-right ${CELL_PAD}`}`}
          >
            {ALONE_HEAD[c]?.label}
          </th>
        ))}
        <th />
      </tr>
      {[...lots].sort(byCostDesc).map((l) => {
        const cells: Record<string, ReactNode> = {
          SYMBOL: (
            <span className="inline-flex items-baseline gap-1.5">
              <Contract lot={l} withSymbol />
              <DaysLeft lot={l} />
            </span>
          ),
          ENTRY: <Spot lot={l} quote={sessions?.[l.underlying.trim().toUpperCase()]} />,
          CURRENT: fmtQty(l.quantity),
          VOL: (
            <span className={l.mark_stale ? "text-amber-500" : undefined} title={markHint(l)}>
              {l.currency === "USD" ? "$" : ""}
              {fmtPx(l.mark)}
            </span>
          ),
          COST: `${sym}${fmtAmt(l.market_value_base)}`,
          "% PORT": fmtWeight(pct(l.market_value_base)),
          "DAY P&L": (
            <span className={toneClass(l.unrealized_pnl_base)}>
              {signed(l.unrealized_pnl_base, sym)}
              {l.unrealized_pct_base != null && (
                <span className="ml-0.5 text-[8px]">
                  ({l.unrealized_pct_base >= 0 ? "+" : ""}
                  {fmt(l.unrealized_pct_base)}%)
                </span>
              )}
            </span>
          ),
          UNREAL: <GreekUsd value={l.delta_exp_usd} />,
          "% RTN": <DeltaWeight lot={l} pct={pct} />,
          "S/L": (
            <LotCvar95
              lot={l}
              day={badDay}
              sym={sym}
              show={thbToBase}
              value={l.market_value_base}
            />
          ),
        };
        return (
          <tr
            key={l.id}
            className={`group border-b border-bb-border text-[9px] text-bb-text${onOpenOptions ? " cursor-pointer hover:bg-bb-hover" : ""}`}
            title={onOpenOptions ? "Open the option lots" : undefined}
            onClick={onOpenOptions}
            onKeyDown={(e) => {
              if (e.key === "Enter" && e.target === e.currentTarget) onOpenOptions?.();
            }}
          >
            {shown.map((c) => (
              <td
                key={c}
                colSpan={c === "SYMBOL" ? nameSpan : undefined}
                className={`whitespace-nowrap py-1 ${c === "SYMBOL" ? `sticky left-0 z-[1] bg-black text-left ${FIRST_PAD}${onOpenOptions ? " group-hover:bg-bb-hover" : ""}` : `text-right ${CELL_PAD}`}`}
              >
                {cells[c]}
              </td>
            ))}
            <td />
          </tr>
        );
      })}
    </>
  );
}

/** The option lots of one stock, in the columns of the positions table, and the
 *  line that nets the two. Figures are in the table's display currency. */
export function PairedOptionRows({
  lots,
  cols,
  sym,
  toBase,
  pct,
  exposure,
  badDay,
  thbToBase,
  onOpenOptions,
}: {
  lots: OptionLot[];
  /** The table's columns, in order (its action column comes after them). */
  cols: readonly string[];
  /** Display currency sign. */
  sym: string;
  /** A price in the contract's currency → the display currency. */
  toBase: (v: number, ccy: string) => number;
  pct: Pct;
  /** The engine's entry for this symbol, over every account in view. */
  exposure?: BookTotals["exposure"][number];
  badDay?: BadDay;
  /** Baht → the display currency; null without a rate. */
  thbToBase: (thb: number) => number | null;
  onOpenOptions?: () => void;
}) {
  return (
    <>
      {[...lots].sort(byCostDesc).map((l) => {
        const cells: Record<string, ReactNode> = {
          SYMBOL: (
            <span className="inline-flex items-baseline gap-1.5">
              <span className="text-bb-text-dim">└</span>
              <Contract lot={l} />
              <DaysLeft lot={l} />
            </span>
          ),
          SECTOR: (
            <span className="text-bb-text-sec">
              Δ <DeltaWeight lot={l} pct={pct} /> NAV
            </span>
          ),
          ENTRY: `${sym}${fmtPx(toBase(l.entry_price, l.currency))}`,
          CURRENT: (
            <span className={l.mark_stale ? "text-amber-500" : undefined} title={markHint(l)}>
              {sym}
              {fmtPx(toBase(l.mark, l.currency))}
            </span>
          ),
          VOL: fmtQty(l.quantity),
          COST: `${sym}${fmtAmt(l.cost_basis_base)}`,
          "% PORT": <span title={HINT.port}>{fmtWeight(pct(l.market_value_base))}</span>,
          UNREAL: (
            <span className={`font-bold ${toneClass(l.unrealized_pnl_base)}`}>
              {signed(l.unrealized_pnl_base, sym)}
            </span>
          ),
          "% RTN": l.unrealized_pct_base != null && (
            <span className={`font-bold ${toneClass(l.unrealized_pct_base)}`}>
              {fmtPct(l.unrealized_pct_base)}
            </span>
          ),
          "S/L": (
            <span>
              CVaR95{" "}
              <LotCvar95
                lot={l}
                day={badDay}
                sym={sym}
                show={thbToBase}
                value={l.market_value_base}
                named
              />
            </span>
          ),
        };
        return (
          <tr
            key={l.id}
            className={`border-b border-bb-border bg-bb-surface text-bb-text-sec${onOpenOptions ? " cursor-pointer hover:bg-bb-hover" : ""}`}
            title="An option on this stock. In the account's UNREAL above; its MV and COST are the stocks alone."
            onClick={onOpenOptions}
            onKeyDown={(e) => {
              if (e.key === "Enter" && e.target === e.currentTarget) onOpenOptions?.();
            }}
          >
            {cols.map((c) => (
              <td
                key={c}
                className={`whitespace-nowrap py-0.5 pr-2 max-xl:pr-1 ${c === "SYMBOL" ? "sticky left-0 z-[1] bg-bb-surface pl-[27px]" : "pl-2 max-xl:pl-1"} ${LEFT_COLS.has(c) ? "text-left" : "text-right"}`}
              >
                {cells[c] || <span className="text-bb-text-dim">—</span>}
              </td>
            ))}
            <td />
          </tr>
        );
      })}
      {exposure && (
        <tr className="border-b border-bb-border bg-bb-surface">
          <td colSpan={cols.length + 1} className="whitespace-nowrap py-0.5 pl-[27px] pr-2">
            <span
              className="text-bb-text-sec"
              title="Stock and option delta netted ÷ NAV, over every account in view"
            >
              = NET <b className="text-bb-text">{fmtWeight(pct(exposure.net))}</b> NAV · stock{" "}
              {fmtWeight(pct(exposure.stock))} · options Δ {fmtWeight(pct(exposure.options))}
            </span>
          </td>
        </tr>
      )}
    </>
  );
}
