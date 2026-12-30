"use client";

/** VALUATION — what the price asks: the discounted cash flow, the multiples against the company's
 *  own past, and what analysts target. */

import { useState } from "react";
import { Card } from "../../portfolio/ui/Section";
import { DcfTab } from "../lazy-tabs";
import { Choices, type TabProps } from "../pieces";
import { Analysts } from "./analysts";
import { Multiples } from "./multiples";

type Sub = "multiples" | "dcf" | "analysts";

const SUBS: readonly (readonly [string, Sub])[] = [
  ["MULTIPLES", "multiples"],
  ["DCF", "dcf"],
  ["ANALYSTS", "analysts"],
];

export function ValuationTab(props: TabProps) {
  const [sub, setSub] = useState<Sub>("multiples");
  return (
    <Card
      colors={props.colors}
      title="VALUATION"
      tabs={<Choices tabs options={SUBS} value={sub} onChange={setSub} />}
    >
      {sub === "multiples" && <Multiples {...props} />}
      {sub === "dcf" && <DcfTab symbol={props.symbol} colors={props.colors} />}
      {sub === "analysts" && <Analysts {...props} />}
    </Card>
  );
}
