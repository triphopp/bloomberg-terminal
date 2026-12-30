"use client";

/** AS FILED — each quarter as the company tagged it for the SEC, before any vendor touches it. */

import { type XbrlPoint, useCompanyXbrl } from "../../../hooks/useCompanyOutlook";
import { fmtBig, pct } from "../format";
import { Part, type TabProps, Table } from "../pieces";
import { newestEnds, periodLabel } from "../statements";

const LINES: { key: string; label: string; percent?: boolean }[] = [
  { key: "revenue", label: "Revenue" },
  { key: "gross_margin", label: "Gross margin", percent: true },
  { key: "operating_income", label: "Operating income" },
  { key: "operating_margin", label: "Operating margin", percent: true },
  { key: "net_income", label: "Net income" },
  { key: "rnd", label: "R&D" },
  { key: "operating_cash_flow", label: "Operating cash flow" },
  { key: "capex", label: "Capital spending" },
];

export function AsReported({ symbol, books, colors: _ }: TabProps) {
  const query = useCompanyXbrl(symbol, "quarterly");
  return (
    <Part
      what="The SEC data"
      query={query}
      empty={{
        when: (d) => newestEnds(d.series).length === 0,
        say: `The SEC holds no tagged figures for ${symbol}.`,
      }}
    >
      {({ series }) => {
        const ends = newestEnds(series).reverse();
        const at = (key: string, end: string): XbrlPoint | undefined =>
          series[key]?.find((p) => p.end === end);
        const lines = LINES.filter((l) => ends.some((end) => at(l.key, end)));
        const worked = lines.some((l) => ends.some((end) => at(l.key, end)?.derived));
        return (
          <>
            <Table
              rows={lines}
              id={(l) => l.key}
              columns={[
                { head: "", left: true, cell: (l) => l.label, tone: () => "text-bb-text-sec" },
                ...ends.map((end) => ({
                  head: periodLabel(end, "quarterly"),
                  cell: (l: (typeof LINES)[number]) => {
                    const p = at(l.key, end);
                    if (!p) return "—";
                    return (
                      <span title={`${end} · ${p.form ?? ""} filed ${p.filed ?? "?"}`}>
                        {l.percent ? pct(p.val, 1) : fmtBig(p.val, books)}
                        {p.derived ? "*" : ""}
                      </span>
                    );
                  },
                })),
              ]}
            />
            {worked && (
              <p className="pt-2 text-[9px] text-bb-text-sec">
                * Not filed as a quarter: the year to date less the year to date of the quarter
                before (cash flow is filed only that way, and no company files a fourth quarter).
              </p>
            )}
          </>
        );
      }}
    </Part>
  );
}
