"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  type AmericanIvResponse,
  type IvSmileChain,
  type IvSource,
  type SmileFitMode,
  type SmileSide,
  type SmileTenor,
  type SviFitResponse,
  buildIvSmile,
  chooseSmileExpiry,
  expiryDays,
  parityForward,
  selectSmileTenors,
  smileSamples,
  smileWingMetrics,
} from "../lib/iv-smile";
import { SD_COUNTS, type SdCount, rangeForSd } from "../lib/options-term";
import { SAVED_AUTO, asOfDay } from "../lib/saved-chain";
import { useOptionTerms } from "./useStockData";

class ChainError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function fetchChain(
  symbol: string,
  expiry: string | undefined,
  saved: string,
  signal: AbortSignal
) {
  const params = new URLSearchParams({ symbol, saved });
  if (expiry) params.set("expiry", expiry);
  const res = await fetch(`/api/options?${params}`, { signal });
  const body = await res.json();
  if (!res.ok)
    throw new ChainError(body.error ?? `Options request failed (${res.status})`, res.status);
  if (
    body.symbol !== symbol ||
    !Array.isArray(body.calls) ||
    !Array.isArray(body.puts) ||
    !Array.isArray(body.expirations) ||
    typeof body.expiry !== "string"
  )
    throw new ChainError("Invalid options response", 502);
  if (expiry && body.expiry !== expiry)
    throw new ChainError("Selected expiry is no longer available. Choose another expiry.", 422);
  return body as IvSmileChain;
}

async function fetchAmericanIv(symbol: string, expiry: string, saved: string, signal: AbortSignal) {
  const params = new URLSearchParams({ symbol, expiry, saved });
  const res = await fetch(`/api/options/american-iv?${params}`, { signal });
  const body = await res.json();
  if (!res.ok) throw new Error(body.error ?? `American IV failed (${res.status})`);
  if (body.expiry !== expiry || !Array.isArray(body.contracts))
    throw new Error("Invalid American IV response");
  return body as AmericanIvResponse;
}

const LS_ZONES = "bloomberg_smile_zones";
const LS_SD = "bloomberg_smile_sd";

/**
 * Shared compact/expanded state; chain and fit requests start only on the IV tab.
 * `refetchMs` re-reads the chains and the CRR IV on that interval (OPT passes it
 * only while the US session is open — `lib/options-live.ts`); the SVI fits follow,
 * being keyed on the chain's `dataUpdatedAt`. Default: no polling.
 * `saved` = which chain (`lib/saved-chain.ts`): a saved one counts its days from its own date.
 */
export function useIvSmile(
  symbol: string | null,
  enabled: boolean,
  refetchMs: number | false = false,
  saved = SAVED_AUTO
) {
  const [selection, setSelection] = useState<{ symbol: string; expiry: string } | null>(null);
  const [rangePercent, setRangePercent] = useState(25);
  const [quotedOnly, setQuotedOnly] = useState(true);
  const [ivSource, setIvSource] = useState<IvSource>("mid");
  const [fitMode, setFitMode] = useState<SmileFitMode>("observed");
  const [showPoints, setShowPoints] = useState(true);
  const [showOi, setShowOi] = useState(false);
  // ITM / ATM / OTM / DEEP bands behind the smile; on unless switched off (per browser).
  const [showZones, setShowZonesState] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      return localStorage.getItem(LS_ZONES) !== "0";
    } catch {
      return true;
    }
  });
  const setShowZones = (on: boolean) => {
    setShowZonesState(on);
    try {
      localStorage.setItem(LS_ZONES, on ? "1" : "0");
    } catch {
      /* ignore */
    }
  };
  // ±1…±n σ lines by expiry; ±1 unless chosen otherwise (per browser).
  const [sdCount, setSdCountState] = useState<SdCount>(() => {
    if (typeof window === "undefined") return 1;
    try {
      const saved = localStorage.getItem(LS_SD);
      return SD_COUNTS.find((n) => String(n) === saved) ?? 1;
    } catch {
      return 1;
    }
  });
  const setSdCount = (n: SdCount) => {
    setSdCountState(n);
    try {
      localStorage.setItem(LS_SD, String(n));
    } catch {
      /* ignore */
    }
  };
  const [oiSelection, setOiSelection] = useState<{ symbol: string; expiry: string } | null>(null);
  const [side, setSide] = useState<SmileSide>("both");
  const [compare, setCompare] = useState(false);
  const [months, setMonths] = useState<number[]>([1, 3, 5, 7, 9]);
  const retry = (attempt: number, error: Error) =>
    !(error instanceof ChainError && error.status < 500) && attempt < 1;
  const discovery = useQuery<IvSmileChain, Error>({
    queryKey: ["options", "chain", symbol, "default", saved],
    queryFn: ({ signal }) => fetchChain(symbol ?? "", undefined, saved, signal),
    enabled: enabled && !!symbol,
    staleTime: 5 * 60_000,
    refetchInterval: refetchMs,
    retry,
  });
  const available = discovery.data?.symbol === symbol ? discovery.data : undefined;
  const today = asOfDay(available?.asOf);
  const expiry =
    selection?.symbol === symbol &&
    available?.expirations.includes(selection.expiry) &&
    expiryDays(selection.expiry, today) >= 0
      ? selection.expiry
      : chooseSmileExpiry(available?.expirations ?? [], today);
  const tenors: SmileTenor[] = compare
    ? selectSmileTenors(available?.expirations ?? [], months, today)
    : expiry
      ? [{ months: [], expiry, days: expiryDays(expiry, today) }]
      : [];
  const chains = useQueries({
    queries: tenors.map((tenor) => ({
      queryKey: [
        "options",
        "chain",
        symbol,
        tenor.expiry ?? `missing-${tenor.months.join("-")}`,
        saved,
      ],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        fetchChain(symbol ?? "", tenor.expiry ?? undefined, saved, signal),
      enabled: enabled && !!symbol && !!tenor.expiry && tenor.expiry !== available?.expiry,
      staleTime: 5 * 60_000,
      refetchInterval: refetchMs,
      retry,
    })),
  });
  // European (index) options: Black-76 on the parity forward, no tree.
  const terms = useOptionTerms(symbol, enabled, saved);
  const european = terms.data?.exercise === "european";
  const wantTree = ivSource === "mid" && terms.data?.exercise === "american";
  const waitTerms = ivSource === "mid" && terms.isPending;
  const american = useQueries({
    queries: tenors.map((tenor) => ({
      queryKey: [
        "options",
        "american-iv",
        symbol,
        tenor.expiry ?? `missing-${tenor.months.join("-")}`,
        saved,
      ],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        fetchAmericanIv(symbol ?? "", tenor.expiry ?? "", saved, signal),
      enabled: enabled && wantTree && !!symbol && !!tenor.expiry && (tenor.days ?? 0) > 0,
      staleTime: 5 * 60_000,
      refetchInterval: refetchMs,
      retry: false,
    })),
  });
  const slices = tenors.map((tenor, index) => {
    const query = tenor.expiry === available?.expiry ? discovery : chains[index];
    const chain =
      query.data?.symbol === symbol && query.data?.expiry === tenor.expiry ? query.data : undefined;
    const tree = american[index];
    const treeData =
      wantTree && tree?.data?.symbol === symbol && tree.data.expiry === tenor.expiry
        ? tree.data
        : undefined;
    // Stocks/ETFs: CRR American from the backend. Index (or a failed tree): Black-76 on the
    // parity forward here. 0DTE: Yahoo's own figure.
    const treePending =
      !!tenor.expiry && (tenor.days ?? 0) > 0 && (waitTerms || (wantTree && !!tree?.isPending));
    const timeYears = treeData?.timeYears ?? (tenor.days != null ? tenor.days / 365 : 0);
    const parity =
      chain && ivSource === "mid" && !treeData && timeYears > 0 && (!wantTree || tree?.isError)
        ? parityForward(chain, timeYears)
        : null;
    // Never draw Yahoo's IV while the tree is on its way: the curve would jump under the user.
    const build = (range: number) =>
      chain && !treePending
        ? buildIvSmile(
            chain,
            range,
            quotedOnly,
            treeData
              ? { source: "crr", contracts: treeData.contracts }
              : parity
                ? {
                    source: "mid",
                    forward: parity.forward,
                    discount: parity.discount,
                    timeYears,
                  }
                : undefined
          )
        : null;
    const reference = treeData?.forward ?? parity?.forward ?? chain?.spot ?? 0;
    let prepared = build(rangePercent);
    // ±1σ to this expiry in percent, from this smile's own ATM IV (calendar days, as the header).
    const atm = smileWingMetrics(prepared?.points ?? [], reference, timeYears).atm;
    const movePct =
      atm != null && tenor.days != null && tenor.days > 0
        ? atm * Math.sqrt(tenor.days / 365)
        : null;
    // The strikes reach as far as the σ lines: ±3σ beyond K ±25% widens the window, not the gap.
    const range = compare ? rangePercent : rangeForSd(rangePercent, movePct, sdCount);
    if (range !== rangePercent) prepared = build(range);
    const samples = prepared && chain ? smileSamples(prepared.points, side, reference) : [];
    return {
      ...tenor,
      data: chain,
      prepared,
      samples,
      timeYears,
      parity,
      american: treeData,
      americanError: wantTree ? (tree?.error ?? null) : ivSource === "mid" ? terms.error : null,
      reference,
      movePct,
      /** Strike window drawn (± % of spot, 0 = all): wider than K when the σ lines need it. */
      rangePercent: range,
      dataVersion: query.dataUpdatedAt,
      loading: !!tenor.expiry && (query.isPending || treePending),
      fetching: query.isFetching,
      error: tenor.expiry ? query.error : null,
    };
  });
  const fits = useQueries({
    queries: slices.map((slice) => ({
      queryKey: [
        "options",
        "smile-fit",
        "raw-svi-v3",
        ivSource,
        slice.american ? "crr" : slice.parity ? "b76" : "yf",
        symbol,
        slice.expiry ?? `missing-${slice.months.join("-")}`,
        slice.dataVersion,
        saved,
        slice.rangePercent,
        quotedOnly,
        side,
        slice.timeYears,
      ],
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<SviFitResponse> => {
        const res = await fetch("/api/options/smile-fit", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal,
          body: JSON.stringify({
            referencePrice: slice.american || slice.parity ? slice.reference : slice.data?.spot,
            reference: slice.american || slice.parity ? "forward" : "spot",
            timeYears: slice.timeYears,
            series: slice.samples,
          }),
        });
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `SVI fit failed (${res.status})`);
        return body;
      },
      enabled:
        enabled &&
        fitMode === "raw_svi" &&
        !!slice.data &&
        !!slice.prepared &&
        slice.data.spot > 0 &&
        slice.timeYears > 0,
      staleTime: 5 * 60_000,
      retry: false,
    })),
  });
  const error = discovery.error;
  return {
    symbol,
    expiry,
    rangePercent,
    setRangePercent,
    quotedOnly,
    setQuotedOnly,
    ivSource,
    setIvSource,
    european,
    fitMode,
    setFitMode,
    showPoints,
    setShowPoints,
    showOi,
    setShowOi,
    showZones,
    setShowZones,
    sdCount,
    setSdCount,
    oiExpiry:
      oiSelection?.symbol === symbol && slices.some((s) => s.expiry === oiSelection.expiry)
        ? oiSelection.expiry
        : slices.find((s) => s.expiry)?.expiry,
    selectOiExpiry: (expiry: string) => {
      if (symbol) setOiSelection({ symbol, expiry });
    },
    side,
    setSide,
    compare,
    setCompare,
    months,
    toggleMonth: (month: number) =>
      setMonths((prev) =>
        prev.includes(month)
          ? prev.length > 1
            ? prev.filter((m) => m !== month)
            : prev
          : [...prev, month].sort((a, b) => a - b)
      ),
    slices: slices.map((slice, index) => ({
      ...slice,
      fit: fitMode === "raw_svi" ? fits[index].data : undefined,
      fitLoading:
        fitMode === "raw_svi" &&
        !!slice.data &&
        slice.data.spot > 0 &&
        slice.timeYears > 0 &&
        fits[index].isPending,
      fitError: fitMode === "raw_svi" ? fits[index].error : null,
    })),
    expirations: available?.expirations ?? [],
    /** The day the chain is from, YYYY-MM-DD; undefined = today (live). */
    today,
    /** Which chain was asked for, and what came back. */
    savedMode: saved,
    origin: slices.find((s) => s.data)?.data ?? available,
    loading: enabled && !!symbol && discovery.isPending,
    fetching:
      discovery.isFetching ||
      slices.some((s) => s.fetching) ||
      fits.some((f) => f.isFetching) ||
      american.some((a) => a.isFetching),
    error,
    noOptions: error instanceof ChainError && error.status === 404,
    selectExpiry: (value: string) => {
      if (symbol) setSelection({ symbol, expiry: value });
    },
    refresh: () => {
      void discovery.refetch();
      for (const query of american) void query.refetch();
      chains.forEach((query, index) => {
        if (tenors[index].expiry && tenors[index].expiry !== available?.expiry)
          void query.refetch();
      });
    },
  };
}
