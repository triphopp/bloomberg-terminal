"use client";

/**
 * COMPARE — the company against others: its ratings and where it stands among companies of the same
 * business, its industry or its whole sector; who those are and why; side by side with the ones the
 * user picks; and all of them in one table. A rating is a place in the group, nothing to buy or sell.
 */

import { atom, useAtom } from "jotai";
import { useState } from "react";
import { Card } from "../../portfolio/ui/Section";
import { Choices, PICTURE_AND_FIGURES, Part, type TabProps } from "../pieces";
import { AllCompanies } from "./all-companies";
import { PeerMap } from "./map";
import { Members } from "./members";
import { Ratings } from "./ratings";
import { type Peers, QUESTIONS, type Read, figure, reads, standsOut } from "./read";
import { SideBySide } from "./side-by-side";
import { StandingList } from "./standing";
import { MOST, type Scope, useGroup, usePicked } from "./use-peers";

type View = "standing" | "who" | "beside" | "all";
// Kept while the page is open, so a company opened from the table is seen the same way.
const viewAtom = atom<View>("standing");
const axesAtom = atom<{ x: string; y: string | null }>({ x: "revenueGrowth", y: null });

const VIEWS = [
  ["STANDING", "standing"],
  ["WHO IS COMPARED", "who"],
  ["SIDE BY SIDE", "beside"],
  ["ALL COMPANIES", "all"],
] as const;

export function CompareTab({ symbol, colors, onOpen }: TabProps & { onOpen: (s: string) => void }) {
  const { query, scope, setScope, edit, setEdit } = useGroup(symbol);
  const [view, setView] = useAtom(viewAtom);
  const [picked, setPicked] = usePicked(symbol);
  return (
    <Part
      what="The companies to compare with"
      query={query}
      empty={{ when: () => false, say: "Yahoo files this company under no industry" }}
    >
      {(data) => {
        const peers = picked ?? data.nearest.slice(0, 4);
        const add = (s: string) => {
          if (s !== symbol && !peers.includes(s) && peers.length < MOST) setPicked([...peers, s]);
        };
        return (
          <Card
            colors={colors}
            title="COMPARE"
            tabs={<Choices tabs options={VIEWS} value={view} onChange={setView} />}
            right={<Group data={data} scope={scope} onScope={setScope} />}
            note={<Method data={data} />}
          >
            {view === "standing" && <Standing data={data} peers={peers} onOpen={onOpen} />}
            {view === "who" && <Members data={data} edit={edit} onEdit={setEdit} onOpen={onOpen} />}
            {view === "beside" && (
              <SideBySide
                data={data}
                peers={peers}
                chosen={picked != null}
                onAdd={add}
                onRemove={(s) => setPicked(peers.filter((p) => p !== s))}
                onReset={() => setPicked(null)}
                onOpen={onOpen}
              />
            )}
            {view === "all" && (
              <AllCompanies data={data} peers={peers} onAdd={add} onOpen={onOpen} />
            )}
          </Card>
        );
      }}
    </Part>
  );
}

function Group({
  data,
  scope,
  onScope,
}: {
  data: Peers;
  scope: Scope;
  onScope: (s: Scope) => void;
}) {
  const { group, scopes } = data;
  const options = [
    [scopes.business.toUpperCase(), "business"],
    [scopes.industry.toUpperCase(), "industry"],
    ...(scopes.sector ? [[scopes.sector.toUpperCase(), "sector"] as const] : []),
  ] as const;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px]">
      <Choices
        options={options}
        value={scope === "sector" && !scopes.sector ? "industry" : scope}
        onChange={onScope}
      />
      <span className="text-bb-text-sec">
        {data.scope !== scope && "reading… "}
        {group.companies} companies {data.scope !== "business" && group.where}
        {group.floor != null && `, $${group.floor / 1e6}M and up`}
      </span>
      {group.unread > 0 && (
        <span className="text-bb-accent" title="The group can still change until all are read">
          {group.resting
            ? `Yahoo refuses more descriptions for now: ${group.unread} unread`
            : `reading what ${group.unread} more companies do…`}
        </span>
      )}
      {group.stale && (
        <span className="text-bb-down-soft">Yahoo does not answer: the last list is shown</span>
      )}
    </div>
  );
}

function Method({ data }: { data: Peers }) {
  const { group } = data;
  return (
    <>
      Who is compared:{" "}
      {group.by === "words"
        ? `the companies whose own description is the most like this one's, ${group.where}. The more telling words two of them share the nearer they are; the same Yahoo label counts a little for it, a very different size against it. Tried on known rivals: among the first 12 it found 106 of 141 for 35 US companies and 26 of 31 for 13 Thai ones, so look at WHO IS COMPARED and take out what does not belong`
        : group.by === "SET"
          ? `the SET's own classification (${group.as_of}), every listed company of it`
          : "Yahoo's industry and sector, a company once (its largest share class), closed-end funds and blank-cheque companies left out"}
      . Figures: Yahoo, the last twelve months, read at{" "}
      {new Date(data.read_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}.
      The middle = half of the companies are above, half below; “than 80%” counts the companies that
      have the figure. Left out: multiples of a loss, growth from or into a loss, returns on
      negative equity. Ratings: in every measure of a factor the company gets its place in the group
      (0 to 100), the average of those is placed again, and the overall is the same over the five
      factors, equal weights. A = better than 80% of the group, B 60, C 40, D 20, F below. A loss
      counts as the worst P/E. A dividend is in none. A letter changes with the group, and it was
      not tested against what shares did afterwards: it sums up last year’s figures and today’s
      price, nothing about what comes next.
    </>
  );
}

const Y_FIRST = ["forwardPe", "pe", "pb", "ps"];

function Standing({
  data,
  peers,
  onOpen,
}: {
  data: Peers;
  peers: readonly string[];
  onOpen: (s: string) => void;
}) {
  const [axes, setAxes] = useAtom(axesAtom);
  const all = reads(data);
  const at = (key: string) => data.measures.findIndex((m) => m.key === key);
  // The first multiple this company has: one that makes a loss has no P/E and would not be on the map.
  const y =
    axes.y ??
    Y_FIRST.find((k) => data.standing[at(k)]?.value != null) ??
    Y_FIRST[Y_FIRST.length - 1];
  const own = data.companies.find((c) => c.symbol === data.symbol);
  const usable = all.filter((r) => r.standing.n > 1 || r.measure.key === "marketCap");
  // A question can be put when this company has a figure for both its axes.
  const questions = QUESTIONS.flatMap((q) => {
    const up = q.y.find((k) => data.standing[at(k)]?.value != null);
    return up && data.standing[at(q.x)]?.value != null ? [{ ask: q.ask, x: q.x, y: up }] : [];
  });
  return (
    <div className="flex flex-col gap-7">
      <Ratings data={data} />
      <div className={PICTURE_AND_FIGURES}>
        <div className="min-w-0">
          <div className="flex flex-wrap gap-x-5 gap-y-1 pb-1 text-[11px]">
            {questions.map((q) => {
              const on = q.x === axes.x && q.y === y;
              return (
                <button
                  key={q.ask}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setAxes({ x: q.x, y: q.y })}
                  className={on ? "font-bold text-bb-accent" : "text-bb-text-sec"}
                >
                  {q.ask}
                </button>
              );
            })}
          </div>
          <div className="flex flex-wrap gap-x-6 gap-y-1 pb-3 text-[10px] text-bb-text-sec">
            <Axis
              label="UP"
              options={usable}
              value={y}
              onChange={(v) => setAxes({ ...axes, y: v })}
            />
            <Axis
              label="ACROSS"
              options={usable}
              value={axes.x}
              onChange={(v) => setAxes({ ...axes, x: v })}
            />
          </div>
          <PeerMap data={data} x={at(axes.x)} y={at(y)} picked={peers} onOpen={onOpen} />
          {(own?.values[at(axes.x)] == null || own?.values[at(y)] == null) && (
            <p className="text-[10px] text-bb-text-sec">
              {data.symbol} is not on it: one of the two figures is missing or has no meaning (a
              loss).
            </p>
          )}
        </div>
        <div className="flex flex-col gap-5">
          <StandsOut which="good" all={all} data={data} />
          <StandsOut which="bad" all={all} data={data} />
        </div>
      </div>
      <StandingList data={data} all={all} />
    </div>
  );
}

function Axis({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: readonly Read[];
  value: string;
  onChange: (key: string) => void;
}) {
  const groups = [...new Set(options.map((o) => o.measure.group))];
  return (
    <label className="flex items-center gap-2">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="bg-transparent text-[10px] text-bb-text outline-none"
      >
        {groups.map((g) => (
          <optgroup key={g} label={g}>
            {options
              .filter((o) => o.measure.group === g)
              .map((o) => (
                <option key={o.measure.key} value={o.measure.key}>
                  {o.measure.label}
                </option>
              ))}
          </optgroup>
        ))}
      </select>
    </label>
  );
}

const SHOWN = 6;

function StandsOut({
  which,
  all,
  data,
}: {
  which: "good" | "bad";
  all: readonly Read[];
  data: Peers;
}) {
  const found = standsOut(all, which);
  const own = data.companies.find((c) => c.symbol === data.symbol);
  const good = which === "good";
  return (
    <div>
      <div className="flex justify-between border-b border-bb-border-mid pb-1 text-[9px] tracking-wider text-bb-text-sec">
        <span className={`font-bold ${good ? "text-bb-up-soft" : "text-bb-down-soft"}`}>
          IN THE {good ? "BEST" : "WORST"} QUARTER · {found.length}
        </span>
        <span>MIDDLE</span>
      </div>
      {found.slice(0, SHOWN).map(({ measure: m, standing: s }) => (
        <div key={m.key} className="flex items-baseline gap-3 py-[3px] text-[11px]">
          <span className="min-w-0 flex-1 truncate text-bb-text-sec">{m.label}</span>
          <b>{figure(m, s.value, own)}</b>
          <span className="w-14 text-right text-[10px] text-bb-text-sec">
            {figure(m, s.middle, own)}
          </span>
        </div>
      ))}
      {found.length > SHOWN && (
        <div className="py-[3px] text-[9px] text-bb-text-sec">
          and {found.length - SHOWN} more in the list below
        </div>
      )}
      {!found.length && (
        <div className="py-[3px] text-[11px] text-bb-text-sec">
          {data.group.companies < 5 ? "Too few companies for quarters" : "Nothing"}
        </div>
      )}
    </div>
  );
}
