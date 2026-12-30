"use client";

/** The ratings: a letter per fifth of the group, with the figure it comes from. */

import { type Factor, type Peers, letter, ratingTone } from "./read";

const TONE = { good: "text-bb-up-soft", bad: "text-bb-down-soft", none: "text-bb-text" };

export function Letter({ score }: { score: number | null | undefined }) {
  if (score == null) return <span className="text-bb-text-sec">—</span>;
  return (
    <span title={`Better than ${Math.floor(score)}% of the group`}>
      <b className={TONE[ratingTone(score) ?? "none"]}>{letter(score)}</b>{" "}
      <span className="text-[9px] text-bb-text-sec">{Math.round(score)}</span>
    </span>
  );
}

function Rating({ factor, score }: { factor: Factor; score: number | null }) {
  return (
    <div className="min-w-0" title={factor.says}>
      <div className="truncate text-[9px] tracking-wider text-bb-text-sec">
        {factor.label.toUpperCase()}
      </div>
      <div
        className={`text-[24px] font-bold leading-tight ${score == null ? "text-bb-text-sec" : TONE[ratingTone(score) ?? "none"]}`}
      >
        {score == null ? "—" : letter(score)}
      </div>
      <div className="text-[10px] text-bb-text-sec">
        {score == null ? "too few figures" : `better than ${Math.floor(score)}%`}
      </div>
    </div>
  );
}

export function Ratings({ data }: { data: Pick<Peers, "factors" | "ratings"> }) {
  return (
    <div className="grid grid-cols-3 gap-x-4 gap-y-3 border-b border-bb-border-mid pb-3 md:grid-cols-6">
      {data.factors.map((f, i) => (
        <Rating key={f.key} factor={f} score={data.ratings[i]} />
      ))}
    </div>
  );
}
