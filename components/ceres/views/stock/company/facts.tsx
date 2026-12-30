import type { ReactNode } from "react";
import { LedgerRow } from "../../portfolio/ui/Section";
import type { Colors } from "../pieces";

/** The figures beside a table: rows, a heading when they need one, a note under them. */
export function Facts({
  title,
  rows,
  note,
  colors,
}: {
  title?: string;
  rows: readonly (readonly [string, ReactNode])[];
  note?: string;
  colors: Colors;
}) {
  return (
    <div>
      {title && (
        <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">{title}</p>
      )}
      {rows.map(([label, value]) => (
        <LedgerRow key={label} label={label} value={value} colors={colors} />
      ))}
      {note && <p className="pt-2 text-[10px] leading-relaxed text-bb-text-sec">{note}</p>}
    </div>
  );
}
