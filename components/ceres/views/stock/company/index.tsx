"use client";

/** COMPANY — who owns it, who runs it, what it filed. */

import { useState } from "react";
import { isUsListing } from "../../../hooks/useCompanyOutlook";
import { Card } from "../../portfolio/ui/Section";
import { day, fmtBig, insiderKind, pctOf } from "../format";
import {
  Choices,
  type Column,
  PICTURE_AND_FIGURES,
  Part,
  type TabProps,
  Table,
  toneOf,
  useStockPart,
} from "../pieces";
import type {
  FilingRow,
  InsiderTransaction,
  InstitutionalHolder,
  ManagementPayload,
  Officer,
  OwnershipPayload,
} from "../yahoo-rows";
import { Facts } from "./facts";

type Sub = "owners" | "insiders" | "management" | "filings";

const SUBS: readonly (readonly [string, Sub])[] = [
  ["OWNERS", "owners"],
  ["INSIDERS", "insiders"],
  ["MANAGEMENT", "management"],
];
const US_SUBS: typeof SUBS = [...SUBS, ["SEC FILINGS", "filings"]];
const HOUR = 3_600_000;
const YEAR = 365 * 24 * HOUR;

export function CompanyTab(props: TabProps) {
  const us = isUsListing(props.symbol);
  const [sub, setSub] = useState<Sub>("owners");
  const shown = sub === "filings" && !us ? "owners" : sub;
  return (
    <Card
      colors={props.colors}
      title="COMPANY"
      tabs={<Choices tabs options={us ? US_SUBS : SUBS} value={shown} onChange={setSub} />}
    >
      {shown === "owners" && <Owners {...props} />}
      {shown === "insiders" && <Insiders {...props} />}
      {shown === "management" && <Management {...props} />}
      {shown === "filings" && <Filings {...props} />}
    </Card>
  );
}

function Owners({ symbol, currency, colors }: TabProps) {
  const query = useStockPart<OwnershipPayload>("ownership", symbol, HOUR);
  const columns: Column<InstitutionalHolder>[] = [
    { head: "HOLDER", left: true, cell: (h) => h.holder ?? "—" },
    { head: "OF THE COMPANY", cell: (h) => pctOf(h.pctHeld) },
    { head: "SHARES", cell: (h) => fmtBig(h.shares) },
    { head: "VALUE", cell: (h) => fmtBig(h.value, currency) },
    {
      head: "CHANGE",
      cell: (h) => pctOf(h.pctChange, 1, true),
      tone: (h) => toneOf(h.pctChange),
    },
    { head: "AS OF", cell: (h) => day(h.dateReported), tone: () => "text-bb-text-sec" },
  ];
  return (
    <Part
      what="The owners"
      query={query}
      empty={{
        when: (d) =>
          !d.institutionalHolders?.length &&
          !d.mutualFundHolders?.length &&
          d.majorHolders?.institutionsPercentHeld == null,
        say: `No owners on record for ${symbol}.`,
      }}
    >
      {({ majorHolders, institutionalHolders = [], mutualFundHolders = [] }) => {
        const newest = [...institutionalHolders, ...mutualFundHolders]
          .map((h) => h.dateReported ?? "")
          .sort()
          .at(-1);
        const old = !!newest && Date.now() - Date.parse(newest) > YEAR;
        return (
          <div className={PICTURE_AND_FIGURES}>
            <div className="flex min-w-0 flex-col gap-6">
              {(
                [
                  ["INSTITUTIONS", institutionalHolders],
                  ["FUNDS", mutualFundHolders],
                ] as const
              )
                .filter(([, rows]) => rows.length > 0)
                .map(([title, rows]) => (
                  <div key={title}>
                    <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">
                      {title}
                    </p>
                    <Table rows={rows} columns={columns} id={(h, i) => h.holder ?? String(i)} />
                  </div>
                ))}
            </div>
            <Facts
              colors={colors}
              rows={[
                ["Insiders hold", pctOf(majorHolders?.insidersPercentHeld)],
                ["Institutions hold", pctOf(majorHolders?.institutionsPercentHeld)],
                ["Institutions", majorHolders?.institutionsCount?.toLocaleString("en-US") ?? "—"],
              ]}
              note={
                old
                  ? `Yahoo's newest filing for ${symbol} is of ${day(newest)}: read it as history.`
                  : undefined
              }
            />
          </div>
        );
      }}
    </Part>
  );
}

const KIND_TONE = {
  BUY: "text-bb-up-soft",
  SELL: "text-bb-down-soft",
  GRANT: "text-bb-text-sec",
  GIFT: "text-bb-text-sec",
  EXERCISE: "text-bb-text-sec",
  OTHER: "text-bb-text-sec",
} as const;

function Insiders({ symbol, currency, colors }: TabProps) {
  const query = useStockPart<OwnershipPayload>("ownership", symbol, HOUR);
  const columns: Column<InsiderTransaction>[] = [
    { head: "DATE", left: true, cell: (t) => day(t.date), tone: () => "whitespace-nowrap" },
    { head: "INSIDER", left: true, cell: (t) => t.insider ?? "—" },
    {
      head: "POSITION",
      left: true,
      cell: (t) => t.position ?? "",
      tone: () => "text-bb-text-sec",
    },
    {
      head: "WHAT",
      left: true,
      cell: (t) => <span title={t.text || undefined}>{insiderKind(t.text)}</span>,
      tone: (t) => KIND_TONE[insiderKind(t.text)],
    },
    { head: "SHARES", cell: (t) => fmtBig(t.shares) },
    // Shares given or passed on have no price: Yahoo sends 0.
    { head: "VALUE", cell: (t) => (t.value ? fmtBig(t.value, currency) : "—") },
  ];
  return (
    <Part
      what="The insiders' trades"
      query={query}
      empty={{
        when: (d) => !d.insiderTransactions?.length,
        say: `No insider trades on record for ${symbol}.`,
      }}
    >
      {({ insiderTransactions = [] }) => {
        const sum = (kind: "BUY" | "SELL") =>
          insiderTransactions
            .filter((t) => insiderKind(t.text) === kind)
            .reduce((n, t) => n + (t.value ?? 0), 0);
        const oldest = insiderTransactions.map((t) => t.date ?? "").sort()[0];
        return (
          <div className={PICTURE_AND_FIGURES}>
            <Table
              scroll
              rows={insiderTransactions}
              columns={columns}
              id={(t, i) => `${t.date}${t.insider}${i}`}
            />
            <Facts
              colors={colors}
              title={`SINCE ${day(oldest)}`}
              rows={[
                ["Bought", fmtBig(sum("BUY"), currency)],
                ["Sold", fmtBig(sum("SELL"), currency)],
              ]}
              note="Only shares paid for count as bought. Shares given as pay, options exercised and gifts are listed, not added. Many sales follow a plan set months before."
            />
          </div>
        );
      }}
    </Part>
  );
}

function Management({ symbol, currency, colors }: TabProps) {
  const query = useStockPart<ManagementPayload>("management", symbol, HOUR);
  const columns: Column<Officer>[] = [
    { head: "NAME", left: true, cell: (o) => o.name?.replace(/\s+/g, " ") ?? "—" },
    { head: "TITLE", left: true, cell: (o) => o.title ?? "", tone: () => "text-bb-text-sec" },
    { head: "AGE", cell: (o) => o.age ?? "—" },
    { head: "PAY, LAST YEAR", cell: (o) => fmtBig(o.totalPay, currency) },
  ];
  return (
    <Part
      what="The management"
      query={query}
      empty={{
        when: (d) => !d.officers?.length && !d.sector,
        say: `No management on record for ${symbol}.`,
      }}
    >
      {({ officers = [], sector, industry, fullTimeEmployees, website }) => (
        <div className={PICTURE_AND_FIGURES}>
          <Table rows={officers} columns={columns} id={(o, i) => o.name ?? String(i)} />
          <Facts
            colors={colors}
            rows={[
              ["Sector", sector || "—"],
              ["Industry", industry || "—"],
              ["Employees", fullTimeEmployees?.toLocaleString("en-US") ?? "—"],
              [
                "Website",
                website ? (
                  <a
                    key="website"
                    href={website}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-bb-accent hover:underline"
                  >
                    {website.replace(/^https?:\/\/(www\.)?/, "")}
                  </a>
                ) : (
                  "—"
                ),
              ],
            ]}
          />
        </div>
      )}
    </Part>
  );
}

function Filings({ symbol }: TabProps) {
  const query = useStockPart<{ filings?: FilingRow[] }>("sec-filings", symbol, HOUR);
  const columns: Column<FilingRow>[] = [
    { head: "FILED", left: true, cell: (f) => day(f.date), tone: () => "whitespace-nowrap" },
    { head: "FORM", left: true, cell: (f) => f.type, tone: () => "whitespace-nowrap font-bold" },
    {
      head: "",
      left: true,
      cell: (f) =>
        f.url ? (
          <a
            href={f.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-bb-accent hover:underline"
          >
            {f.title || f.type}
          </a>
        ) : (
          f.title || ""
        ),
    },
  ];
  return (
    <Part
      what="The SEC filings"
      query={query}
      empty={{ when: (d) => !d.filings?.length, say: `No SEC filings for ${symbol}.` }}
    >
      {({ filings = [] }) => (
        <div className="max-w-[760px]">
          <Table scroll rows={filings} columns={columns} id={(f, i) => `${f.date}${f.type}${i}`} />
        </div>
      )}
    </Part>
  );
}
