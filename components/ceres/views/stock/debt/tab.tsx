"use client";

/** DEBT — what the company owes and when, and what a move in rates does to it. */

import { useState } from "react";
import { DebtTab } from ".";
import { Card } from "../../portfolio/ui/Section";
import { RateStressTab } from "../lazy-tabs";
import { Choices, type TabProps } from "../pieces";

type Sub = "bonds" | "rates";

const SUBS: readonly (readonly [string, Sub])[] = [
  ["BONDS", "bonds"],
  ["RATE STRESS", "rates"],
];

export function DebtAndRates({ symbol, colors }: TabProps) {
  const [sub, setSub] = useState<Sub>("bonds");
  return (
    <Card
      colors={colors}
      title="DEBT"
      tabs={<Choices tabs options={SUBS} value={sub} onChange={setSub} />}
    >
      {sub === "bonds" ? (
        <DebtTab symbol={symbol} colors={colors} />
      ) : (
        <RateStressTab symbol={symbol} colors={colors} />
      )}
    </Card>
  );
}
