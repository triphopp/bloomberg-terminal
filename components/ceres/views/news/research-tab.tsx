"use client";

import type { components } from "@/lib/api-types.gen";
import { ExternalLink, RefreshCw } from "lucide-react";
import { type ReactNode, useState } from "react";
import { errorText } from "../../lib/api";
import { timeAgo } from "./helpers";
import { byGroup, fmtChange, fmtSurvey, surveyDay } from "./research";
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

/** RESEARCH — what forecasters and fund managers say. Two Fed surveys with their
 *  figures, and the press about four that are sold to clients (headline + link). */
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
          {data.news.map((n) => (
            <NewsSection key={n.id} source={n} pending={data.pending.includes(n.id)} />
          ))}
        </div>
      </div>
    </div>
  );
}
