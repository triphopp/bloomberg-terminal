"use client";

/**
 * "SAVED · 17 DEC 16:00 ET" beside anything computed from a saved option chain, and
 * "THIN QUOTES" when few contracts near the money had a bid and an ask. Nothing when the
 * chain is live and well quoted.
 */
import { type ChainOrigin, savedLabel } from "../../lib/saved-chain";

export function SavedChainTag({
  origin,
  className = "",
}: {
  origin: Partial<ChainOrigin> | null | undefined;
  className?: string;
}) {
  const label = savedLabel(origin?.saved);
  const quotes = origin?.quotes;
  if (!label && !quotes?.thin) return null;
  return (
    <span className={`whitespace-nowrap text-bb-accent ${className}`}>
      {label && (
        <span
          title={`${origin?.saved?.note} Days to expiry, the rate and the dividends are that moment's.`}
        >
          {label}
        </span>
      )}
      {quotes?.thin && (
        <span
          title={`Only ${((quotes.nearShare ?? 0) * 100).toFixed(0)}% of the contracts near the money have a bid and an ask — as in the first minutes after the open or a shut market. Read the IVs with care.`}
        >
          {label ? " · " : ""}THIN QUOTES
        </span>
      )}
    </span>
  );
}
