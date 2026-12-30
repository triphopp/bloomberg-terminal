import assert from "node:assert/strict";
import { test } from "node:test";
import { exposureKey, heaviest, pairOptions } from "../ui/option-pairing.ts";

const stock = (account_id: string, symbol: string, rowKey = `${account_id}::${symbol}::`) => ({
  account_id,
  symbol,
  yf_symbol: symbol,
  rowKey,
});
const lot = (account_id: string, underlying: string, id = underlying) => ({
  account_id,
  underlying,
  id,
});

test("an option goes under its stock when the same account holds it", () => {
  const { paired, alone } = pairOptions(
    [stock("a", "TXXX"), stock("a", "TYYY")],
    [lot("a", "txxx", "1"), lot("a", "TXXX", "2"), lot("a", "TZZZ", "3")]
  );
  assert.deepEqual(
    paired.get("a::TXXX::")?.map((l) => l.id),
    ["1", "2"]
  );
  assert.equal(paired.size, 1);
  assert.deepEqual(
    alone.map((l) => l.id),
    ["3"]
  );
});

test("the stock in another account does not take the option", () => {
  const { paired, alone } = pairOptions([stock("b", "TXXX")], [lot("a", "TXXX")]);
  assert.equal(paired.size, 0);
  assert.equal(alone.length, 1);
});

test("two sub-port rows of one stock: the lot is shown once, under the first", () => {
  const { paired, alone } = pairOptions(
    [stock("a", "TXXX", "a::TXXX::1"), stock("a", "TXXX", "a::TXXX::2")],
    [lot("a", "TXXX")]
  );
  assert.deepEqual([...paired.keys()], ["a::TXXX::1"]);
  assert.equal(alone.length, 0);
});

test("the key is the provider symbol, else the symbol", () => {
  assert.equal(exposureKey({ symbol: "abc", yf_symbol: "abc.bk" }), "ABC.BK");
  assert.equal(exposureKey({ symbol: "abc", yf_symbol: null }), "ABC");
});

test("the heaviest is by size, so a short can be it", () => {
  assert.equal(heaviest([]), null);
  assert.equal(heaviest(undefined), null);
  assert.equal(
    heaviest([
      { key: "A", net: 30 },
      { key: "B", net: -90 },
      { key: "C", net: 60 },
    ])?.key,
    "B"
  );
});
