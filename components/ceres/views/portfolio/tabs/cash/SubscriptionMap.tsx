"use client";
import { useEffect, useRef, useState } from "react";
import { squarify } from "../../../../lib/treemap";
import { dayText } from "../../cash-days";
import { SOON, type Subscription, inDays } from "./SubscriptionForm";
import { money } from "./form";

const HEIGHT = 240;
/** Between tiles, px. */
const GAP = 2;

/** What a tile's area stands for: the cost per month of a running one, all that
 *  was paid for one that ended or was paid once. 0 = nothing to draw (not started
 *  yet, or its term is over and it waits to be renewed). */
export const sizeOf = (s: Subscription) =>
  s.status === "active" ? s.per_month_thb : s.renew_on ? 0 : s.paid_thb;

function whenText(s: Subscription): string {
  if (s.status === "paid") return `Paid ${dayText(s.start_date)}`;
  if (s.next_date) return `Charged ${inDays(s.days_left ?? 0)}`;
  if (s.renew_on) return `Renew ${inDays(s.days_left ?? 0)}`;
  return s.usable_until ? `Until ${dayText(s.usable_until)}` : "";
}

/** The investing costs as a treemap: the bigger the tile, the more it costs. */
export function SubscriptionMap({
  items,
  monthly,
  selected,
  onSelect,
}: {
  items: readonly Subscription[];
  /** Running subscriptions, sized per month; else sized by what was paid. */
  monthly: boolean;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const tiles = items.filter((s) => sizeOf(s) > 0).sort((a, b) => sizeOf(b) - sizeOf(a));
  if (tiles.length === 0) return null;
  const total = tiles.reduce((sum, s) => sum + sizeOf(s), 0);
  const rects = squarify(tiles.map(sizeOf), { x: 0, y: 0, w: width, h: HEIGHT });
  const soon = (s: Subscription) => s.days_left != null && s.days_left <= SOON;

  return (
    <div className="pb-3">
      <div ref={ref} className="relative h-[240px] w-full">
        {width > 0 &&
          tiles.map((s, i) => {
            const r = rects[i];
            const w = Math.max(1, r.w - GAP);
            const h = Math.max(1, r.h - GAP);
            const share = `${((sizeOf(s) / total) * 100).toFixed(1)}%`;
            const cost = `${money(sizeOf(s))}${monthly ? " / month" : ""}`;
            // The longest form of the cost that fits: 12 px mono is 7.3 px a letter, padding 16.
            const costShown = [cost, money(sizeOf(s))].find((t) => t.length * 7.3 + 16 <= w);
            const place = { left: r.x, top: r.y, width: w, height: h };
            const all = [s.name, cost, share, whenText(s)].filter(Boolean).join(" · ");
            return (
              <button
                key={s.id}
                type="button"
                data-frame
                aria-pressed={selected === s.id}
                aria-label={all}
                title={all}
                onClick={() => onSelect(s.id)}
                style={place}
                className={`absolute flex flex-col items-start justify-start overflow-hidden rounded-sm p-2 text-left text-bb-text hover:brightness-125 ${
                  soon(s)
                    ? "bg-[color-mix(in_srgb,var(--bb-warn)_38%,var(--bb-bg))]"
                    : "bg-[color-mix(in_srgb,var(--bb-blue)_30%,var(--bb-bg))]"
                } ${selected === s.id ? "outline outline-2 -outline-offset-2 outline-bb-text" : ""}`}
              >
                {w >= 60 && h >= 30 && (
                  <span className="w-full truncate text-[12px] font-bold">{s.name}</span>
                )}
                {costShown && h >= 50 && <span className="font-mono text-[12px]">{costShown}</span>}
                {costShown && h >= 68 && <span className="text-[11px]">{share}</span>}
                {w >= 120 && h >= 86 && <span className="text-[11px]">{whenText(s)}</span>}
              </button>
            );
          })}
      </div>
      <p className="pt-1.5 text-[11px] text-bb-text-sec">
        {monthly ? "Bigger tile = costs more per month" : "Bigger tile = more paid in total"}
        {tiles.some(soon) && ` · Orange = charged or up for renewal within ${SOON} days`} · Press a
        tile to see it, edit it or {monthly ? "cancel it" : "delete it"}
      </p>
    </div>
  );
}
