"use client";

/**
 * Who is compared, and why: what each company says it does, the words it shares with the one on
 * screen, Yahoo's label. The user takes one out or puts one in; places and ratings follow.
 */

import { useState } from "react";
import { displaySymbol } from "../../../lib/symbol-display";
import { type Company, type Peers, type Tone, likeness } from "./read";
import { AddCompany } from "./side-by-side";
import type { Edit } from "./use-peers";

const FIRST = 40;
const LIKE: Record<string, { say: string; tone: Tone }> = {
  close: { say: "Close", tone: "good" },
  part: { say: "In part", tone: null },
  loose: { say: "Loosely", tone: "bad" },
};
const TONE = { good: "text-bb-up-soft", bad: "text-bb-down-soft" };

export function Members({
  data,
  edit,
  onEdit,
  onOpen,
}: {
  data: Peers;
  edit: Edit;
  /** Only the group of the same business is the user's to change. */
  onEdit: (next: Edit | null) => void;
  onOpen: (symbol: string) => void;
}) {
  const [whole, setWhole] = useState(false);
  const own = data.companies.find((c) => c.symbol === data.symbol);
  const words = data.scope === "business";
  const others = data.companies
    .filter((c) => c.symbol !== data.symbol)
    .sort((a, b) => (words ? (b.alike ?? -1) - (a.alike ?? -1) : 0));
  const count = (kind: string) => others.filter((c) => likeness(c, own) === kind).length;
  const changed = edit.add.length + edit.drop.length > 0;
  const shown = whole ? others : others.slice(0, FIRST);
  const take = (s: string) =>
    onEdit({
      add: edit.add.filter((x) => x !== s),
      drop: edit.add.includes(s) ? edit.drop : [...edit.drop, s],
    });
  const put = (s: string) => {
    if (s === data.symbol || data.companies.some((c) => c.symbol === s)) return;
    const was = edit.drop.includes(s);
    onEdit({
      add: was ? edit.add : [...edit.add, s],
      drop: edit.drop.filter((x) => x !== s),
    });
  };

  return (
    <div className="flex flex-col gap-3 text-[11px]">
      <p className="max-w-[900px] text-bb-text-sec">
        <b className="text-bb-text">{displaySymbol({ symbol: data.symbol })}</b>{" "}
        {own?.about ?? "Its description has not been read yet."}
      </p>
      {words ? (
        <p className="text-bb-text-sec">
          Matched by what each company says it does. Close = its words and its label both agree:{" "}
          <b className="text-bb-text">{count("close")}</b> close ·{" "}
          <b className="text-bb-text">{count("part")}</b> in part ·{" "}
          <b className="text-bb-text">{count("loose")}</b> loosely.
          {count("close") === 0 &&
            data.group.unread === 0 &&
            " None is close, so read the ratings with care and take out what does not belong."}
        </p>
      ) : (
        <p className="text-bb-text-sec">
          Grouped by the label of {data.group.by === "SET" ? "the SET" : "Yahoo"} alone: companies
          under one label can do different things. SAME BUSINESS matches them by what they do.
        </p>
      )}
      {words && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-[10px] text-bb-text-sec">
          <AddCompany onAdd={put} />
          {edit.drop.length > 0 && (
            <span className="flex flex-wrap items-center gap-x-3">
              Taken out:
              {edit.drop.map((s) => (
                <button key={s} type="button" className="text-bb-text" onClick={() => put(s)}>
                  + {displaySymbol({ symbol: s })}
                </button>
              ))}
            </span>
          )}
          {changed && (
            <button type="button" className="ml-auto" onClick={() => onEdit(null)}>
              RESET
            </button>
          )}
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="border-b border-bb-border-mid text-[9px] tracking-wider text-bb-text-sec">
              <th className="py-1 font-normal">{others.length} COMPANIES</th>
              {words && <th className="py-1 pl-4 font-normal">ALIKE</th>}
              {words && <th className="py-1 pl-4 font-normal">BOTH SAY</th>}
              <th className="hidden py-1 pl-4 font-normal md:table-cell">WHAT IT DOES</th>
              <th className="hidden py-1 pl-4 font-normal lg:table-cell">YAHOO'S LABEL</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((c) => (
              <Line
                key={c.symbol}
                c={c}
                words={words}
                added={edit.add.includes(c.symbol)}
                own={own}
                onOpen={() => onOpen(c.symbol)}
                onTake={words ? () => take(c.symbol) : undefined}
              />
            ))}
          </tbody>
        </table>
      </div>
      {others.length > FIRST && (
        <button
          type="button"
          aria-expanded={whole}
          onClick={() => setWhole((v) => !v)}
          className="self-start text-[10px] text-bb-accent"
        >
          {whole ? `FIRST ${FIRST} ONLY` : `ALL ${others.length} ›`}
        </button>
      )}
    </div>
  );
}

function Line({
  c,
  words,
  added,
  own,
  onOpen,
  onTake,
}: {
  c: Company;
  words: boolean;
  added: boolean;
  own: Company | undefined;
  onOpen: () => void;
  onTake?: () => void;
}) {
  const kind = likeness(c, own);
  const like = kind && LIKE[kind];
  return (
    <tr className="border-b border-bb-border/60 align-top">
      <td className="max-w-[190px] py-1.5">
        <button type="button" onClick={onOpen} title={`Open ${c.name}`} className="font-bold">
          {displaySymbol(c)}
        </button>
        <span className="block truncate text-[10px] text-bb-text-sec">{c.name}</span>
      </td>
      {words && (
        <td className="whitespace-nowrap py-1.5 pl-4">
          {like ? (
            <span className={like.tone ? TONE[like.tone] : ""}>{like.say}</span>
          ) : (
            <span className="text-bb-text-sec">{added ? "Added by you" : "Not read yet"}</span>
          )}
        </td>
      )}
      {words && <td className="min-w-[130px] py-1.5 pl-4">{c.shared.slice(0, 3).join(" · ")}</td>}
      <td className="hidden max-w-[520px] py-1.5 pl-4 text-[10px] text-bb-text-sec md:table-cell">
        {c.about ?? "—"}
      </td>
      <td
        className={`hidden py-1.5 pl-4 text-[10px] lg:table-cell ${c.industry === own?.industry ? "text-bb-text-sec" : "text-bb-text"}`}
      >
        {c.industry}
      </td>
      <td className="py-1.5 pl-3 text-right">
        {onTake && (
          <button
            type="button"
            onClick={onTake}
            aria-label={`Take ${c.symbol} out of the group`}
            title="Take it out of the group"
            className="text-bb-text-sec"
          >
            ✕
          </button>
        )}
      </td>
    </tr>
  );
}
