"use client";

/** FINANCIALS — what the company reported: income, balance sheet, ratios, dividends, quality checks. */

import { useState } from "react";
import { isUsListing } from "../../../hooks/useCompanyOutlook";
import { Card } from "../../portfolio/ui/Section";
import { Choices, type TabProps } from "../pieces";
import { AsReported } from "./as-reported";
import { BalanceSheet } from "./balance-sheet";
import { Dividends } from "./dividends";
import { Income } from "./income";
import { QualityChecks } from "./quality-checks";
import { Ratios } from "./ratios";

type Sub = "income" | "balance" | "ratios" | "dividends" | "quality" | "filed";

const SUBS: readonly (readonly [string, Sub])[] = [
  ["INCOME", "income"],
  ["BALANCE SHEET", "balance"],
  ["RATIOS", "ratios"],
  ["DIVIDENDS", "dividends"],
  ["EARNINGS QUALITY", "quality"],
];
const US_SUBS: typeof SUBS = [...SUBS, ["AS FILED (SEC)", "filed"]];

export function FinancialsTab(props: TabProps) {
  const [sub, setSub] = useState<Sub>("income");
  const us = isUsListing(props.symbol);
  const shown = sub === "filed" && !us ? "income" : sub;
  return (
    <Card
      colors={props.colors}
      title="FINANCIALS"
      tabs={<Choices tabs options={us ? US_SUBS : SUBS} value={shown} onChange={setSub} />}
      right={
        props.books ? (
          <span className="text-[9px] text-bb-text-sec">statements in {props.books}</span>
        ) : null
      }
    >
      {shown === "income" && <Income {...props} />}
      {shown === "balance" && <BalanceSheet {...props} />}
      {shown === "ratios" && <Ratios {...props} />}
      {shown === "dividends" && <Dividends {...props} />}
      {shown === "quality" && <QualityChecks {...props} />}
      {shown === "filed" && <AsReported {...props} />}
    </Card>
  );
}
