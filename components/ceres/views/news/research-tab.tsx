"use client";

import type { components } from "@/lib/api-types.gen";
import { ExternalLink, RefreshCw } from "lucide-react";
import { type ReactNode, useState } from "react";
import { errorText } from "../../lib/api";
import { timeAgo } from "./helpers";
import {
  CASH_BANDS,
  byGroup,
  cashBand,
  cashMove,
  fmtChange,
  fmtSurvey,
  pressStatus,
  pressWord,
  surveyDay,
} from "./research";
import { useResearch } from "./useNewsQueries";

type Schemas = components["schemas"];

const FIRST_HEADLINES = 8;

function Head({ title, meta, url }: { title: string; meta: ReactNode; url?: string }) {
  return (
    <div className="pb-1 mb-2 border-b border-bb-border">
      <h2 className="text-[11px] font-bold tracking-wider text-bb-accent">
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer" className="hover:underline">
            {title}
            <ExternalLink className="inline h-2.5 w-2.5 ml-1 opacity-60" />
          </a>
        ) : (
          title
        )}
      </h2>
      <div className="text-[10px] leading-snug text-bb-text-sec">{meta}</div>
    </div>
  );
}

/** Nothing held yet: still reading, or the source failed. */
function Missing({ pending, error }: { pending: boolean; error: string | null }) {
  return (
    <p className="text-[10px] py-2 text-bb-text-sec">
      {pending ? "Reading the source…" : error ? `Source did not answer (${error})` : "No data"}
    </p>
  );
}

/** An old copy is on screen because the last pull failed — say so. */
function Stale({ error, pulled }: { error: string | null; pulled: string | null }) {
  if (!error || !pulled) return null;
  return (
    <span className="text-bb-accent">
      {" "}
      · last pull failed, showing {surveyDay(pulled)} ({error})
    </span>
  );
}

function SpfTable({ table }: { table: Schemas["SpfTable"] }) {
  return (
    <div className="mb-4 overflow-x-auto">
      <h3 className="text-[10px] font-bold mb-1">{table.title}</h3>
      <table className="w-full text-[10px] tabular-nums">
        <thead>
          <tr className="text-bb-text-sec">
            <th />
            {table.columns.map((c) => (
              <th key={c} className="font-normal text-right pl-3 pb-1 align-bottom">
                {table.columns.length > 1 ? c : "New"}
              </th>
            ))}
          </tr>
        </thead>
        {byGroup(table.rows).map((g) => (
          <tbody key={g.group}>
            <tr>
              <th
                colSpan={table.columns.length + 1}
                className="text-left font-normal pt-1 text-bb-text-sec"
              >
                {g.group}
              </th>
            </tr>
            {g.rows.map((r) => (
              <tr key={r.label} className="hover:bg-bb-hover">
                <th className="text-left font-normal whitespace-nowrap">{r.label}</th>
                {r.values.map((v, i) => {
                  const change = fmtChange(v.new, v.prev);
                  return (
                    <td
                      key={table.columns[i]}
                      className="text-right pl-3 whitespace-nowrap"
                      title={`Previous survey ${fmtSurvey(v.prev)}`}
                    >
                      {change && <span className="text-bb-accent mr-1.5">{change}</span>}
                      <span className="font-bold">{fmtSurvey(v.new)}</span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}

function SpfSection({ part, pending }: { part: Schemas["SpfPart"]; pending: boolean }) {
  const s = part.survey;
  return (
    <section>
      <Head
        title="SURVEY OF PROFESSIONAL FORECASTERS"
        url={s?.url}
        meta={
          <>
            Philadelphia Fed, quarterly
            {s && ` · ${s.period}, released ${surveyDay(s.released)} · change vs the survey before`}
            <Stale error={part.error} pulled={part.pulled} />
          </>
        }
      />
      {s ? (
        <>
          <ul className="mb-3 text-[10px] leading-relaxed">
            {s.headlines.map((h) => (
              <li key={h}>· {h}</li>
            ))}
          </ul>
          {s.tables.map((t) => (
            <SpfTable key={t.title} table={t} />
          ))}
        </>
      ) : (
        <Missing pending={pending} error={part.error} />
      )}
    </section>
  );
}

function SmeGroup({ group }: { group: Schemas["SmeGroup"] }) {
  return (
    <div className="mb-4 break-inside-avoid">
      <table className="w-full text-[10px] tabular-nums">
        <caption className="text-left text-[10px] font-bold mb-1">{group.title} (%)</caption>
        <thead>
          <tr className="text-bb-text-sec">
            <th />
            <th className="font-normal text-right pl-2">Change</th>
            <th className="font-normal text-right pl-2">Median</th>
            <th className="font-normal text-right pl-2">Middle half</th>
          </tr>
        </thead>
        <tbody>
          {group.rows.map((r) => (
            <tr
              key={r.label}
              className="hover:bg-bb-hover"
              title={`Previous survey ${fmtSurvey(r.prev)} · ${r.n ?? "—"} answers`}
            >
              <th className="text-left font-normal">{r.label}</th>
              <td className="text-right pl-2 text-bb-accent">{fmtChange(r.median, r.prev)}</td>
              <td className="text-right pl-2 font-bold">{fmtSurvey(r.median)}</td>
              <td className="text-right pl-2 whitespace-nowrap text-bb-text-sec">
                {r.p25 === null || r.p75 === null
                  ? "—"
                  : `${fmtSurvey(r.p25)} – ${fmtSurvey(r.p75)}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SmeSection({ part, pending }: { part: Schemas["SmePart"]; pending: boolean }) {
  const s = part.survey;
  return (
    <section>
      <Head
        title="SURVEY OF MARKET EXPECTATIONS"
        url={s?.url}
        meta={
          <>
            New York Fed, dealers and investors, before each FOMC
            {s && ` · ${s.period}, asked from ${surveyDay(s.released)}`}
            {s?.prev_period && ` · change vs ${s.prev_period}`}
            <Stale error={part.error} pulled={part.pulled} />
          </>
        }
      />
      {s ? (
        <div className="gap-6 2xl:columns-2">
          {s.groups.map((g) => (
            <SmeGroup key={g.title} group={g} />
          ))}
        </div>
      ) : (
        <Missing pending={pending} error={part.error} />
      )}
    </section>
  );
}

function NewsSection({ source, pending }: { source: Schemas["ResearchNews"]; pending: boolean }) {
  const [all, setAll] = useState(false);
  const items = all ? source.items : source.items.slice(0, FIRST_HEADLINES);
  return (
    <section className="mb-5">
      <Head
        title={source.label.toUpperCase()}
        meta={
          <>
            {source.note}
            <Stale error={source.error} pulled={source.pulled} />
          </>
        }
      />
      {source.pulled === null ? (
        <Missing pending={pending} error={source.error} />
      ) : source.items.length === 0 ? (
        <p className="text-[10px] py-2 text-bb-text-sec">No recent story about it</p>
      ) : (
        <ul>
          {items.map((a) => (
            <li key={a.url}>
              <a
                href={a.url}
                target="_blank"
                rel="noopener noreferrer"
                className="group flex items-baseline gap-2 py-1 text-[10px] leading-snug hover:bg-bb-hover"
              >
                <span className="shrink-0 w-7 text-right text-bb-text-sec">
                  {timeAgo(a.published_at)}
                </span>
                <span className="flex-1 group-hover:underline">{a.title}</span>
                <span className="shrink-0 max-w-28 truncate text-bb-text-sec">{a.outlet}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
      {source.items.length > FIRST_HEADLINES && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((v) => !v)}
          className="mt-1 text-[10px] text-bb-accent hover:underline"
        >
          {all ? "Show fewer" : `Show all ${source.items.length}`}
        </button>
      )}
    </section>
  );
}

const PRESS: Record<Schemas["PressFigure"]["id"], { name: string; gloss: string; unit: string }> = {
  cash: {
    name: "Fund manager cash",
    gloss: "share of their money fund managers keep in cash",
    unit: "%",
  },
  bull_bear: { name: "Bull & Bear", gloss: "0 = fear, 10 = greed", unit: "" },
};

/** How to read the cash level: the move since last time, then BofA's three bands with ours lit. */
function CashScale({ value, prev }: { value: number; prev: number | null }) {
  const now = cashBand(value);
  const move = cashMove(value, prev);
  return (
    <div className="col-span-3 mt-1.5 leading-snug text-bb-text-sec">
      {move && <div className="mb-1">{move}</div>}
      {CASH_BANDS.map((b, i) => (
        <div
          key={b.word}
          aria-current={i === now ? "true" : undefined}
          className={`grid grid-cols-[72px_48px_minmax(0,1fr)] gap-x-2 border-l-2 py-0.5 pl-2 ${
            i === now ? "border-bb-accent text-bb-text" : "border-transparent"
          }`}
        >
          <span className="tabular-nums">{b.range}</span>
          <span className={i === now ? "font-bold" : ""}>{b.word}</span>
          <span>{b.means}</span>
        </div>
      ))}
    </div>
  );
}

function PressRow({ row }: { row: Schemas["PressFigure"] }) {
  const { name, gloss, unit } = PRESS[row.id];
  const firm = row.value !== null && !row.old;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_56px_minmax(0,1.1fr)] items-baseline gap-x-3 py-2 text-[10px]">
      <div>
        <div className="font-bold">{name}</div>
        <div className="leading-snug text-bb-text-sec">{gloss}</div>
      </div>
      <div
        className={`text-right text-[17px] font-bold leading-none tabular-nums ${firm ? "" : "text-bb-text-sec"}`}
      >
        {row.value === null ? "—" : `${fmtSurvey(row.value)}${unit}`}
      </div>
      <div className="min-w-0">
        {row.value !== null && (
          <div>
            <b>{pressWord(row.id, row.value)}</b>
            {row.prev !== null && ` · was ${fmtSurvey(row.prev)}${unit}`}
          </div>
        )}
        <div className={row.old || row.value === null ? "text-bb-accent" : "text-bb-text-sec"}>
          {pressStatus(row)}
        </div>
        {row.reports.length > 0 && (
          <div className="flex flex-wrap gap-x-2 text-bb-text-sec">
            {row.reports.map((r) => (
              <a
                key={r.url}
                href={r.url}
                target="_blank"
                rel="noopener noreferrer"
                title={`${r.title} · ${surveyDay(r.day)}`}
                className="hover:underline"
              >
                {r.outlet}
                {row.value === null && ` ${fmtSurvey(r.value)}${unit}`}
                <ExternalLink className="ml-0.5 inline h-2 w-2 opacity-60" />
              </a>
            ))}
          </div>
        )}
      </div>
      {row.id === "cash" && row.value !== null && <CashScale value={row.value} prev={row.prev} />}
    </div>
  );
}

/** Two BofA figures as news stories printed them, never as BofA's own. */
function PressSection({ part, pending }: { part: Schemas["PressFigures"]; pending: boolean }) {
  const [note, setNote] = useState(false);
  return (
    <section className="mb-5">
      <Head
        title="BOFA INVESTOR MOOD"
        meta={
          <>
            figures as reported by the press{" "}
            <button
              type="button"
              aria-expanded={note}
              onClick={() => setNote((v) => !v)}
              title="Where these come from"
              className={note ? "text-bb-accent" : ""}
            >
              ⓘ
            </button>
            <Stale error={part.error} pulled={part.pulled} />
          </>
        }
      />
      {part.pulled === null ? (
        <Missing pending={pending} error={part.error} />
      ) : (
        part.rows.map((r) => <PressRow key={r.id} row={r} />)
      )}
      {note && (
        <p className="pt-1 text-[10px] leading-relaxed text-bb-text-sec">
          BofA sells both to its clients, so each figure is read out of news stories and can be
          wrong or late. Only stories from the days a figure comes out are counted. Bull & Bear is
          shown when two outlets print the same number; in many weeks they do not. The 4% and 5%
          cash lines are BofA's own Cash Rule, which it reads backwards: 4% or less it calls a sell
          signal, 5% or more a buy signal. BofA has moved them (in 2017 they were 3.5% and 4.5%),
          and cash can stay low for months. Bull & Bear: BofA reads over 8 as too much greed and
          under 2 as too much fear; between them it says nothing. Context, not a signal.
        </p>
      )}
    </section>
  );
}

/** RESEARCH — what forecasters and fund managers say. Two Fed surveys with their
 *  figures, and the press about five that are sold to clients (headline + link), and two
 *  BofA figures as that press printed them. */
export function ResearchTab() {
  const { data, error, isFetching, refresh } = useResearch();
  if (!data) {
    return (
      <div className="flex-1 p-4 text-[10px] text-bb-text-sec">
        {error ? errorText(error) : "Loading…"}
      </div>
    );
  }
  const busy = isFetching || data.pending.length > 0;
  return (
    <div className="flex-1 min-w-0 overflow-y-auto p-3">
      <div className="flex items-center justify-end gap-2 text-[10px] text-bb-text-sec">
        {error ? errorText(error) : null}
        <button
          type="button"
          onClick={refresh}
          disabled={busy}
          title="Read every source again"
          aria-label="Refresh"
          className="p-0.5 hover:opacity-80 disabled:opacity-60"
        >
          <RefreshCw className={`h-3 w-3 ${busy ? "animate-spin" : ""}`} />
        </button>
      </div>
      <div className="grid gap-x-8 gap-y-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="min-w-0 space-y-5">
          <SmeSection part={data.sme} pending={data.pending.includes("sme")} />
          <SpfSection part={data.spf} pending={data.pending.includes("spf")} />
        </div>
        <div className="min-w-0">
          <PressSection part={data.figures} pending={data.pending.includes("figures")} />
          {data.news.map((n) => (
            <NewsSection key={n.id} source={n} pending={data.pending.includes(n.id)} />
          ))}
        </div>
      </div>
    </div>
  );
}
