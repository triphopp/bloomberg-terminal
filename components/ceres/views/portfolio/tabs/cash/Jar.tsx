"use client";
import { useId } from "react";
import { type Layer, type Reserve, jarLayers, percentFull } from "../../reserve-view";
import { money } from "./form";

// By the order the places were first used, so a place keeps its colour. Cash is always first.
const FILL = ["fill-bb-up-soft", "fill-bb-blue", "fill-bb-accent", "fill-bb-text-sec"];
const [TOP, BOTTOM, GAP] = [32, 190, 2];

/** The reserve as a jar with a slot in its lid: straight sides, so height is money. Full = what
 *  the payments need. Each place the money is kept in is a layer, named beside it. */
export function Jar({ r, trial }: { r: Reserve; trial: boolean }) {
  const clip = useId();
  const layers = jarLayers(r);
  const full = Math.max(r.needed, r.set_aside);
  const tall = (amount: number) => (full > 0 ? (amount / full) * (BOTTOM - TOP) : 0);
  let below = 0;
  const stacked = layers.map((l) => {
    const y = BOTTOM - tall(below + l.amount);
    below += l.amount;
    return { ...l, y, height: tall(l.amount) };
  });
  const percent = percentFull(r);
  const rows: (Omit<Layer, "colour"> & { colour: number | null })[] = [...layers].reverse();
  if (r.missing > 0)
    rows.unshift({ id: "missing", name: "Still short", amount: r.missing, colour: null });
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
      <svg
        viewBox="0 0 160 200"
        className="h-[180px] w-[144px] shrink-0"
        role="img"
        aria-label={`The reserve${percent == null ? "" : ` is ${percent}% full`}: ${rows.map((l) => `${l.name} ${money(l.amount)}`).join(", ") || "empty"}`}
      >
        <defs>
          <clipPath id={clip}>
            <rect x="12" y={TOP} width="136" height={BOTTOM - TOP} rx="16" />
          </clipPath>
        </defs>
        <rect x="12" y={TOP} width="136" height={BOTTOM - TOP} rx="16" className="fill-bb-hover" />
        <g clipPath={`url(#${clip})`}>
          {stacked.map((l, i) => (
            <rect
              key={l.id}
              x="12"
              width="136"
              y={l.y + (i < stacked.length - 1 ? GAP : 0)}
              height={Math.max(l.height - (i < stacked.length - 1 ? GAP : 0), 1)}
              className={`${FILL[l.colour]} opacity-80 transition-all duration-500 motion-reduce:transition-none`}
            >
              <title>{`${l.name}: ${money(l.amount)}`}</title>
            </rect>
          ))}
        </g>
        <rect
          x="12"
          y={TOP}
          width="136"
          height={BOTTOM - TOP}
          rx="16"
          strokeWidth="2"
          className="fill-none stroke-bb-text-sec"
        />
        {r.set_aside > r.needed && r.needed > 0 && (
          <line
            x1="12"
            x2="148"
            y1={BOTTOM - tall(r.needed)}
            y2={BOTTOM - tall(r.needed)}
            strokeWidth="2"
            strokeDasharray="5 4"
            className="stroke-bb-text"
          >
            <title>{`Needed: ${money(r.needed)}`}</title>
          </line>
        )}
        <rect x="26" y="14" width="108" height="16" rx="4" className="fill-bb-text-dim" />
        <rect x="60" y="20" width="40" height="4" rx="2" className="fill-bb-bg" />
      </svg>
      <div className="min-w-[150px] text-[11px]">
        <div className="mb-1.5 text-bb-text-sec">
          {trial
            ? "Once saved"
            : percent == null
              ? "Nothing is needed"
              : `${percent}% of what is needed`}
          {trial && percent != null && ` · ${percent}% of what is needed`}
        </div>
        <dl className="grid grid-cols-[auto_auto_auto] items-center justify-start gap-x-2.5 gap-y-1.5">
          {rows.map((l) => (
            <div key={l.id} className="contents">
              <svg aria-hidden="true" viewBox="0 0 10 10" className="h-2.5 w-2.5">
                {l.colour == null ? (
                  <rect
                    x="1"
                    y="1"
                    width="8"
                    height="8"
                    strokeDasharray="2 1.5"
                    className="fill-none stroke-bb-text-sec"
                  />
                ) : (
                  <rect width="10" height="10" rx="2" className={`${FILL[l.colour]} opacity-80`} />
                )}
              </svg>
              <dt className="text-bb-text-sec">{l.name}</dt>
              <dd className="text-right font-mono text-bb-text">{money(l.amount)}</dd>
            </div>
          ))}
        </dl>
        {rows.length === 0 && <span className="text-bb-text-sec">Empty</span>}
      </div>
    </div>
  );
}
