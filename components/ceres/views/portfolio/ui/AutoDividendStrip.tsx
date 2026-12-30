"use client";
import { useCallback, useEffect, useState } from "react";
import { apiGet, errorText } from "../../../lib/api";
import { dayText } from "../cash-days";
import { sendWrite } from "../cash-write";
import { type Colors, fmtAmt, fmtPx, fmtQty } from "../helpers";

/**
 * AUTO DIV — status of backend/dividend_auto.py: an ex-date that passed while a
 * stock was held is booked into DIVIDENDS by itself (gross = units held on the
 * ex-date × the market's per-unit). Not held on that day → nothing is booked.
 * This strip only says what the pass did / would do and lets the user run it now.
 */
interface AutoRow {
  account_id: string;
  asset: string;
  ex_date: string;
  amount_per_unit: number;
  held_units: number;
  total_received: number;
  currency: string;
  pay_date?: string;
  pay_date_estimated?: boolean;
  error?: string;
}
interface AutoStatus {
  enabled: boolean;
  interval_s: number;
  lookback_days: number;
  last_run: { at: string | null; booked: AutoRow[]; errors: AutoRow[] };
  preview: { to_book: AutoRow[]; skipped?: Skipped[]; error?: string };
}
interface Skipped {
  asset: string;
  reason: string;
}

/** The stocks whose dividends Yahoo did not give: not looked at, which is not "none". */
const notAsked = (rows: Skipped[] | undefined) => [
  ...new Set((rows ?? []).filter((s) => s.reason.startsWith("market:")).map((s) => s.asset)),
];

const sym = (ccy: string) => (ccy === "THB" ? "฿" : "$");
const fmtTotal = (r: AutoRow) => `${sym(r.currency)}${fmtAmt(r.total_received)}`;

export function AutoDividendStrip({ colors, onBooked }: { colors: Colors; onBooked: () => void }) {
  const [st, setSt] = useState<AutoStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [unread, setUnread] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setSt(await apiGet<AutoStatus>("/api/v2/portfolio/dividends/auto", signal));
      setUnread(null);
    } catch (e) {
      if (!signal?.aborted) setUnread(errorText(e));
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    return () => ac.abort();
  }, [load]);

  const runNow = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await sendWrite("/api/v2/portfolio/dividends/auto/run", "POST", { dry_run: false });
      if (r.status !== "done") throw new Error(r.message);
      const d = r.body as { booked?: AutoRow[]; errors?: AutoRow[]; skipped?: Skipped[] };
      const booked: AutoRow[] = d.booked ?? [];
      const errors: AutoRow[] = d.errors ?? [];
      const missed = notAsked(d.skipped);
      setMsg(
        (booked.length
          ? `BOOKED ${booked.map((b) => `${b.asset} ${fmtTotal(b)}`).join(" · ")}`
          : `NOTHING TO BOOK${errors.length ? ` · ${errors.length} REFUSED` : ""}`) +
          (missed.length ? ` · YAHOO NOT READ FOR ${missed.join(", ")}` : "")
      );
      if (booked.length) onBooked();
      load();
    } catch (e) {
      setMsg(`ERROR ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  if (!st)
    return unread ? (
      <div role="alert" className="border-b px-3 py-1 font-mono text-[8px] text-bb-down-soft">
        AUTO DIV could not be read — {unread}
      </div>
    ) : null;
  const pending = st.preview?.to_book ?? [];
  const missed = notAsked(st.preview?.skipped);
  const last = st.last_run?.at ? new Date(st.last_run.at) : null;
  const hours = Math.round(st.interval_s / 3600);

  return (
    <div
      className="px-3 py-1 border-b flex items-center gap-3 flex-wrap text-[8px] font-mono"
      style={{ borderColor: colors.border, background: "#050505" }}
      title={`Ex-date passed + units held on it → booked automatically (gross = held × per-unit, instrument currency). Not held on the ex-date → nothing. A row already booked by hand (XD ±10 days) is never doubled; a deleted AUTO row is not re-created. Lookback ${st.lookback_days} days. Pay date = the one announced (SETTRADE / Alpaca), else the ex-date (≈) — check against the broker statement.`}
    >
      <span style={{ color: "#a78bfa" }}>AUTO DIV</span>
      <span style={{ color: st.enabled ? "#4ade80" : colors.textSecondary }}>
        {st.enabled ? `ON · EVERY ${hours}H` : "OFF (DIVIDEND_AUTO_INTERVAL=0)"}
      </span>
      {last && (
        <span style={{ color: colors.textSecondary }}>
          LAST {last.toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" })}
          {st.last_run.booked.length > 0 && ` · BOOKED ${st.last_run.booked.length}`}
          {st.last_run.errors.length > 0 && (
            <span style={{ color: "#f87171" }}> · REFUSED {st.last_run.errors.length}</span>
          )}
        </span>
      )}
      {pending.length > 0 ? (
        <span style={{ color: "#fbbf24" }}>
          WAITING:{" "}
          {pending
            .map(
              (p) =>
                `${p.asset} XD ${dayText(p.ex_date)} ${fmtQty(p.held_units)}×${fmtPx(p.amount_per_unit)} = ${fmtTotal(p)}`
            )
            .join(" · ")}
        </span>
      ) : (
        !st.preview?.error && <span style={{ color: colors.textSecondary }}>NOTHING WAITING</span>
      )}
      {st.preview?.error && (
        <span className="text-bb-down-soft">WAITING NOT KNOWN ({st.preview.error})</span>
      )}
      {missed.length > 0 && (
        <span className="text-bb-warn" title="Asked again in 10 minutes and at every pass.">
          YAHOO NOT READ FOR {missed.join(", ")}
        </span>
      )}
      {msg && <span style={{ color: msg.startsWith("ERROR") ? "#f87171" : "#4ade80" }}>{msg}</span>}
      <button
        type="button"
        onClick={runNow}
        disabled={busy}
        className="ml-auto hover:opacity-70 disabled:opacity-40"
        style={{ color: "#a78bfa" }}
      >
        {busy ? "RUNNING…" : "RUN NOW"}
      </button>
    </div>
  );
}
