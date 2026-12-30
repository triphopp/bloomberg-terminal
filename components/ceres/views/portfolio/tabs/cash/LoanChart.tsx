"use client";
import { useMemo, useState } from "react";
import { type LoanRow, loanPicture } from "../../loan-view";
import { Day } from "./Day";
import { money } from "./form";

/** What is owed over time, and under it what each payment paid off. Two pictures,
 *  one time axis: a debt and an instalment do not fit one scale. */
export function LoanChart({ rows, today }: { rows: readonly LoanRow[]; today: string }) {
  const p = useMemo(() => loanPicture(rows, today), [rows, today]);
  const [over, setOver] = useState<LoanRow | null>(null);
  if (!p) return null;
  const pick = (e: React.PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    // Bars are told apart by their left edge, so the pointer is moved half a bar left.
    const x = ((e.clientX - box.left) / box.width) * 100 - p.barWidth / 2;
    let near: (typeof p.bars)[number] | undefined;
    for (const b of p.bars) if (!near || Math.abs(b.x - x) < Math.abs(near.x - x)) near = b;
    setOver(near?.row ?? null);
  };
  return (
    <figure className="min-w-0 text-[11px] text-bb-text-sec">
      <figcaption className="flex min-h-[18px] flex-wrap items-center gap-x-4 gap-y-1 pb-1">
        {over ? (
          <span className="text-bb-text">
            <Day value={over.date} /> {over.entry ? "paid" : "to pay"} {money(over.amount)} ·
            principal {money(over.principal)} · interest {money(over.interest)} · then{" "}
            {money(over.balance ?? 0)} owed
          </span>
        ) : (
          <>
            <span>Principal owed, from {money(p.maxBalance)} — dashed = still to come</span>
            {p.bars.length > 0 && (
              <span>
                Each payment: <span className="text-bb-blue">■</span> principal{" "}
                <span className="text-bb-accent">■</span> interest
              </span>
            )}
          </>
        )}
      </figcaption>
      <div onPointerMove={pick} onPointerLeave={() => setOver(null)}>
        <svg
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          className="block h-[110px] w-full border-b border-bb-border"
          role="img"
          aria-label="Principal owed over time; the table below has the figures"
        >
          <line
            x1={p.today}
            x2={p.today}
            y1={0}
            y2={100}
            stroke="var(--bb-border-mid)"
            vectorEffect="non-scaling-stroke"
          />
          {[p.recorded, p.planned].map((d, i) => (
            <path
              key={i === 0 ? "recorded" : "planned"}
              d={d}
              fill="none"
              stroke="var(--bb-text)"
              strokeWidth={2}
              strokeDasharray={i === 0 ? undefined : "4 3"}
              vectorEffect="non-scaling-stroke"
            />
          ))}
        </svg>
        {p.bars.length > 0 && (
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="mt-1 block h-[56px] w-full border-b border-bb-border"
            aria-hidden="true"
          >
            {p.bars.map((b) => (
              <g key={b.row.key} opacity={over && over !== b.row ? 0.5 : b.row.entry ? 1 : 0.75}>
                <rect
                  x={b.x}
                  y={100 - b.principal}
                  width={p.barWidth}
                  height={b.principal}
                  fill="var(--bb-blue)"
                />
                <rect
                  x={b.x}
                  y={100 - b.principal - b.interest}
                  width={p.barWidth}
                  height={b.interest}
                  fill="var(--bb-accent)"
                />
              </g>
            ))}
          </svg>
        )}
      </div>
      <div className="flex justify-between pt-0.5 text-[10px]">
        <Day value={p.first} />
        <Day value={p.last} />
      </div>
    </figure>
  );
}
