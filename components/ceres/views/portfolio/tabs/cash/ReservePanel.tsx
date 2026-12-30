"use client";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { useEffect, useRef, useState } from "react";
import { cashRequestAtom } from "../../../../atoms";
import { errorText } from "../../../../lib/api";
import { dayText } from "../../cash-days";
import { sendWrite } from "../../cash-write";
import type { Colors } from "../../helpers";
import { portfolioQueries } from "../../queries";
import { type Reserve, enoughFor, shareName } from "../../reserve-view";
import { Card } from "../../ui/Section";
import { StableSlot } from "../../ui/StableSlot";
import { Day } from "./Day";
import { Jar } from "./Jar";
import { MOVE, MoveForm, type MoveKind, RESERVE_API } from "./ReserveForms";
import { Choice, Figure, Heading, money } from "./form";

const HORIZON_KEY = "bloomberg_reserve_horizon";
type Horizon = "12" | "all";
const CELL = "whitespace-nowrap py-1.5 pl-3 text-right font-mono";

function Figures({ r }: { r: Reserve }) {
  const w = r.working;
  return (
    <div className="grid min-w-0 flex-1 grid-cols-2 gap-x-8 gap-y-4">
      <Figure
        label="In the reserve"
        value={money(r.set_aside)}
        bad={r.free < 0}
        sub={
          r.free < 0
            ? `${money(r.in_cash)} of it should be there in cash, ${money(r.cash)} is`
            : enoughFor(r)
        }
      />
      <Figure
        label="Needed"
        value={money(r.needed)}
        sub={
          r.needed > 0
            ? "the most the payments run ahead of your dividends"
            : w
              ? "your dividends cover every payment, even at their least"
              : "no payment to cover"
        }
      />
      <Figure
        label="Still short"
        value={money(r.missing)}
        sub={r.missing > 0 ? "needed, less what is in it" : "nothing"}
      />
      <Figure
        label="Put in each month"
        value={money(r.save)}
        sub={r.save > 0 ? "and no payment is missed, the first one now" : "nothing more for now"}
      />
    </div>
  );
}

/** The monthly amount as one sum, so that it can be checked by hand. */
function Working({ r }: { r: Reserve }) {
  const w = r.working;
  if (!w || w.save <= 0) return null;
  const loans = w.loans.map((l) => {
    const name = r.loans.find((x) => x.id === l.id)?.name ?? l.id;
    return `${name} ${l.each == null ? `${l.payments} payments` : `${l.payments} × ${money(l.each)}`}`;
  });
  return (
    <p className="text-[11px] text-bb-text-sec">
      {money(w.save)} a month = ({money(w.due)} to pay by <Day value={w.date} />
      {w.income > 0 && ` − ${money(w.income)} of dividends`}
      {w.set_aside > 0 && ` − ${money(w.set_aside)} in the reserve`})
      {w.month > 1 && ` ÷ ${w.month} months`} · {loans.join(" · ")}
    </p>
  );
}

/** What is not in the figures: said, never silent. */
function Notes({ r }: { r: Reserve }) {
  const named = (state: Reserve["loans"][number]["state"]) =>
    r.loans
      .filter((l) => l.state === state)
      .map((l) => l.name)
      .join(", ");
  const tickers = (list: readonly string[]) => list.map(shareName).join(", ");
  const kept = r.holdings.filter((h) => h.amount > 0).map((h) => h.symbol);
  const planned = named("planned");
  const open = named("no_plan");
  const warn = [
    open &&
      `${open}: no agreed payments, so nothing is counted for it. Keep what you mean to pay on it on top.`,
    r.unread.length > 0 && `The dividends of ${tickers(r.unread)} could not be read: not counted.`,
  ].filter(Boolean);
  const quiet = [
    ...r.holdings
      .filter((h) => h.less > 0)
      .map(
        (h) =>
          `${shareName(h.symbol)} is worth ${money(h.less)} less than what was put in as it: that part is counted as cash.`
      ),
    kept.length > 0 &&
      `The dividends of the ${tickers(kept)} in the reserve are not counted: it is there to be sold for a payment.`,
    planned && `${planned} is only planned: not counted until it is borrowed.`,
    r.reading.length > 0 &&
      `Still reading the dividends of ${tickers(r.reading)}: the figures will change.`,
    r.young.length > 0 && `${tickers(r.young)}: under a year of dividends on record, not counted.`,
    r.income_since &&
      r.working &&
      `Dividends are counted at the least they have been since ${dayText(r.income_since)}. They can fall lower.`,
  ].filter(Boolean);
  return (
    <div className="text-[11px]">
      {warn.map((line) => (
        <p key={String(line)} className="text-bb-warn">
          {line}
        </p>
      ))}
      {quiet.length > 0 && <p className="text-bb-text-sec">{quiet.join(" ")}</p>}
    </div>
  );
}

function Moves({ r, onUndo }: { r: Reserve; onUndo: (id: string) => void }) {
  if (!r.moves.length) return null;
  return (
    <details className="text-[11px] text-bb-text-sec">
      <summary className="cursor-pointer">
        What went in and out · {r.moves.length} entr{r.moves.length === 1 ? "y" : "ies"}
      </summary>
      <div className="mt-1 overflow-x-auto">
        <table className="w-full min-w-[520px] text-[11px] text-bb-text">
          <tbody>
            {[...r.moves].reverse().map((m) => (
              <tr key={m.id} className="border-t border-bb-border">
                <td className="py-1.5 pr-3">
                  <Day value={m.date} />
                </td>
                <td className={`py-1.5 pr-3 ${m.reversed ? "text-bb-text-sec line-through" : ""}`}>
                  {MOVE[m.kind]}
                </td>
                <td className="py-1.5 pr-3">
                  {m.kind === "USED" ? "" : m.held_in ? shareName(m.held_in) : "Cash"}
                </td>
                <td className="py-1.5 pr-3 text-bb-text-sec">{m.note}</td>
                <td className={CELL}>{money(m.kind === "SET_ASIDE" ? m.amount : -m.amount)}</td>
                <td className={CELL}>
                  {m.balance == null ? "Undone" : `then ${money(m.balance)}`}
                </td>
                <td className="py-1.5 pl-3 text-right text-bb-text-sec">
                  {!m.reversed &&
                    (m.kind === "USED" ? (
                      "Undone in Loans"
                    ) : (
                      <button type="button" onClick={() => onUndo(m.id)}>
                        Undo
                      </button>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** The jar the instalments above are paid from. It says what is covered and what is short,
 *  never whether to borrow. A label only: cash and NAV do not move. */
export function ReservePanel({ colors }: { colors: Colors }) {
  const qc = useQueryClient();
  const [horizon, setHorizon] = useState<Horizon>(() => {
    if (typeof window === "undefined") return "12";
    try {
      return localStorage.getItem(HORIZON_KEY) === "all" ? "all" : "12";
    } catch {
      return "12";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(HORIZON_KEY, horizon);
    } catch {
      /* the choice lasts until the page is closed */
    }
  }, [horizon]);
  const months = horizon === "12" ? 12 : null;
  const q = useQuery({ ...portfolioQueries.reserve(months), placeholderData: keepPreviousData });
  const r = q.data;
  // Loans offers what is in the jar for the next payment.
  const reread = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ["portfolio", "reserve"] }),
      qc.invalidateQueries({ queryKey: portfolioQueries.loans().queryKey }),
    ]);
  // A RESERVE alert leads here.
  const [request, setRequest] = useAtom(cashRequestAtom);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!request || request.loanId || q.isPending) return;
    setRequest(null);
    box.current?.scrollIntoView({ block: "start" });
  }, [request, setRequest, q.isPending]);
  const [form, setForm] = useState<{ n: number; kind: MoveKind } | null>(null);
  const [error, setError] = useState<string | null>(null);
  // What the form open now would make of it.
  const [trial, setTrial] = useState<Reserve | null>(null);
  const open = (kind: MoveKind) => setForm((cur) => ({ n: (cur?.n ?? 0) + 1, kind }));
  const undo = async (id: string) => {
    setError(null);
    const done = await sendWrite(`${RESERVE_API}/moves/${id}/reverse`, "POST");
    if (done.status !== "done") setError(done.message);
    await reread();
  };

  const owing = !!r?.loans.some((l) => l.state !== "planned");
  return (
    <div ref={box}>
      <Card
        title=""
        tabs={
          <Heading sub="A jar for the instalments: put part of a profit in, pay from it. NAV and cash do not change">
            Reserve
          </Heading>
        }
        colors={colors}
        right={
          r && (
            <div className="flex flex-wrap items-center gap-x-7 gap-y-1">
              {owing && (
                <Choice
                  options={[
                    ["Next 12 months", "12"],
                    ["Until the loans are paid", "all"],
                  ]}
                  value={horizon}
                  onChange={setHorizon}
                />
              )}
              <div className="flex flex-wrap gap-x-4">
                <button
                  type="button"
                  className="text-[11px] font-bold text-bb-accent"
                  onClick={() => open("SET_ASIDE")}
                >
                  Put in
                </button>
                {r.set_aside > 0 && (
                  <button
                    type="button"
                    className="text-[11px] text-bb-text-sec"
                    onClick={() => open("RELEASED")}
                  >
                    Take out
                  </button>
                )}
              </div>
            </div>
          )
        }
      >
        <StableSlot id="cash-reserve" ready={!q.isPending}>
          {!r && (
            <p className="pt-2 text-[11px] text-bb-text-sec" role={q.error ? "alert" : undefined}>
              {q.error ? errorText(q.error) : "Reading…"}
            </p>
          )}
          {r && (
            <div className="flex flex-col gap-3 pt-3">
              {error && (
                <p role="alert" className="text-[11px] text-bb-down-soft">
                  {error}
                </p>
              )}
              {form && (
                <MoveForm
                  key={form.n}
                  kind={form.kind}
                  now={r}
                  months={months}
                  onTry={setTrial}
                  onWritten={() => void reread()}
                  onClose={() => setForm(null)}
                />
              )}
              {(owing || r.set_aside > 0 || trial) && (
                <div className="flex flex-wrap items-center gap-x-12 gap-y-4">
                  <Jar r={trial ?? r} trial={!!trial} />
                  {owing && <Figures r={r} />}
                </div>
              )}
              {owing ? (
                <>
                  {r.runs_out && (
                    <p className="text-[11px] text-bb-warn">
                      With nothing more put in, the payment of <Day value={r.runs_out} /> could not
                      be made in full from the reserve and the dividends.
                    </p>
                  )}
                  <Working r={r} />
                </>
              ) : (
                <p className="text-[11px] text-bb-text-sec">
                  Nothing is borrowed, so nothing has to be in it.
                  {r.set_aside > 0 && ` ${money(r.set_aside)} is.`}
                </p>
              )}
              <Notes r={r} />
              <Moves r={r} onUndo={(id) => void undo(id)} />
            </div>
          )}
        </StableSlot>
      </Card>
    </div>
  );
}
