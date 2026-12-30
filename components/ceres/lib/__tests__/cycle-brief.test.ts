import assert from "node:assert/strict";
import { test } from "node:test";
import { type BriefIndicator, cycleBrief, move } from "../cycle-brief.ts";

const hist = (vals: number[]) =>
  vals.map((value, i) => ({ date: `2026-${String(i + 1).padStart(2, "0")}`, value }));

const ind = (id: string, value: number, extra: Partial<BriefIndicator> = {}): BriefIndicator => ({
  id,
  label: id.toUpperCase(),
  value,
  state: "X",
  tone: "good",
  as_of: "2026-10",
  ...extra,
});

// The 2026-11-30 reading.
const data = {
  groups: [
    {
      indicators: [
        ind("sahm", 0, { unit: "pp", history: hist([0.1, 0.07, 0.03, 0.0]) }),
        ind("chauvet_piger", 0.4, { unit: "%" }),
        ind("cfnai_ma3", -0.05),
        ind("hamilton", 3.5, { unit: "%" }),
      ],
    },
    {
      indicators: [
        ind("yield_curve", 0.98, {
          unit: "pp",
          on: false,
          probability_12m: 9.2,
          probability_history: hist([12, 11, 10, 9.2]),
        }),
        ind("oecd_cli", 100.96, { state: "EXPANSION", detail: "above 100 · +0.05 m/m" }),
      ],
    },
    {
      indicators: [
        ind("pce", 3.84, {
          unit: "%",
          detail: "+1.84pp vs goal · core 3.10%",
          history: hist([3.5, 3.6, 3.7, 3.84]),
        }),
      ],
    },
    { indicators: [ind("policy_rate", 0.67, { unit: "pp" })] },
    { indicators: [ind("nfci", -0.444, { history: hist(Array(14).fill(-0.5).concat([-0.444])) })] },
  ],
};

test("four cards answer the four questions from the 2026-11-30 reading", () => {
  const { cards, summary } = cycleBrief(data);
  assert.deepEqual(
    cards.map((c) => [c.key, c.answer, c.tone]),
    [
      ["now", "No sign of one", "good"],
      ["ahead", "Low risk", "good"],
      ["prices", "Above by 1.84pp", "bad"],
      ["money", "Looser than usual", "good"],
    ]
  );
  assert.match(cards[0].note, /0\/4/);
  assert.match(cards[2].figure, /core 3\.10%/);
  assert.match(summary, /Has a recession started\? No sign of one/);
});

test("the nearest rule is the one closest to its own line, not the biggest number", () => {
  const near = cycleBrief({
    groups: [
      {
        indicators: [
          ind("sahm", 0.4, { unit: "pp", history: hist([0.1, 0.2, 0.3, 0.4]) }),
          ind("chauvet_piger", 30, { unit: "%" }),
        ],
      },
    ],
  }).cards[0];
  assert.match(near.figure, /SAHM/);
  assert.equal(near.tone, "watch"); // 80% of the way, not on yet
  assert.equal(near.move.drift, "toward");
});

test("move: a fall is toward trouble for CFNAI, away for Sahm", () => {
  assert.equal(move("cfnai_ma3", hist([0, -0.1, -0.2, -0.3])).drift, "toward");
  assert.equal(move("sahm", hist([0.3, 0.2, 0.1, 0])).drift, "away");
  assert.equal(move("sahm", hist([0.1, 0.1])).drift, "unknown");
});
