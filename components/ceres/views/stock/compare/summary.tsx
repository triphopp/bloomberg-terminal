"use client";

/** OVERVIEW's few lines of COMPARE: the ratings and one line per question, in the group COMPARE is set to. */

import { Card } from "../../portfolio/ui/Section";
import type { Colors } from "../pieces";
import { Ratings } from "./ratings";
import { inShort, reads } from "./read";
import { StandingHead, StandingRow } from "./standing";
import { useGroup } from "./use-peers";

export function AgainstOthers({
  symbol,
  colors,
  onMore,
}: {
  symbol: string;
  colors: Colors;
  onMore: () => void;
}) {
  // Not known to the screener, or not read: COMPARE says which; the first page goes without.
  const { data } = useGroup(symbol).query;
  if (!data) return null;
  const own = data.companies.find((c) => c.symbol === data.symbol);
  return (
    <Card
      colors={colors}
      title={
        data.scope === "business"
          ? "AGAINST COMPANIES OF THE SAME BUSINESS"
          : `AGAINST ${data.group.name.toUpperCase()}`
      }
      sub={`${data.group.companies} companies ${data.group.where}`}
      right={
        <button type="button" onClick={onMore} className="text-[10px] font-bold text-bb-accent">
          COMPARE ›
        </button>
      }
    >
      <div className="pb-4">
        <Ratings data={data} />
      </div>
      <StandingHead />
      {inShort(reads(data)).map((r) => (
        <StandingRow key={r.measure.key} read={r} own={own} />
      ))}
    </Card>
  );
}
