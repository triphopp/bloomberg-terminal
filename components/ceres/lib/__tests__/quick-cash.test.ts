// node --test components/ceres/lib/__tests__/quick-cash.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BANK,
  type Draft,
  blankDraft,
  doubtsOf,
  impliedRate,
  isQuickCash,
  moveKind,
  pickPlace,
  placesOf,
  problemOf,
  readLine,
  typeAmount,
  undoOf,
  writeOf,
} from "../quick-cash.ts";

const TODAY = "2026-12-24";
const wallet = (w: string, currency: string, is_default: number, broker_label: string) => ({
  wallet: w,
  currency,
  is_default,
  broker_label,
});
// Made-up balances: the repo is public.
const PLACES = placesOf(
  [
    {
      id: "dime",
      name: "Dime",
      ledger_mode: "SHADOW",
      wallets: [
        wallet("FCD", "USD", 0, "Dime! FCD"),
        wallet("SAVE", "THB", 1, "Dime! Save"),
        wallet("USD", "USD", 1, "Dime! USD"),
      ],
      balances: [
        { wallet: "SAVE", balance: "1000", closed_through: "2026-12-20" },
        { wallet: "USD", balance: "500", closed_through: "2026-12-20" },
      ],
    },
    { id: "finansia", name: "Finansia", ledger_mode: "LEGACY", wallets: [], balances: [] },
    { id: "innovestx", name: "InnovestX", ledger_mode: "LEGACY", wallets: [], balances: [] },
  ],
  {
    base_currency: "THB",
    accounts: [{ account: { id: "finansia" }, cash_base: 2500, cash_opening_day: null }],
  }
);
const read = (text: string) => {
  const { typed: _, ...d } = readLine(text, PLACES, TODAY);
  return d;
};
const place = (id: string) => {
  const p = PLACES.find((x) => x.id === id);
  assert.ok(p, id);
  return p;
};

test("the places are what the user sees at the broker, baht first", () => {
  assert.deepEqual(
    PLACES.map((p) => [p.id, p.label, p.balance]),
    [
      [BANK, "Bank", null],
      ["dime:SAVE", "Dime! Save", 1000],
      ["dime:USD", "Dime! USD", 500],
      ["dime:FCD", "Dime! FCD", 0],
      ["finansia", "Finansia", 2500],
      ["innovestx", "InnovestX", null],
    ]
  );
});

test("a balance reported in dollars is not shown as baht", () => {
  const [, fin] = placesOf(
    [{ id: "finansia", name: "Finansia", ledger_mode: "LEGACY", wallets: [], balances: [] }],
    { base_currency: "USD", accounts: [{ account: { id: "finansia" }, cash_base: 73 }] }
  );
  assert.equal(fin.balance, null);
});

test("typed lines, Thai and English, in the order people say them", () => {
  const fx = { from: "dime:USD", to: "dime:SAVE", out: "2000", in: "67800", date: TODAY };
  for (const line of [
    "แลก 2000 usd save 67800",
    "แลก 2,000 USD เป็น 67,800 บาท",
    "แลกเงิน $2000 เข้า save ฿67,800",
    "convert usd 2000 to save 67800",
    "โอนกลับ save 67800 จาก usd 2000",
    "move dime usd 2000 → dime save 67800",
  ])
    assert.deepEqual(read(line), fx, line);
  assert.deepEqual(read("ฝาก 50000 finansia"), {
    from: BANK,
    to: "finansia",
    out: "50000",
    in: "50000",
    date: TODAY,
  });
  assert.deepEqual(read("ถอน20,000บาท จาก dime เมื่อวาน"), {
    from: "dime:SAVE",
    to: BANK,
    out: "20000",
    in: "20000",
    date: "2026-12-23",
  });
  assert.deepEqual(read("โอน 1500.50 dime ไป inno"), {
    from: "dime:SAVE",
    to: "innovestx",
    out: "1500.50",
    in: "1500.50",
    date: TODAY,
  });
});

test("what the line does not say is left empty, never guessed", () => {
  // The dollars that paid for it are not in it.
  const said = readLine("โอนกลับ Save +67800.00 วันที่17/12/69", PLACES, TODAY);
  assert.deepEqual([said.from, said.to, said.date], ["", "dime:SAVE", "2026-12-17"]);
  const from = pickPlace(said, "from", "dime:USD", PLACES);
  assert.deepEqual([from.out, from.in], ["", "67800.00"]);
  assert.equal(problemOf({ ...from, date: TODAY }, PLACES, TODAY), "Type the amount sent");
  // One place and no จาก / from: where it went. The other one is asked for.
  assert.deepEqual(read("แลก 2000 usd"), {
    from: "",
    to: "dime:USD",
    out: "2000",
    in: "2000",
    date: TODAY,
  });
  assert.deepEqual(read("แลก 2000 usd เป็นบาท"), {
    from: "dime:USD",
    to: "dime:SAVE",
    out: "2000",
    in: "",
    date: TODAY,
  });
});

test("days: Buddhist and Christian years, month names, no year = the last such day", () => {
  const day = (t: string) => read(`ฝาก 100 finansia ${t}`).date;
  for (const t of ["17/12/69", "17/12/2569", "17/12/26", "17/12/2026", "17/12", "2026-12-17"])
    assert.equal(day(t), "2026-12-17", t);
  assert.equal(day("17 ธ.ค."), "2026-12-17");
  assert.equal(day("17 dec 69"), "2026-12-17");
  assert.equal(day("28/12"), "2025-12-28"); // not come yet this year
  assert.equal(day("เมื่อวานซืน"), "2026-12-22");
  assert.equal(day("31/2/69"), ""); // no such day: the form asks
  assert.equal(read("ฝาก 100 finansia 17 ธ.ค.").out, "100");
});

test("a ticker or a company name in the search box stays a search", () => {
  for (const t of ["CASH", "MOVE", "money", "SAVE", "usd", "dime", "", "transferwise"])
    assert.equal(isQuickCash(t), false, t);
  for (const t of ["ฝาก", "โอนกลับ save", "deposit", "withdraw 500", "cash 500 finansia", "แลก"])
    assert.equal(isQuickCash(t), true, t);
});

test("two places say what kind of entry it is", () => {
  const kind = (a: string, b: string) => moveKind(place(a), place(b), PLACES);
  assert.deepEqual(kind(BANK, "finansia"), { kind: "deposit" });
  assert.deepEqual(kind("dime:SAVE", BANK), { kind: "withdraw" });
  assert.deepEqual(kind("finansia", "dime:SAVE"), { kind: "transfer" });
  assert.deepEqual(kind("dime:USD", "dime:SAVE"), { kind: "wallets" });
  assert.deepEqual(kind("dime:USD", "dime:FCD"), { kind: "wallets" });
  // Dollars never leave the account by themselves: the server books baht.
  for (const [a, b] of [
    [BANK, "dime:USD"],
    ["dime:FCD", "finansia"],
  ])
    assert.match((kind(a, b) as { reason: string }).reason, /through Dime! Save/);
});

test("each kind goes to its own route, with the form's id", () => {
  const d = (from: string, to: string, out: string, into = out): Draft => ({
    from,
    to,
    out,
    in: into,
    typed: "out",
    date: TODAY,
  });
  const send = (x: Draft) => writeOf(x, PLACES, "id-1");
  assert.deepEqual(send(d("dime:USD", "dime:SAVE", "2000", "67800")), {
    url: "/api/v2/ledger/events/move",
    method: "POST",
    body: {
      account_id: "dime",
      from_wallet: "USD",
      to_wallet: "SAVE",
      amount: "2000",
      to_amount: "67800",
      trade_date: TODAY,
      request_id: "id-1",
    },
  });
  assert.equal(send(d("dime:USD", "dime:FCD", "5"))?.body?.to_amount, null);
  assert.deepEqual(send(d("finansia", "dime:SAVE", "70.25"))?.body, {
    from_account_id: "finansia",
    to_account_id: "dime",
    amount: 70.25,
    date: TODAY,
    request_id: "id-1",
  });
  assert.deepEqual(
    [send(d(BANK, "finansia", "9")), send(d("dime:SAVE", BANK, "9"))].map((w) => [
      w?.body?.account_id,
      w?.body?.flow_type,
      w?.body?.amount,
    ]),
    [
      ["finansia", "DEPOSIT", 9],
      ["dime", "WITHDRAW", 9],
    ]
  );
  assert.equal(send(d(BANK, "dime:USD", "9")), null);
});

test("undo takes back what the server says it booked", () => {
  assert.equal(
    undoOf({ events: [{ id: "e1" }, { id: "e2" }] })?.url,
    "/api/v2/ledger/events/e1/reverse"
  );
  assert.deepEqual(undoOf({ ids: ["a", "b"], linked_id: "l" }), {
    url: "/api/v2/portfolio/cash/a",
    method: "DELETE",
  });
  assert.equal(undoOf({ id: "c" })?.url, "/api/v2/portfolio/cash/c");
  assert.equal(undoOf({}), null);
});

test("one amount for one currency, two when it changes on the way", () => {
  let d = typeAmount(blankDraft(TODAY), "out", "300", PLACES);
  d = pickPlace(pickPlace(d, "from", "dime:USD", PLACES), "to", "dime:FCD", PLACES);
  assert.deepEqual([d.out, d.in], ["300", "300"]);
  d = pickPlace(d, "to", "dime:SAVE", PLACES);
  assert.deepEqual([d.out, d.in], ["300", ""]);
  d = typeAmount(d, "in", "10170", PLACES);
  assert.equal(impliedRate(d, PLACES), 33.9);
  assert.equal(impliedRate({ ...d, from: d.to, to: d.from, out: d.in, in: d.out }, PLACES), 33.9);
  assert.equal(problemOf(d, PLACES, TODAY), null);
  assert.deepEqual(doubtsOf(d, PLACES, 33.95), { short: null, rate: null });
  assert.equal(doubtsOf({ ...d, in: "1017" }, PLACES, 33.95).rate, "far");
  assert.equal(doubtsOf({ ...d, out: "501" }, PLACES).short?.id, "dime:USD");
});

test("a day the broker's balance already covers is refused before it is sent", () => {
  const d = { ...read("ถอน 10 dime"), typed: "out" as const };
  assert.equal(problemOf(d, PLACES, TODAY), null);
  assert.match(problemOf({ ...d, date: "2026-12-20" }, PLACES, TODAY) ?? "", /already includes/);
  assert.equal(problemOf({ ...d, date: "2026-12-21" }, PLACES, TODAY), null);
  assert.equal(problemOf({ ...d, date: "2026-12-25" }, PLACES, TODAY), "That day has not come yet");
});
