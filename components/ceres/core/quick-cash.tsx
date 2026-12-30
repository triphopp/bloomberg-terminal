"use client";

/**
 * QuickCash — recording money that moved, or a trade, over any view.
 *
 * Open:  M · the ⇄ icon in the header · a line in the search box
 *        ("แลก 2000 usd save 67800", "ฝาก 50000 finansia") · Shift+M = on Trade.
 * Money: one form for every kind: from where, to where, how much, which day. The
 * kind of entry follows from the two places (lib/quick-cash.ts).
 * Trade: PORT → RECORD's own form (`ImportTab`), never a second way to book one.
 */

import { installLedgerCorrectionRetry } from "@/lib/ledger-correction";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAtom, useAtomValue, useSetAtom } from "jotai";
import { X } from "lucide-react";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import { isDarkModeAtom } from "../atoms";
import { cashWrittenAtom, quickCashAtom } from "../atoms/quick-cash";
import { errorText } from "../lib/api";
import {
  type Draft,
  type Place,
  type Write,
  blankDraft,
  doubtsOf,
  impliedRate,
  moveKind,
  pickPlace,
  placesOf,
  problemOf,
  readLine,
  slipDraft,
  twoAmounts,
  typeAmount,
  undoOf,
  writeOf,
  yesterdayOf,
} from "../lib/quick-cash";
import { ceresColors } from "../lib/theme-config";
import { localDay } from "../lib/trade-day";
import { dayText } from "../views/portfolio/cash-days";
import { newRequestId, sendWrite } from "../views/portfolio/cash-write";
import { portfolioQueries } from "../views/portfolio/queries";
import { money } from "../views/portfolio/tabs/cash/form";
import type { Summary } from "../views/portfolio/types";
import { NumInput } from "../views/portfolio/ui/NumInput";
import type { TransferHint } from "../views/portfolio/ui/SlipReader";
import { useInvalidateLedger, useLedgerAccounts } from "../views/portfolio/ui/ledger-client";

const TradeForm = dynamic(
  () => import("../views/portfolio/tabs/ImportTab").then((m) => m.ImportTab),
  { ssr: false, loading: () => <div className="px-4 py-6 text-sm text-bb-text-sec">Loading…</div> }
);

function usePlaces() {
  const accounts = useLedgerAccounts();
  const summary = useQuery(portfolioQueries.summary("THB")).data as Summary | undefined;
  const places = useMemo(
    () => (accounts.data ? placesOf(accounts.data.accounts, summary) : null),
    [accounts.data, summary]
  );
  return { places, error: accounts.error, rate: summary?.thb_per_usd };
}

/** "Dime! USD $2,000.00 → Dime! Save ฿67,800.00 · 24 Dec 2026"; "?" = not said. */
function sentence(d: Draft, places: readonly Place[]): string {
  const side = (id: string, amount: string) => {
    const p = places.find((x) => x.id === id);
    if (!p) return "?";
    return Number(amount) > 0 ? `${p.label} ${money(Number(amount), p.currency)}` : p.label;
  };
  const to = twoAmounts(d, places) || !d.from ? d.in : "";
  return `${side(d.from, d.out)} → ${side(d.to, to)} · ${d.date ? dayText(d.date) : "?"}`;
}

/** The row under the search box: how the typed line was read. Enter opens the form. */
export function QuickCashRow({ text, onOpen }: { text: string; onOpen: () => void }) {
  const { places, error } = usePlaces();
  return (
    <>
      <button
        type="button"
        onClick={onOpen}
        className="flex w-full flex-wrap items-baseline gap-x-4 gap-y-1 px-4 py-3 text-left"
      >
        <span className="text-sm font-bold text-bb-accent">Record money</span>
        <span className="text-sm text-bb-text">
          {places
            ? sentence(readLine(text, places, localDay()), places)
            : error
              ? errorText(error)
              : "…"}
        </span>
      </button>
      <div className="px-4 pb-3 text-xs text-bb-text-sec">
        Enter opens the form filled in. Nothing is saved yet.
        <br />
        แลก 2000 usd save 67800 · ฝาก 50000 finansia · ถอน 20000 dime เมื่อวาน
      </div>
    </>
  );
}

export function QuickCash() {
  const [open, setOpen] = useAtom(quickCashAtom);
  if (!open) return null;
  const tab = open.tab ?? "money";
  return (
    <Panel key={`${tab} ${open.text}`} text={open.text} start={tab} onClose={() => setOpen(null)} />
  );
}

type Tab = "money" | "trade";
const TABS: [Tab, string][] = [
  ["money", "Money"],
  ["trade", "Trade"],
];

function Panel({ text, start, onClose }: { text: string; start: Tab; onClose: () => void }) {
  const colors = useAtomValue(isDarkModeAtom) ? ceresColors.dark : ceresColors.light;
  const [tab, setTab] = useState<Tab>(start);
  // Once opened the trade form stays mounted, so a look at Money does not empty it.
  const [traded, setTraded] = useState(start === "trade");
  const [slip, setSlip] = useState<{ hint: TransferHint; n: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const close = () => !busy && onClose();
  const closeRef = useRef(close);
  closeRef.current = close;

  // A write into a period agreed with the broker asks for a reason, as in PORT.
  useEffect(() => installLedgerCorrectionRetry(), []);
  useEffect(() => {
    if (start === "trade") panel.current?.focus();
  }, [start]);
  // Focus falls back to the page when a pressed button goes away (SAVE clears the
  // form): keys must still not reach the view under the panel.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target !== document.body) return;
      e.stopPropagation();
      if (e.key === "Escape") closeRef.current();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const show = (t: Tab) => {
    setTab(t);
    if (t === "trade") setTraded(true);
  };

  return (
    <div
      className="fixed inset-0 z-[100] flex items-start justify-center overflow-y-auto bg-black/65 px-4 pb-4 pt-4 font-mono max-md:overflow-hidden max-md:p-0 sm:pt-16"
      role="presentation"
      // A trade is many fields and a slip: a click beside it must not throw them away.
      onClick={() => tab === "money" && !traded && close()}
      // The view under it must not take these keys (number keys switch views).
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key !== "Escape") return;
        const field = e.target as HTMLElement;
        // Same reason: in a trade field the first Esc only leaves the field.
        if (tab === "trade" && /^(INPUT|SELECT|TEXTAREA)$/.test(field.tagName))
          panel.current?.focus();
        else close();
      }}
    >
      <div
        ref={panel}
        data-record-panel=""
        // biome-ignore lint/a11y/useSemanticElements: <dialog> brings its own backdrop and focus rules (system-status.tsx)
        role="dialog"
        aria-modal="true"
        aria-label={tab === "money" ? "Record money" : "Record a trade"}
        tabIndex={-1}
        // A phone gives the panel the whole screen, and `touch-form` finger sizes (globals.css).
        className={`touch-form flex w-full flex-col border border-bb-border bg-bb-bg outline-none max-md:h-[100dvh] max-md:max-w-none max-md:border-0 max-md:pb-[env(safe-area-inset-bottom)] max-md:pt-[env(safe-area-inset-top)] ${
          tab === "money" ? "max-w-xl" : "max-w-5xl md:h-[calc(100dvh-6rem)]"
        }`}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={() => {}}
      >
        <div className="flex shrink-0 items-center gap-x-5 border-b border-bb-border px-4 py-3 text-sm max-md:py-1 max-md:pr-1 max-md:text-base">
          <span className="text-bb-text-sec">Record</span>
          {TABS.map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-pressed={tab === id}
              onClick={() => show(id)}
              className={tab === id ? "font-bold text-bb-accent" : "text-bb-text"}
            >
              {label}
            </button>
          ))}
          <button type="button" onClick={close} aria-label="Close" className="ml-auto">
            <X className="h-4 w-4 text-bb-text-sec max-md:h-5 max-md:w-5" />
          </button>
        </div>

        <div
          className={
            tab === "money"
              ? "max-md:flex max-md:min-h-0 max-md:flex-1 max-md:flex-col max-md:overflow-y-auto max-md:overscroll-contain"
              : "hidden"
          }
        >
          <MoneyForm
            key={slip?.n ?? 0}
            text={text}
            slip={slip?.hint}
            autoFocus={tab === "money"}
            busy={busy}
            setBusy={setBusy}
            onClose={onClose}
          />
        </div>
        {traded && (
          <div className={tab === "trade" ? "min-h-0 flex-1" : "hidden"}>
            <TradeForm
              colors={colors}
              variant="manual"
              onTransferSlip={(hint) => {
                setSlip((s) => ({ hint, n: (s?.n ?? 0) + 1 }));
                setTab("money");
              }}
            />
          </div>
        )}
      </div>
    </div>
  );
}

function MoneyForm({
  text,
  slip,
  autoFocus,
  busy,
  setBusy,
  onClose,
}: {
  text: string;
  /** A bank transfer slip read on the Trade tab: filled in, never saved by itself. */
  slip?: TransferHint;
  /** Shown when it mounts; behind the Trade tab it must not take the focus. */
  autoFocus: boolean;
  busy: boolean;
  setBusy: (on: boolean) => void;
  onClose: () => void;
}) {
  const { places, error: loadError, rate: marketRate } = usePlaces();
  const qc = useQueryClient();
  const invalidateLedger = useInvalidateLedger();
  const setWritten = useSetAtom(cashWrittenAtom);
  const today = localDay();
  const [edited, setEdited] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ line: string; undo: Write | null; undone: boolean } | null>(
    null
  );
  // One id per entry, the same for every press of Save: a press after "no
  // answer" cannot book it twice.
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const body = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  const amount = useRef<HTMLDivElement>(null);
  const save = useRef<HTMLButtonElement>(null);
  const done = useRef<HTMLButtonElement>(null);

  const ready = !!places;
  const d =
    edited ??
    (!places ? blankDraft(today) : slip ? slipDraft(slip, places) : readLine(text, places, today));
  const problem = places ? problemOf(d, places, today) : null;

  // Start where the first thing is missing: a complete line needs one Enter.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, when the places are known
  useEffect(() => {
    if (!autoFocus) return;
    if (!ready) return body.current?.focus();
    if (!problem) save.current?.focus();
    else if (d.from && d.to) amount.current?.querySelector("input")?.focus();
    else first.current?.focus();
  }, [ready]);
  useEffect(() => {
    if (saved) done.current?.focus();
  }, [saved]);

  const reread = () => {
    void qc.invalidateQueries({ queryKey: ["portfolio"] });
    invalidateLedger();
    setWritten((n) => n + 1);
  };
  const send = async (write: Write) => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(write.url, write.method, write.body);
    setBusy(false);
    reread();
    if (r.status === "done") return r.body;
    setError(r.message);
    return null;
  };
  const submit = async () => {
    const write = places && !problem ? writeOf(d, places, requestId.current) : null;
    if (!write || !places || busy) return;
    const answer = await send(write);
    if (answer) setSaved({ line: sentence(d, places), undo: undoOf(answer), undone: false });
  };
  const undo = async () => {
    if (!saved?.undo || busy) return;
    if (await send(saved.undo)) setSaved({ ...saved, undone: true });
  };
  const pick = (slot: "from" | "to", id: string) => {
    if (!places) return;
    const next = pickPlace(d, slot, id, places);
    setEdited(next);
    // Both sides known: the figure is all that is left to type.
    if (next.from && next.to && !next.out && !next.in)
      setTimeout(() => amount.current?.querySelector("input")?.focus(), 0);
  };
  const again = () => {
    requestId.current = newRequestId();
    setSaved(null);
    setEdited(blankDraft(today));
    setTimeout(() => first.current?.focus(), 0);
  };

  return (
    <div
      ref={body}
      tabIndex={-1}
      className="outline-none max-md:flex max-md:flex-1 max-md:flex-col"
    >
      {saved ? (
        <div className="px-4 py-5 text-sm">
          <output className="block">
            <span className={saved.undone ? "text-bb-text-sec" : "font-bold text-bb-up-soft"}>
              {saved.undone ? "Taken back" : "Saved"}
            </span>
            <span className={`ml-3 ${saved.undone ? "text-bb-text-sec line-through" : ""}`}>
              {saved.line}
            </span>
          </output>
          <div className="mt-4 flex flex-wrap gap-x-6 gap-y-2">
            <button ref={done} type="button" onClick={onClose} className="font-bold text-bb-accent">
              Done
            </button>
            <button type="button" onClick={again} className="text-bb-text-sec">
              Add another
            </button>
            {saved.undo && !saved.undone && (
              <button type="button" onClick={undo} disabled={busy} className="text-bb-text-sec">
                {busy ? "Taking back…" : "Undo"}
              </button>
            )}
          </div>
          {error && <Alert>{error}</Alert>}
        </div>
      ) : !places ? (
        <div className="px-4 py-6 text-sm text-bb-text-sec">
          {loadError ? errorText(loadError) : "Loading accounts…"}
        </div>
      ) : (
        <form
          noValidate
          className="space-y-4 px-4 py-4 max-md:flex max-md:flex-1 max-md:flex-col max-md:pb-0"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          {(["from", "to"] as const).map((slot) => (
            <Row key={slot} label={slot === "from" ? "From" : "To"}>
              {places.map((p, i) => {
                const other = places.find((x) => x.id === d[slot === "from" ? "to" : "from"]);
                const pair = other && (slot === "from" ? ([p, other] as const) : [other, p]);
                const fits = !pair || "kind" in moveKind(pair[0], pair[1], places);
                return (
                  <Pick
                    key={p.id}
                    buttonRef={slot === "from" && i === 0 ? first : undefined}
                    on={d[slot] === p.id}
                    dim={!fits}
                    onClick={() => pick(slot, p.id)}
                  >
                    {p.label}
                  </Pick>
                );
              })}
            </Row>
          ))}

          <div ref={amount} className="space-y-4">
            {(twoAmounts(d, places) ? (["out", "in"] as const) : (["out"] as const)).map((side) => {
              const two = twoAmounts(d, places);
              const p = places.find((x) => x.id === (side === "out" ? d.from || d.to : d.to));
              const label = !two ? "Amount" : side === "out" ? "Sent" : "Received";
              return (
                <Row key={side} label={label}>
                  <span className="w-3 text-bb-text-sec max-md:empty:hidden">
                    {p ? (p.currency === "THB" ? "฿" : "$") : ""}
                  </span>
                  <NumInput
                    aria-label={label}
                    min={0}
                    value={d[side]}
                    onChange={(e) =>
                      setEdited(
                        typeAmount(d, !two && d.to && !d.from ? "in" : side, e.target.value, places)
                      )
                    }
                    className="w-44 max-md:w-60 border border-bb-border bg-bb-hover px-2 py-1.5 text-sm text-bb-text"
                  />
                </Row>
              );
            })}
          </div>

          <Row label="Day">
            <Pick on={d.date === today} onClick={() => setEdited({ ...d, date: today })}>
              Today
            </Pick>
            <Pick
              on={d.date === yesterdayOf(today)}
              onClick={() => setEdited({ ...d, date: yesterdayOf(today) })}
            >
              Yesterday
            </Pick>
            <input
              type="date"
              aria-label="Day"
              max={today}
              value={d.date}
              onChange={(e) => setEdited({ ...d, date: e.target.value })}
              className="border border-bb-border bg-bb-hover px-2 py-1 text-sm text-bb-text"
            />
          </Row>

          <Outcome d={d} places={places} marketRate={marketRate} />

          <div className="flex flex-wrap items-baseline gap-x-5 gap-y-2 border-t border-bb-border pt-3 text-sm max-md:sticky max-md:bottom-0 max-md:-mx-4 max-md:!mt-auto max-md:items-center max-md:bg-bb-bg max-md:px-4 max-md:py-2">
            <button
              ref={save}
              type="submit"
              disabled={busy || !!problem}
              className="font-bold text-bb-accent disabled:text-bb-text-dim max-md:min-w-24 max-md:text-left max-md:text-base"
            >
              {busy ? "Saving…" : "Save"}
            </button>
            <span className="min-w-0 flex-1 text-xs text-bb-text-sec">
              {problem ?? "Enter saves"}
            </span>
          </div>
          {error && <Alert>{error}</Alert>}
        </form>
      )}
    </div>
  );
}

/** What saving comes to: each balance after it, and the rate the figures give. */
function Outcome({
  d,
  places,
  marketRate,
}: {
  d: Draft;
  places: readonly Place[];
  marketRate?: number;
}) {
  const doubts = doubtsOf(d, places, marketRate);
  const rate = impliedRate(d, places);
  const lines = (["from", "to"] as const).flatMap((slot) => {
    const p = places.find((x) => x.id === d[slot]);
    const n = Number(slot === "from" ? d.out : d.in);
    if (!p || p.balance == null || !(n > 0) || d.from === d.to) return [];
    return [{ p, after: p.balance + (slot === "from" ? -n : n) }];
  });
  if (!lines.length && rate == null) return null;
  return (
    <div className="space-y-1 text-xs text-bb-text-sec">
      {lines.map(({ p, after }) => (
        <div key={p.id}>
          {p.label} {money(p.balance ?? 0, p.currency)} →{" "}
          <span className={after < -0.005 ? "text-bb-down-soft" : "text-bb-text"}>
            {money(after, p.currency)}
          </span>
        </div>
      ))}
      {rate != null && <div>Rate {rate.toFixed(4)} baht per dollar</div>}
      {doubts.rate && marketRate && (
        <div className="text-bb-warn">
          The market is near {marketRate.toFixed(2)}. Check the two amounts.
        </div>
      )}
      {doubts.short && (
        <div className="text-bb-warn">
          More than {doubts.short.label} holds. Check the amount, or an earlier entry is missing.
        </div>
      )}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline gap-3 text-sm max-md:flex-col max-md:gap-0">
      <span className="w-16 shrink-0 text-xs text-bb-text-sec">{label}</span>
      <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-5 gap-y-2">{children}</div>
    </div>
  );
}

function Pick({
  on,
  dim = false,
  onClick,
  buttonRef,
  children,
}: {
  on: boolean;
  /** Cannot be paired with the other side; pressing it says why. */
  dim?: boolean;
  onClick: () => void;
  buttonRef?: React.Ref<HTMLButtonElement>;
  children: React.ReactNode;
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={`py-1 max-md:text-left ${on ? "font-bold text-bb-accent" : dim ? "text-bb-text-dim" : "text-bb-text"}`}
    >
      {children}
    </button>
  );
}

function Alert({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="mt-3 text-xs text-bb-down-soft">
      {children}
    </div>
  );
}
