"use client";

/** Where the company stands in its group, measure by measure: one strip each, right = better. */

import { Letter } from "./ratings";
import { type Company, type Peers, type Read, ahead, figure, place, sentence, tone } from "./read";

const TONE = { good: "text-bb-up-soft", bad: "text-bb-down-soft" };

/** Its place among the others, 0 at the left end; the tick is the middle one, the band the middle half. */
function Strip({ at, what }: { at: number; what: string }) {
  return (
    <svg className="h-3 w-full overflow-visible" role="img" aria-label={what}>
      <line x1="0" x2="100%" y1="50%" y2="50%" className="stroke-bb-border-mid" strokeWidth={2} />
      <line x1="25%" x2="75%" y1="50%" y2="50%" className="stroke-bb-text-dim" strokeWidth={2} />
      <line x1="50%" x2="50%" y1="1" y2="11" className="stroke-bb-text-sec" />
      <circle cx={`${at}%`} cy="50%" r={4} className="fill-bb-accent" />
    </svg>
  );
}

export function StandingRow({ read, own }: { read: Read; own: Company | undefined }) {
  const { measure: m, standing: s } = read;
  const at = ahead(m, s);
  const said = sentence(m, s);
  const which = tone(m, s);
  const nth = place(m, s);
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 border-b border-bb-border/60 py-1 text-[11px] md:grid-cols-[210px_72px_minmax(0,560px)_72px_230px]">
      <span className="text-bb-text-sec" title={m.says || undefined}>
        {m.label}
      </span>
      <span className="text-right font-bold">{figure(m, s.value, own)}</span>
      <span className="col-span-2 flex md:col-span-1">
        {at != null && <Strip at={at} what={`${m.label}: ${said}`} />}
      </span>
      <span
        className="hidden text-right text-bb-text-sec md:block"
        title={
          s.low != null && s.high != null && s.n > 1
            ? `The middle half: ${figure(m, s.low, own)} to ${figure(m, s.high, own)}`
            : undefined
        }
      >
        {s.n > 1 ? figure(m, s.middle, own) : "—"}
      </span>
      <span className="col-span-2 flex justify-between gap-3 md:col-span-1">
        <span className={which ? TONE[which] : ""}>
          {said || (s.value == null ? "No figure" : "Too few to compare")}
        </span>
        {nth != null && said && (
          <span className="whitespace-nowrap text-[9px] text-bb-text-sec">
            {nth} of {s.n}
          </span>
        )}
      </span>
    </div>
  );
}

export function StandingHead() {
  return (
    <div className="hidden grid-cols-[210px_72px_minmax(0,560px)_72px_230px] gap-x-4 border-b border-bb-border-mid pb-1 text-[9px] tracking-wider text-bb-text-sec md:grid">
      <span />
      <span className="text-right">IT HAS</span>
      <span className="flex justify-between">
        <span>‹ WORST</span>
        <span>BEST ›</span>
      </span>
      <span className="text-right">MIDDLE</span>
      <span>AGAINST THE OTHERS</span>
    </div>
  );
}

/** The letter its measures add up to; nothing for a dividend, which is in no rating. */
function Grade({ data, group }: { data: Peers; group: string }) {
  const at = data.factors.findIndex((f) => f.group === group);
  return at < 0 ? null : (
    <span className="text-[11px] tracking-normal">
      <Letter score={data.ratings[at]} />
    </span>
  );
}

/** Every measure that has a good end, group by group. */
export function StandingList({ data, all }: { data: Peers; all: readonly Read[] }) {
  const own = data.companies.find((c) => c.symbol === data.symbol);
  const ranked = all.filter(
    (r) => r.measure.better && (r.standing.n > 0 || r.standing.value != null)
  );
  const groups = [...new Set(ranked.map((r) => r.measure.group))];
  return (
    <div className="flex flex-col gap-4">
      <StandingHead />
      {groups.map((g) => (
        <div key={g}>
          <div className="flex items-baseline gap-3 pb-0.5 text-[9px] font-bold tracking-widest text-bb-text-sec">
            {g}
            <Grade data={data} group={g} />
          </div>
          {ranked
            .filter((r) => r.measure.group === g)
            .map((r) => (
              <StandingRow key={r.measure.key} read={r} own={own} />
            ))}
        </div>
      ))}
    </div>
  );
}
