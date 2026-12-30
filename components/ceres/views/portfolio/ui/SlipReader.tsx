"use client";
import { Loader2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { apiGet } from "../../../lib/api";
import type { Colors } from "../helpers";
import { MAX_QUEUE, NO_QUEUE, type SlipQueue, advanceQueue, startQueue } from "../slip-queue";

// Broker order-slip screenshot → ENTRY fields (backend/slip_ocr/). It only
// fills the form; the person still reads it over and presses SAVE.

export interface SlipCheck {
  id: string;
  level: "ok" | "warn" | "error";
  message: string;
}

export interface SlipForm {
  instrument?: "stock";
  side: "buy" | "sell";
  account_hint: string | null;
  symbol: string;
  volume: string;
  note: string;
  broker_order_ref: string | null;
  executed_at: string | null;
  fee_breakdown: Record<string, string> | null;
  /** The slip's paying / receiving account as printed ("DIME! FCD"). */
  settlement_wallet?: string | null;
  date_entry?: string;
  price_entry?: string;
  fee_entry?: string;
  date_exit?: string;
  price_exit?: string;
  fee_exit?: string;
}

/** An option order slip (slip_ocr/parsers/dime_option.py). */
export interface OptionSlipForm {
  instrument: "option";
  side: "buy" | "sell" | "";
  account_hint: string | null;
  underlying: string;
  option_type: "call" | "put" | "";
  strike: string;
  expiry: string;
  contracts: string;
  multiplier: string;
  price: string;
  limit_price: string | null;
  trade_date: string;
  executed_at: string | null;
  submitted_at: string | null;
  settle_date: string | null;
  broker_order_ref: string | null;
  order_type: string | null;
  fee_items: { component: string; amount: string }[];
  fee_total: string;
  note: string;
}

/** A bank transfer slip (slip_ocr/parsers/bank_transfer.py): money in / out, not a trade. */
export interface TransferSlip {
  transferred_at: string | null;
  ref_code: string | null;
  from_name: string | null;
  from_account: string | null;
  to_name: string | null;
  to_account: string | null;
  amount: string | null;
  memo: string | null;
  bank: string | null;
  unread: string[];
}

/** What CASH is pre-filled with — a guess from the names on the slip; the person confirms. */
export interface TransferHint {
  flow_type: "DEPOSIT" | "WITHDRAW" | null;
  account_id: string | null;
  date: string | null;
  amount: string | null;
  ref_code: string | null;
}

export interface SlipResult {
  engine: string;
  /** What the slip is: a broker order, a bank transfer, or neither. */
  slip_kind?: "trade" | "transfer" | null;
  transfer?: TransferSlip;
  transfer_hint?: TransferHint;
  broker: string | null;
  status: "ok" | "review" | "fail";
  form: SlipForm | OptionSlipForm | null;
  checks: SlipCheck[];
  warnings: string[];
  duplicates?: { id: string; symbol: string; date_entry: string; volume: number }[];
  image_sha256?: string;
  /** Every screenshot of the order, top to bottom. */
  image_sha256s?: string[];
}

/** How several pictures picked at once are read: "orders" (a queue) or "pages". */
const MULTI_KEY = "bloomberg_slip_multi";

export const isOptionSlip = (f: SlipResult["form"]): f is OptionSlipForm =>
  !!f && (f as OptionSlipForm).instrument === "option";

const LEVEL = {
  ok: { mark: "✓", color: "#4ade80" },
  warn: { mark: "!", color: "#fbbf24" },
  error: { mark: "✗", color: "#f87171" },
} as const;

export function SlipReader({
  colors,
  onFill,
  onPages,
  onTransfer,
  resetSeq = 0,
  nextSeq = 0,
  onSkip,
}: {
  colors: Colors;
  onFill: (r: SlipResult) => void;
  /** A bank transfer slip was read: hand it to CASH. Unset = say where it goes instead. */
  onTransfer?: (hint: TransferHint) => void;
  /** The screenshots being read, so ENTRY can show them beside the form. */
  onPages?: (files: File[]) => void;
  /** Bumped by ENTRY after SAVE / CLEAR: the next image starts a new order. */
  resetSeq?: number;
  /** Bumped by ENTRY after a SAVE (or a skip): the next slip of the queue is read. */
  nextSeq?: number;
  /** ข้ามใบนี้ in the queue: ENTRY empties the form and bumps `nextSeq`. */
  onSkip?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [warm, setWarm] = useState<boolean | null>(null);
  const [result, setResult] = useState<SlipResult | null>(null);
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const onFillRef = useRef(onFill);
  onFillRef.current = onFill;

  useEffect(() => {
    apiGet<{ ocr_loaded?: boolean }>("/api/v2/portfolio/slip/status")
      .then((d) => {
        setWarm(Boolean(d.ocr_loaded));
        // Load the model while the person finds the screenshot.
        if (!d.ocr_loaded) fetch("/api/v2/portfolio/slip/warm", { method: "POST" }).catch(() => {});
      })
      .catch(() => setWarm(null));
  }, []);

  useEffect(() => {
    if (!busy) return;
    const t0 = Date.now();
    const id = setInterval(() => setElapsed(Math.round((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(id);
  }, [busy]);

  // Screenshots of the order being read. A long option slip needs its top and
  // bottom half: after a result that is not "ok", the next image is taken as
  // the rest of the SAME order and all of them are read together.
  const [pages, setPages] = useState<File[]>([]);
  const pagesRef = useRef(pages);
  pagesRef.current = pages;
  const resultRef = useRef(result);
  resultRef.current = result;
  const onPagesRef = useRef(onPages);
  onPagesRef.current = onPages;
  useEffect(() => {
    onPagesRef.current?.(pages);
  }, [pages]);
  // The form was saved or cleared — whatever was read belongs to that order.
  useEffect(() => {
    if (!resetSeq) return;
    setPages([]);
    setResult(null);
    setError("");
  }, [resetSeq]);

  const read = async (incoming: File[], mode: "auto" | "append" | "new" = "auto") => {
    const files = incoming.filter((f) => f.type.startsWith("image/"));
    if (!files.length) {
      setError("Not an image — drop a PNG / JPG / WEBP screenshot");
      return;
    }
    // Only an unfinished OPTION slip (or one that could not be read at all)
    // takes the next image as its other half. A stock slip is one screenshot —
    // appending to a "review" stock read glued the next order onto the last one.
    const prev = resultRef.current;
    const unfinished =
      prev?.status === "fail" || (prev?.status === "review" && isOptionSlip(prev.form));
    const append =
      mode === "append" || (mode === "auto" && pagesRef.current.length > 0 && unfinished);
    const all = (append ? [...pagesRef.current, ...files] : files).slice(0, 4);
    setPages(all);
    setBusy(true);
    setElapsed(0);
    setError("");
    setResult(null);
    try {
      const fd = new FormData();
      for (const f of all) fd.append("files", f);
      const r = await fetch("/api/v2/portfolio/slip/read", { method: "POST", body: fd });
      const d = await r.json();
      if (!r.ok) {
        setError(d.detail || d.error || "Slip read failed");
        return;
      }
      const res = d as SlipResult;
      setResult(res);
      setWarm(true);
      if (res.form) onFillRef.current(res);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Network error");
    } finally {
      setBusy(false);
    }
  };
  const readRef = useRef(read);
  readRef.current = read;

  // Several pictures picked at once: by default each is its own order, read one
  // at a time (slip-queue.ts); "คำสั่งเดียว" reads them together as the pages of
  // one long slip (an option order that needs two screens), as before.
  const [multi, setMulti] = useState<"orders" | "pages">(() => {
    if (typeof window === "undefined") return "orders";
    try {
      return localStorage.getItem(MULTI_KEY) === "pages" ? "pages" : "orders";
    } catch {
      return "orders";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(MULTI_KEY, multi);
    } catch {
      /* private mode */
    }
  }, [multi]);
  const multiRef = useRef(multi);
  multiRef.current = multi;
  const [queue, setQueue] = useState<SlipQueue<File>>(NO_QUEUE);
  const queueRef = useRef(queue);
  queueRef.current = queue;
  const [queueNote, setQueueNote] = useState("");

  /** Pictures from the picker / a drop: a queue of orders, or one order's pages. */
  const take = (incoming: File[]) => {
    const files = incoming.filter((f) => f.type.startsWith("image/"));
    if (files.length > 1 && multiRef.current === "orders") {
      const { first, queue: q, dropped } = startQueue(files);
      setQueue(q);
      setQueueNote(dropped ? `Over ${MAX_QUEUE} — the last ${dropped} were not queued` : "");
      if (first) void readRef.current([first], "new");
      return;
    }
    void readRef.current(incoming, incoming.length > 1 ? "new" : "auto");
  };
  // Drops and pastes are heard on the whole page, and two readers can be on it:
  // RECORD, and the same form opened over it (core/quick-cash.tsx). Only the one
  // in front takes the picture, or one slip fills both forms.
  const rootRef = useRef<HTMLDivElement>(null);
  const inFront = () => {
    const root = rootRef.current;
    if (!root?.getClientRects().length) return false;
    const over = document.querySelector("[data-record-panel]");
    return !over || over.contains(root);
  };
  const inFrontRef = useRef(inFront);
  inFrontRef.current = inFront;
  const takeRef = useRef(take);
  takeRef.current = take;

  // The slip on screen was saved (or skipped): read the next one of the queue.
  // Declared after the reset above, so it runs after it in the same commit.
  useEffect(() => {
    if (!nextSeq) return;
    const { next, queue: q } = advanceQueue(queueRef.current);
    setQueue(q);
    if (!q.total) setQueueNote("");
    if (next) void readRef.current([next], "new");
  }, [nextSeq]);

  // ENTRY is the drop target while this reader is mounted. The full-screen
  // hint appears only during a file drag; the resting control stays compact.
  useEffect(() => {
    const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes("Files");
    const onDragOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = busyRef.current ? "none" : "copy";
      if (inFrontRef.current()) setOver(true);
    };
    const onDragLeave = (e: DragEvent) => {
      if (!e.relatedTarget) setOver(false);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setOver(false);
      if (busyRef.current || !inFrontRef.current()) return;
      const files = Array.from(e.dataTransfer?.files ?? []);
      if (files.length) takeRef.current(files);
    };
    document.addEventListener("dragover", onDragOver);
    document.addEventListener("dragleave", onDragLeave);
    document.addEventListener("drop", onDrop);
    return () => {
      document.removeEventListener("dragover", onDragOver);
      document.removeEventListener("dragleave", onDragLeave);
      document.removeEventListener("drop", onDrop);
    };
  }, []);

  // Ctrl+V a screenshot anywhere on the tab — also while the caret is in a
  // field: an image has nowhere to go in a text box, and requiring a click
  // outside first read as "paste does nothing until I reload".
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (busyRef.current || !inFrontRef.current()) return;
      const item = Array.from(e.clipboardData?.items ?? []).find((i) =>
        i.type.startsWith("image/")
      );
      const file = item?.getAsFile();
      if (file) {
        e.preventDefault();
        readRef.current([file]);
      }
    };
    document.addEventListener("paste", onPaste);
    return () => document.removeEventListener("paste", onPaste);
  }, []);

  const statusColor =
    result?.status === "ok" ? "#4ade80" : result?.status === "review" ? "#fbbf24" : "#f87171";

  return (
    <div ref={rootRef} className="space-y-1.5">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <button
          type="button"
          disabled={busy}
          className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 text-[9px] font-bold hover:opacity-75 disabled:cursor-not-allowed disabled:opacity-60"
          style={{ color: colors.accent }}
          title="Read a broker slip and fill the form"
          onClick={() => fileRef.current?.click()}
        >
          {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
          <span>{busy ? `Reading slip… ${elapsed}s` : "READ SLIP"}</span>
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[9px]">
        <span className="text-bb-text-sec max-md:w-full">Several images =</span>
        {(
          [
            ["orders", "several orders"],
            ["pages", "one long order"],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            type="button"
            aria-pressed={multi === k}
            onClick={() => setMulti(k)}
            className={`hover:opacity-75 ${multi === k ? "font-bold text-bb-accent underline underline-offset-2" : "text-bb-text-sec"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {queue.total > 0 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[9px] font-bold">
          <span className="text-bb-accent">
            Slip {queue.at} / {queue.total}
            {queue.waiting.length ? ` · ${queue.waiting.length} left` : " · last"} — the next opens
            after SAVE
          </span>
          {onSkip && (
            <button
              type="button"
              disabled={busy}
              onClick={onSkip}
              className="text-bb-accent hover:opacity-75 disabled:opacity-40"
            >
              {queue.waiting.length ? "SKIP →" : "SKIP (end)"}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setQueue(NO_QUEUE);
              setQueueNote("");
            }}
            className="font-normal text-bb-text-sec hover:opacity-75"
          >
            STOP QUEUE
          </button>
        </div>
      )}
      {queueNote && <div className="text-[9px] text-bb-down-soft">{queueNote}</div>}
      {busy && warm === false && (
        <div className="text-[9px]" style={{ color: colors.textSecondary }}>
          Loading the OCR model (first time)
        </div>
      )}
      {over && (
        <div className="pointer-events-none fixed inset-0 z-[100] flex items-center justify-center bg-black/75">
          <div
            className="m-4 flex h-[calc(100%-2rem)] w-full items-center justify-center border-2 border-dashed text-sm font-bold"
            style={{ borderColor: colors.accent, color: colors.accent }}
          >
            {busy ? "Reading slip" : "Drop to read the slip"}
          </div>
        </div>
      )}
      {pages.length > 0 && !busy && (
        <div className="flex items-center gap-3 text-[9px]" style={{ color: colors.textSecondary }}>
          <span>
            {pages.length} image{pages.length > 1 ? "s" : ""} of this order
            {(result?.status === "fail" ||
              (result?.status === "review" && isOptionSlip(result.form))) &&
              " — the next image joins this order"}
          </span>
          <button
            type="button"
            className="hover:opacity-70"
            style={{ color: colors.accent }}
            onClick={() => {
              setPages([]);
              setResult(null);
              setError("");
            }}
          >
            NEW SLIP
          </button>
        </div>
      )}
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        multiple
        className="hidden"
        onChange={(e) => {
          const fs = Array.from(e.target.files ?? []);
          if (fs.length) take(fs);
          e.target.value = "";
        }}
      />

      {error && (
        <div className="text-[9px]" style={{ color: "#f87171" }}>
          ✗ {error}
        </div>
      )}

      {result?.slip_kind === "transfer" && result.transfer && (
        <div className="text-[9px] font-mono space-y-0.5">
          <div className="font-bold" style={{ color: "#fbbf24" }}>
            Bank transfer{result.transfer.bank ? ` ${result.transfer.bank}` : ""} — cash in / out,
            not a trade
          </div>
          <div style={{ color: colors.textSecondary }}>
            {result.transfer.transferred_at?.replace("T", " ") ?? "—"} ·{" "}
            {result.transfer.amount ?? "?"} THB · {result.transfer.from_name ?? "?"} →{" "}
            {result.transfer.to_name ?? "?"}
            {result.transfer.ref_code ? ` · ${result.transfer.ref_code}` : ""}
          </div>
          {onTransfer && result.transfer_hint ? (
            <button
              type="button"
              className="font-bold hover:opacity-75"
              style={{ color: colors.accent }}
              onClick={() => result.transfer_hint && onTransfer(result.transfer_hint)}
            >
              → CASH ·{" "}
              {result.transfer_hint.flow_type === "DEPOSIT"
                ? "+ DEPOSIT"
                : result.transfer_hint.flow_type === "WITHDRAW"
                  ? "− WITHDRAW"
                  : "DEPOSIT / WITHDRAW"}
              {result.transfer_hint.account_id ? ` · ${result.transfer_hint.account_id}` : ""}{" "}
              (check before saving)
              {queue.waiting.length > 0 &&
                ` · going to CASH drops the ${queue.waiting.length} queued — or SKIP this one`}
            </button>
          ) : (
            <div style={{ color: colors.textSecondary }}>
              Fund deposits go in FUND → DEPOSITS (attach this slip there)
            </div>
          )}
        </div>
      )}

      {result && result.slip_kind !== "transfer" && (
        <div className="text-[9px] font-mono space-y-0.5">
          <div>
            <span style={{ color: statusColor }} className="font-bold">
              {result.status === "ok"
                ? "READ OK — every figure agrees"
                : result.status === "review"
                  ? "REVIEW — filled, check the flagged fields"
                  : "FAIL — not enough read to fill the form"}
            </span>
            {result.broker && (
              <span style={{ color: colors.textSecondary }}> · {result.broker}</span>
            )}
          </div>
          {result.checks.map((c) => (
            <div key={c.id} style={{ color: colors.textSecondary }}>
              <span style={{ color: LEVEL[c.level].color }}>{LEVEL[c.level].mark}</span> {c.message}
            </div>
          ))}
          {result.warnings.map((w) => (
            <div key={w} style={{ color: "#fbbf24" }}>
              ! {w}
            </div>
          ))}
          {!!result.duplicates?.length && (
            <div style={{ color: "#f87171" }} className="font-bold">
              ✗ This order number is already saved:{" "}
              {result.duplicates
                .map((d) => `${d.symbol} ${d.date_entry} × ${d.volume}`)
                .join(" · ")}{" "}
              — do not save it again
            </div>
          )}
        </div>
      )}
    </div>
  );
}
