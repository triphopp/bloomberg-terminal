import { dayParts } from "../../cash-days";

/** A month's number at the lower right of its name. Not read out: the name says it. */
function MonthNumber({ n }: { n: number }) {
  return (
    <span aria-hidden="true">
      <sub className="ml-px text-[8px] font-normal text-bb-text-sec">{n}</sub>
    </span>
  );
}

/** "4 Feb₂ 2027" */
export function Day({ value }: { value: string }) {
  const p = dayParts(value);
  if (!p) return <>{value || "—"}</>;
  return (
    <span className="whitespace-nowrap">
      {p.day} {p.short}
      <MonthNumber n={p.number} /> {p.year}
    </span>
  );
}

/** "February₂ 2027" */
export function MonthTitle({ month }: { month: string }) {
  const p = dayParts(month);
  if (!p) return <>No date</>;
  return (
    <span className="whitespace-nowrap">
      {p.name}
      <MonthNumber n={p.number} /> {p.year}
    </span>
  );
}
