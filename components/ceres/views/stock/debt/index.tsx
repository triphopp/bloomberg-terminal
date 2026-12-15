"use client";

/**
 * stock-view → DEBT: what a US company's debt is made of, one row per bond.
 *
 * `/api/company/debt/{symbol}` (backend/company_debt.py) puts four free sources
 * together: the latest annual report's XBRL note table (coupon, carrying amount),
 * 424B prospectuses filed since (new notes, principal), OpenFIGI (every bond with
 * an identifier — confirms terms, finds what the report lacks) and Yahoo's
 * quarterly totals to check the sum against. Each row says where it was seen.
 * FIGI-only rows have no amount and are never added to a total. No prices, yields
 * or ratings: there is no free source for those (memory/reference/data-sources.md).
 */

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import {
  type CompanyDebtResponse,
  type DebtRow,
  type DebtStatus,
  STATUS_LABEL,
  fmtAxisUsd,
  fmtCoupon,
  fmtMaturity,
  fmtUsdM,
  ladderBars,
  summarize,
} from "../../../lib/debt-summary";
import type { ceresColors } from "../../../lib/theme-config";

const REPORT_COLOR = "#60A5FA";
const NEW_COLOR = "#FF9F43";
const STATUS_COLOR: Record<DebtStatus, string> = {
  in_filing: REPORT_COLOR,
  filing_only: "#93C5FD",
  new_issue: NEW_COLOR,
  figi_only: "#777777",
};

type Filter = "all" | DebtStatus;

export function DebtTab({ symbol, colors }: { symbol: string; colors: typeof ceresColors.dark }) {
  const q = useQuery<CompanyDebtResponse>({
    queryKey: ["company-debt", symbol],
    queryFn: async () => {
      const r = await fetch(`/api/company/debt/${encodeURIComponent(symbol)}`);
      const body = await r.json().catch(() => ({}));
      if (!r.ok)
        throw new Error((body as { error?: string; detail?: string }).error ?? `HTTP ${r.status}`);
      return body as CompanyDebtResponse;
    },
    staleTime: 60 * 60 * 1000,
    retry: false,
  });
  const [filter, setFilter] = useState<Filter>("all");
  const today = new Date().toISOString().slice(0, 10);

  const data = q.data?.available ? q.data : null;
  const summary = useMemo(() => (data ? summarize(data, today) : null), [data, today]);
  const bars = useMemo(() => (data ? ladderBars(data.rows) : []), [data]);
  const shown = useMemo(
    () => (data ? data.rows.filter((r) => filter === "all" || r.status === filter) : []),
    [data, filter]
  );

  const muted = { color: colors.textSecondary };
  const box = { borderColor: colors.border, background: colors.surface };

  if (q.isLoading) {
    return (
      <div className="p-4 text-xs font-mono" style={muted}>
        Reading the annual report, prospectuses and OpenFIGI… (first open of a symbol takes ~10–30
        s)
      </div>
    );
  }
  if (q.error) {
    return (
      <div className="p-4 text-xs font-mono" style={{ color: colors.negative }}>
        DEBT unavailable: {String((q.error as Error).message)}
      </div>
    );
  }
  if (!q.data) return null;
  if (!q.data.available) {
    return (
      <div className="p-4 text-xs font-mono" style={muted}>
        {q.data.reason}
      </div>
    );
  }
  const d = q.data;
  const s = summary;
  const y = s?.latestYahoo ?? null;

  const kpis: { label: string; value: string; sub?: string }[] = [
    {
      label: "BONDS COUNTED (USD M)",
      value: fmtUsdM(d.countedTotal),
      sub: d.reportItemised
        ? `${d.rows.filter((r) => r.status !== "figi_only" && (r.amount ?? 0) > 0).length} notes`
        : `PARTIAL · ${d.counts.figi_only} bonds have no amount`,
    },
    {
      label: `YAHOO TOTAL DEBT ${y?.end ?? ""}`,
      value: fmtUsdM(y?.totalDebt),
      sub: s?.vsYahoo != null ? `bonds − Yahoo: ${fmtUsdM(s.vsYahoo)}` : undefined,
    },
    {
      label: "CASH + SHORT-TERM INV.",
      value: fmtUsdM(y?.cashAndShortTerm),
      sub: y?.cash != null ? `cash ${fmtUsdM(y.cash)}` : undefined,
    },
    { label: "DUE ≤ 12 MONTHS", value: fmtUsdM(s?.due12m), sub: `≤ 3 years ${fmtUsdM(s?.due3y)}` },
    {
      label: "COUPON · REPORT NOTES",
      value: fmtCoupon(s?.reportCoupon),
      sub: "weighted by amount",
    },
    {
      label: "COUPON · NEW SINCE REPORT",
      value: s?.newCount ? fmtCoupon(s.newCoupon) : "—",
      sub: s?.newCount ? `${s.newCount} notes · ${fmtUsdM(s.newAmount)}` : "none found",
    },
  ];

  const filters: Filter[] = ["all", "in_filing", "new_issue", "filing_only", "figi_only"];

  return (
    <div className="flex flex-col gap-3 font-mono text-xs">
      {/* Where the figures come from */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1" style={muted}>
        <span style={{ color: colors.text }}>{d.issuer}</span>
        {d.report ? (
          <a href={d.report.url} target="_blank" rel="noreferrer" className="underline">
            {d.report.form} filed {d.report.filed} · balance {d.report.balanceDate} ·{" "}
            {d.report.notes} notes
          </a>
        ) : (
          <span>no annual note table</span>
        )}
        <span>
          OpenFIGI: {d.figi.outstanding} outstanding · {d.figi.matured} matured
          {d.figi.error ? ` · ${d.figi.error}` : ""}
        </span>
        <span>{d.newIssues.length} prospectuses since the report</span>
      </div>

      {!d.reportItemised && (
        <div
          className="border px-2 py-1.5"
          style={{ borderColor: colors.accentWarn, color: colors.accentWarn }}
        >
          The {d.report?.form ?? "annual report"} does not list its notes one by one in XBRL (
          {d.report?.notes ?? 0} tagged, OpenFIGI lists {d.figi.outstanding}). The bond list below
          is OpenFIGI's, without amounts; the counted total, ladder and coupons cover only the notes
          with an amount. Yahoo's total debt is the figure for the whole.
        </div>
      )}

      {/* KPI strip */}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2">
        {kpis.map((k) => (
          <div key={k.label} className="border px-2 py-1.5" style={box}>
            <div className="text-[9px] tracking-wider" style={muted}>
              {k.label}
            </div>
            <div className="text-sm font-bold" style={{ color: colors.text }}>
              {k.value}
            </div>
            {k.sub && (
              <div className="text-[9px]" style={muted}>
                {k.sub}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Maturity ladder */}
      <div className="border p-2" style={box}>
        <div className="flex items-center gap-3 mb-1">
          <span className="font-bold tracking-wider" style={{ color: colors.text }}>
            MATURITY LADDER
          </span>
          <span className="flex items-center gap-1" style={muted}>
            <span className="inline-block w-2 h-2" style={{ background: REPORT_COLOR }} /> in the
            report
          </span>
          <span className="flex items-center gap-1" style={muted}>
            <span className="inline-block w-2 h-2" style={{ background: NEW_COLOR }} /> new since
          </span>
          {d.ladderNoYear > 0 && (
            <span style={muted}>+ {fmtUsdM(d.ladderNoYear)} USD M with no maturity stated</span>
          )}
        </div>
        <div style={{ height: 200 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={bars} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid stroke={colors.border} vertical={false} />
              <XAxis
                dataKey="year"
                tick={{ fill: colors.textSecondary, fontSize: 9 }}
                interval="preserveStartEnd"
              />
              <YAxis
                tickFormatter={fmtAxisUsd}
                tick={{ fill: colors.textSecondary, fontSize: 9 }}
                width={44}
              />
              <Tooltip
                cursor={{ fill: "#ffffff10" }}
                contentStyle={{
                  background: colors.surface,
                  border: `1px solid ${colors.border}`,
                  fontSize: 11,
                }}
                formatter={(v: number, name: string) => [
                  `${fmtUsdM(v)} USD M`,
                  name === "fresh" ? "new since report" : "in the report",
                ]}
              />
              <Bar dataKey="report" stackId="a" fill={REPORT_COLOR} isAnimationActive={false} />
              <Bar dataKey="fresh" stackId="a" fill={NEW_COLOR} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Bonds */}
      <div className="border" style={box}>
        <div
          className="flex flex-wrap items-center gap-1 p-2 border-b"
          style={{ borderColor: colors.border }}
        >
          <span className="font-bold tracking-wider mr-2" style={{ color: colors.text }}>
            BONDS
          </span>
          {filters.map((f) => {
            const on = filter === f;
            const n = f === "all" ? d.rows.length : d.counts[f];
            return (
              <button
                key={f}
                type="button"
                aria-pressed={on}
                onClick={() => setFilter(f)}
                className="px-2 py-0.5 border text-[10px]"
                style={{
                  borderColor: on ? colors.accent : colors.border,
                  color: on ? colors.accent : colors.textSecondary,
                  background: on ? `${colors.accent}15` : "transparent",
                }}
              >
                {f === "all" ? "ALL" : STATUS_LABEL[f]} {n}
              </button>
            );
          })}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-[11px]">
            <thead>
              <tr style={muted}>
                <th className="text-left px-2 py-1">MATURITY</th>
                <th className="text-right px-2 py-1">COUPON</th>
                <th className="text-right px-2 py-1">AMOUNT (USD M)</th>
                <th className="text-left px-2 py-1">SEEN IN</th>
                <th className="text-left px-2 py-1">NAME</th>
                <th className="text-left px-2 py-1">FIGI</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <BondRow
                  key={`${r.coupon}-${r.maturityDate ?? r.maturityYear}-${i}`}
                  r={r}
                  colors={colors}
                />
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Yahoo totals */}
      {d.yahoo && d.yahoo.quarters.length > 0 && (
        <div className="border" style={box}>
          <div className="p-2 font-bold tracking-wider" style={{ color: colors.text }}>
            YAHOO TOTALS{" "}
            <span style={muted} className="font-normal">
              · USD M · quarterly
            </span>
          </div>
          <table className="w-full text-[11px]">
            <thead>
              <tr style={muted}>
                {[
                  "QUARTER",
                  "TOTAL DEBT",
                  "CURRENT",
                  "LONG-TERM",
                  "CASH",
                  "SHORT-TERM INV.",
                  "INTEREST EXP.",
                ].map((h, i) => (
                  <th key={h} className={`${i ? "text-right" : "text-left"} px-2 py-1`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {d.yahoo.quarters.map((qq) => (
                <tr key={qq.end} style={{ color: colors.text }}>
                  <td className="px-2 py-0.5">{qq.end}</td>
                  {(
                    [
                      ["totalDebt", qq.totalDebt],
                      ["currentDebt", qq.currentDebt],
                      ["longTermDebt", qq.longTermDebt],
                      ["cash", qq.cash],
                      ["shortTermInvestments", qq.shortTermInvestments],
                      ["interestExpense", qq.interestExpense],
                    ] as const
                  ).map(([field, v]) => (
                    <td key={field} className="text-right px-2 py-0.5">
                      {fmtUsdM(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* What the figures rest on */}
      <div className="flex flex-col gap-0.5" style={muted}>
        {d.notes.map((n) => (
          <div key={n}>· {n}</div>
        ))}
        <div>
          · Amounts: the report's carrying amount at {d.report?.balanceDate ?? "its balance date"}.
          New notes at the principal on the prospectus cover. Yahoo's total also holds commercial
          paper, term loans and notes from other entities, so the two need not match.
        </div>
        <div>· No bond prices, yields or ratings here — no free source carries them per bond.</div>
      </div>
    </div>
  );
}

function BondRow({ r, colors }: { r: DebtRow; colors: typeof ceresColors.dark }) {
  const dim = r.status === "figi_only";
  return (
    <tr style={{ color: dim ? colors.textSecondary : colors.text }}>
      <td className="px-2 py-0.5 whitespace-nowrap">{fmtMaturity(r)}</td>
      <td className="px-2 py-0.5 text-right">{fmtCoupon(r.coupon)}</td>
      <td className="px-2 py-0.5 text-right">{r.amount ? fmtUsdM(r.amount) : "—"}</td>
      <td className="px-2 py-0.5 whitespace-nowrap">
        <span
          className="px-1 border text-[9px]"
          style={{ borderColor: STATUS_COLOR[r.status], color: STATUS_COLOR[r.status] }}
          title={r.sources.join(" + ")}
        >
          {STATUS_LABEL[r.status]}
        </span>
        {r.url && (
          <a
            href={r.url}
            target="_blank"
            rel="noreferrer"
            className="ml-1 underline"
            style={{ color: colors.textSecondary }}
          >
            {r.filed}
          </a>
        )}
      </td>
      <td className="px-2 py-0.5 max-w-[28rem] truncate" title={r.label ?? ""}>
        {(r.label ?? "").replace(/\s*\[Member\]$/, "")}
      </td>
      <td className="px-2 py-0.5" style={{ color: colors.textSecondary }}>
        {r.figi ?? ""}
      </td>
    </tr>
  );
}
