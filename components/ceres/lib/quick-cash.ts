// Recording money that moved, from any view (core/quick-cash.tsx: key M, the
// header icon, or a line typed in the search box).
//
// The user answers one question, "from where to where, how much, which day".
// Whether that is a deposit, a withdrawal, a transfer or a conversion follows
// from the two places, so nobody has to know which form or page it belongs to.

export const BANK = "bank";

export interface Place {
  /** "bank", an account ("finansia"), one of its wallets ("dime:SAVE") or of its
   *  sub-accounts ("finansia:1000001"). */
  id: string;
  label: string;
  currency: string;
  account: string | null;
  wallet: string | null;
  /** The sub-account's tag, "Finansia (1000001)": it heads the entry's note. */
  sub?: string;
  /** Baht that deposits, withdrawals and other accounts can reach. */
  main: boolean;
  balance: number | null;
  /** Days up to this one are closed: their entries are already in the balance. */
  lockedThrough: string | null;
  words: string[];
}

interface LedgerAccountLike {
  id: string;
  name: string;
  ledger_mode: string;
  wallets: { wallet: string; currency: string; is_default: number; broker_label?: string | null }[];
  balances: { wallet: string; balance: string; closed_through: string | null }[];
  sub_ports?: string[];
}

interface SummaryLike {
  base_currency?: string;
  accounts: {
    account: { id: string };
    cash_base: number;
    cash_opening_day?: string | null;
    sub_cash?: { balances: Record<string, number> } | null;
  }[];
}

export function placesOf(
  accounts: readonly LedgerAccountLike[],
  summary?: SummaryLike | null
): Place[] {
  const out: Place[] = [
    {
      id: BANK,
      label: "Bank",
      currency: "THB",
      account: null,
      wallet: null,
      main: false,
      balance: null,
      lockedThrough: null,
      words: ["bank", "outside", "ธนาคาร", "แบงก์", "แบงค์", "ข้างนอก"],
    },
  ];
  for (const a of accounts) {
    const held = summary?.accounts.find((s) => s.account.id === a.id);
    if (a.ledger_mode === "LEGACY" || !a.wallets.length) {
      const known = summary?.base_currency === "THB" ? held : undefined;
      const whole: Place = {
        id: a.id,
        label: a.name,
        currency: "THB",
        account: a.id,
        wallet: null,
        main: true,
        balance: known?.cash_base ?? null,
        lockedThrough: held?.cash_opening_day ?? null,
        words: [],
      };
      const subs = a.sub_ports ?? [];
      // Money sits in one sub-account, never in the account as such.
      if (subs.length < 2) out.push(whole);
      else
        for (const sub of subs) {
          const n = sub.slice(sub.lastIndexOf("(") + 1, -1);
          const balance = known?.sub_cash?.balances[n] ?? null;
          const words = [n.toLowerCase()];
          out.push({ ...whole, id: `${a.id}:${n}`, label: `${a.name} ${n}`, sub, balance, words });
        }
      continue;
    }
    const baht = a.wallets.filter((w) => w.currency === "THB");
    const main = baht.find((w) => w.is_default) ?? baht[0];
    // Baht first: it is the wallet that money comes in and goes out through.
    const wallets = [...a.wallets].sort(
      (x, y) => Number(y === main) - Number(x === main) || y.is_default - x.is_default
    );
    for (const w of wallets) {
      const b = a.balances.find((x) => x.wallet === w.wallet);
      const name = w.wallet.toLowerCase();
      out.push({
        id: `${a.id}:${w.wallet}`,
        label: w.broker_label || `${a.name} ${w.wallet}`,
        currency: w.currency,
        account: a.id,
        wallet: w.wallet,
        main: w === main,
        balance: b ? Number(b.balance) : 0,
        lockedThrough: b?.closed_through ?? null,
        words: [name, ...(WALLET_WORDS[name] ?? [])],
      });
    }
  }
  return out;
}

const WALLET_WORDS: Record<string, string[]> = {
  save: ["เซฟ", "ออม"],
  usd: ["dollar", "dollars", "ดอล", "ดอลลาร์", "ดอลล่าร์"],
};

// ── What is being recorded ───────────────────────────────────────────────────

type Side = "out" | "in";

export interface Draft {
  from: string;
  to: string;
  /** Plain numbers as typed. One currency: both hold the same amount. */
  out: string;
  in: string;
  /** The side the user typed last, kept when the two currencies part. */
  typed: Side;
  date: string;
}

export const blankDraft = (today: string): Draft => ({
  from: "",
  to: "",
  out: "",
  in: "",
  typed: "out",
  date: today,
});

/** A bank transfer slip dropped on the trade form, as a money entry. What the
 *  slip does not say stays empty for the user to pick. */
export function slipDraft(
  slip: {
    flow_type: "DEPOSIT" | "WITHDRAW" | null;
    account_id: string | null;
    date: string | null;
    amount: string | null;
  },
  places: readonly Place[]
): Draft {
  const amount = Math.abs(Number(slip.amount)) || 0;
  const mains = places.filter((p) => p.main && p.account === slip.account_id);
  const own = mains.length === 1 ? mains[0].id : "";
  const d = { ...blankDraft(slip.date ?? ""), out: amount ? String(amount) : "" };
  d.in = d.out;
  if (slip.flow_type === "DEPOSIT") return { ...d, from: BANK, to: own };
  if (slip.flow_type === "WITHDRAW") return { ...d, from: own, to: BANK };
  return d;
}

const placeOf = (places: readonly Place[], id: string) => places.find((p) => p.id === id);

/** Money changes currency on the way: what left and what arrived are two figures. */
export function twoAmounts(d: Draft, places: readonly Place[]): boolean {
  const from = placeOf(places, d.from);
  const to = placeOf(places, d.to);
  return !!from && !!to && from.currency !== to.currency;
}

function settle(d: Draft, places: readonly Place[]): Draft {
  const typed = d[d.typed];
  if (!twoAmounts(d, places)) return { ...d, out: typed, in: typed };
  if (d.out !== d.in) return d;
  return d.typed === "out" ? { ...d, in: "" } : { ...d, out: "" };
}

export function pickPlace(
  d: Draft,
  slot: "from" | "to",
  id: string,
  places: readonly Place[]
): Draft {
  return settle({ ...d, [slot]: d[slot] === id ? "" : id }, places);
}

export function typeAmount(d: Draft, side: Side, value: string, places: readonly Place[]): Draft {
  const next = { ...d, [side]: value, typed: side };
  return twoAmounts(d, places) ? next : { ...next, out: value, in: value };
}

export type MoveKind = "deposit" | "withdraw" | "transfer" | "wallets";

/** What moving money between two places is, or why it cannot be recorded in one go. */
export function moveKind(
  from: Place,
  to: Place,
  places: readonly Place[]
): { kind: MoveKind } | { reason: string } {
  if (from.id === to.id) return { reason: "Pick two different places" };
  if (from.account && from.account === to.account)
    return { kind: from.sub ? "transfer" : "wallets" };
  const stuck = [from, to].find((p) => p.account && !p.main);
  if (stuck) {
    const main = places.find((p) => p.account === stuck.account && p.main);
    return {
      reason: main
        ? `${stuck.label} is reached through ${main.label}: record that step first`
        : `${stuck.label} has no baht wallet`,
    };
  }
  if (from.id === BANK) return { kind: "deposit" };
  return { kind: to.id === BANK ? "withdraw" : "transfer" };
}

/** Baht per dollar of a conversion; null when it is not one, or not typed yet. */
export function impliedRate(d: Draft, places: readonly Place[]): number | null {
  if (!twoAmounts(d, places)) return null;
  const [out, into] = [Number(d.out), Number(d.in)];
  if (!(out > 0 && into > 0)) return null;
  return placeOf(places, d.from)?.currency === "THB" ? out / into : into / out;
}

/** Why it cannot be saved yet: the first thing missing, or null. */
export function problemOf(d: Draft, places: readonly Place[], today: string): string | null {
  const from = placeOf(places, d.from);
  const to = placeOf(places, d.to);
  if (!from) return "Pick where the money left";
  if (!to) return "Pick where the money went";
  const move = moveKind(from, to, places);
  if ("reason" in move) return move.reason;
  if (!(Number(d.out) > 0))
    return twoAmounts(d, places) ? "Type the amount sent" : "Type the amount";
  if (!(Number(d.in) > 0)) return "Type the amount received";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(d.date)) return "Pick the day";
  if (d.date > today) return "That day has not come yet";
  const locked = [from, to].find((p) => p.lockedThrough && d.date <= p.lockedThrough);
  if (locked)
    return `${locked.label} was matched with the broker up to ${locked.lockedThrough}. Its balance already includes anything before that, so there is nothing to record`;
  return null;
}

/** Worth a second look, but never in the way of saving. */
export function doubtsOf(
  d: Draft,
  places: readonly Place[],
  marketRate?: number | null
): { short: Place | null; rate: "far" | null } {
  const from = placeOf(places, d.from);
  const left = from?.balance == null ? null : from.balance - Number(d.out || 0);
  const rate = impliedRate(d, places);
  return {
    short: from && left != null && Number(d.out) > 0 && left < -0.005 ? from : null,
    // A bank's spread is under 1 %; past 5 % a digit is wrong or the sides are swapped.
    rate: rate && marketRate && Math.abs(rate / marketRate - 1) > 0.05 ? "far" : null,
  };
}

export interface Write {
  url: string;
  method: "POST" | "DELETE";
  body?: Record<string, unknown>;
}

export function writeOf(d: Draft, places: readonly Place[], requestId: string): Write | null {
  const from = placeOf(places, d.from);
  const to = placeOf(places, d.to);
  if (!from || !to) return null;
  const move = moveKind(from, to, places);
  if ("reason" in move) return null;
  if (move.kind === "wallets")
    return {
      url: "/api/v2/ledger/events/move",
      method: "POST",
      body: {
        account_id: from.account,
        from_wallet: from.wallet,
        to_wallet: to.wallet,
        amount: d.out,
        to_amount: twoAmounts(d, places) ? d.in : null,
        trade_date: d.date,
        request_id: requestId,
      },
    };
  if (move.kind === "transfer")
    return {
      url: "/api/v2/portfolio/cash/transfer",
      method: "POST",
      body: {
        from_account_id: from.account,
        to_account_id: to.account,
        ...(from.sub && { from_sub_port: from.sub }),
        ...(to.sub && { to_sub_port: to.sub }),
        amount: Number(d.out),
        date: d.date,
        request_id: requestId,
      },
    };
  const deposit = move.kind === "deposit";
  const own = deposit ? to : from;
  return {
    url: "/api/v2/portfolio/cash",
    method: "POST",
    body: {
      account_id: own.account,
      ...(own.sub && { note: own.sub }),
      flow_type: deposit ? "DEPOSIT" : "WITHDRAW",
      amount: Number(d.out),
      date: d.date,
      request_id: requestId,
    },
  };
}

/** Taking back what was just saved, from the server's answer to it. */
export function undoOf(answer: Record<string, unknown>): Write | null {
  const events = answer.events as { id?: string }[] | undefined;
  if (events?.[0]?.id)
    return {
      url: `/api/v2/ledger/events/${events[0].id}/reverse`,
      method: "POST",
      body: { reason: "Undone right after it was recorded" },
    };
  const id = (answer.ids as string[] | undefined)?.[0] ?? answer.id;
  return typeof id === "string" ? { url: `/api/v2/portfolio/cash/${id}`, method: "DELETE" } : null;
}

// ── Reading a typed line ─────────────────────────────────────────────────────

const VERBS: [RegExp, "deposit" | "withdraw" | "move"][] = [
  [/^(ฝาก|deposit$)/, "deposit"],
  [/^(ถอน|withdraw$)/, "withdraw"],
  [/^(โอน|แลก|ย้าย|transfer$|convert$)/, "move"],
];
/** Also tickers or words of company names: a command only when an amount follows. */
const SHY_VERBS = /^(move|cash|money|เงิน)$/;

const verbOf = (word: string) => VERBS.find(([re]) => re.test(word))?.[1] ?? null;

function wordsOf(text: string): string[] {
  const thai = "\\u0E01-\\u0E3A\\u0E40-\\u0E5B"; // the block without ฿
  return text
    .toLowerCase()
    .replace(new RegExp(`([${thai}])(?=[a-z0-9+฿$])`, "g"), "$1 ")
    .replace(new RegExp(`([a-z0-9฿$])(?=[${thai}])`, "g"), "$1 ")
    .replace(/→|->|=>/g, " to ")
    .split(/\s+/)
    .filter(Boolean);
}

export function isQuickCash(text: string): boolean {
  const [first, ...rest] = wordsOf(text);
  if (!first) return false;
  return verbOf(first) !== null || (SHY_VERBS.test(first) && rest.some((w) => /\d/.test(w)));
}

const MONTHS: [string, string][] = [
  ["jan", "ม.ค"],
  ["feb", "ก.พ"],
  ["mar", "มี.ค"],
  ["apr", "เม.ย"],
  ["may", "พ.ค"],
  ["jun", "มิ.ย"],
  ["jul", "ก.ค"],
  ["aug", "ส.ค"],
  ["sep", "ก.ย"],
  ["oct", "ต.ค"],
  ["nov", "พ.ย"],
  ["dec", "ธ.ค"],
];
const monthOf = (word: string | undefined) =>
  word ? MONTHS.findIndex(([en, th]) => word.startsWith(en) || word.startsWith(th)) + 1 : 0;

const iso = (y: number, m: number, d: number) =>
  `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

function realDay(y: number, m: number, d: number): string | null {
  const t = new Date(Date.UTC(y, m - 1, d));
  return t.getUTCMonth() === m - 1 && t.getUTCDate() === d ? iso(y, m, d) : null;
}

/** 69, 2569, 26 and 2026 are one year; none given = the latest such day. */
function dayOf(d: number, m: number, year: string | undefined, today: string): string | null {
  const now = Number(today.slice(0, 4));
  if (!year) {
    const day = realDay(now, m, d);
    return day && day > today ? realDay(now - 1, m, d) : day;
  }
  const n = Number(year);
  if (year.length === 4) return realDay(n > 2400 ? n - 543 : n, m, d);
  const [ce, be] = [2000 + n, 2500 + n - 543];
  return realDay(Math.abs(ce - now) <= Math.abs(be - now) ? ce : be, m, d);
}

function daysBefore(today: string, n: number): string {
  const t = new Date(`${today}T00:00:00Z`);
  t.setUTCDate(t.getUTCDate() - n);
  return t.toISOString().slice(0, 10);
}

export const yesterdayOf = (today: string) => daysBefore(today, 1);

/**
 * "แลก 2000 usd save 67800 เมื่อวาน" → a filled form. What it cannot tell is
 * left empty for the user to pick, never guessed.
 */
export function readLine(text: string, places: readonly Place[], today: string): Draft {
  const words = wordsOf(text);
  const verb = verbOf(words[0] ?? "") ?? "move";
  const d = blankDraft(today);
  const amounts: { at: number; value: string }[] = [];
  const named: { at: number; place: Place; slot: "from" | "to" | null; money: boolean }[] = [];
  const accounts: { at: number; place: Place; slot: "from" | "to" | null }[] = [];
  let baht: number | null = null;
  let slot: "from" | "to" | null = null;

  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    if (/^(เมื่อวานซืน|วานซืน)/.test(w)) d.date = daysBefore(today, 2);
    else if (/^(เมื่อวาน|yesterday)/.test(w)) d.date = daysBefore(today, 1);
    else if (/^(วันนี้|today)/.test(w)) d.date = today;
    else if (/^\d{4}-\d{2}-\d{2}$/.test(w)) d.date = w;
    else if (/^\d{1,2}[/-]\d{1,2}([/-](\d{2}|\d{4}))?$/.test(w)) {
      const [day, month, year] = w.split(/[/-]/);
      d.date = dayOf(Number(day), Number(month), year, today) ?? "";
    } else if (/^\d{1,2}$/.test(w) && monthOf(words[i + 1])) {
      const year = /^(\d{2}|\d{4})$/.test(words[i + 2] ?? "") ? words[i + 2] : undefined;
      d.date = dayOf(Number(w), monthOf(words[i + 1]), year, today) ?? "";
      i += year ? 2 : 1;
    } else {
      // A sub-account's number is a name, not an amount.
      const sub = places.find((p) => p.sub && p.words.includes(w));
      if (sub) {
        named.push({ at: i, place: sub, slot, money: false });
        slot = null;
        continue;
      }
      const n = /^[+฿$-]*(\d[\d,]*(?:\.\d+)?)(฿|\$|usd|thb)?$/.exec(w);
      if (n) {
        amounts.push({ at: i, value: n[1].replaceAll(",", "") });
        if (n[2] === "usd" || w.includes("$")) named.push(...wallet("usd", i));
        else if (n[2] || w.includes("฿")) baht = i;
        continue;
      }
      if (/บาท|^(baht|thb)$/.test(w)) baht = i;
      if (/จาก/.test(w) || w === "from") slot = "from";
      else if (/เข้า|ไป|กลับ|เป็น/.test(w) || /^(to|into)$/.test(w)) slot = "to";
      const hit = wallet(w, i);
      if (hit.length) named.push(...hit);
      else {
        const p = places.find(
          (x) =>
            x.main &&
            w.length >= 3 &&
            (x.account === w || (x.wallet ? x.account : x.label)?.toLowerCase().startsWith(w))
        );
        if (!p) continue;
        // "finansia" with several sub-accounts: which one is for the user to pick.
        if (!p.sub) accounts.push({ at: i, place: p, slot });
      }
      slot = null;
    }
  }

  function wallet(w: string, at: number) {
    const hits = places.filter((p) => p.words.includes(w));
    // Two accounts with a wallet of that name: only the user can say which.
    if (hits.length !== 1) return [];
    return [{ at, place: hits[0], slot, money: hits[0].currency === "USD" }];
  }

  // "dime usd": the account's name belongs to the wallet beside it.
  for (const a of accounts)
    if (!named.some((n) => n.place.account === a.place.account)) named.push({ ...a, money: false });
  if (baht != null && named.length === 1 && named[0].money && verb === "move") {
    const main = places.find((p) => p.main && p.account === named[0].place.account);
    if (main) named.push({ at: baht, place: main, slot: null, money: true });
  }
  named.sort((a, b) => a.at - b.at);
  const said = named
    .filter((n, i) => named.findIndex((x) => x.place === n.place) === i)
    .slice(0, 2);

  if (said.length === 2) {
    const first = said[0].slot ?? (said[1].slot === "from" ? "to" : "from");
    d[first] = said[0].place.id;
    d[first === "from" ? "to" : "from"] = said[1].place.id;
  } else if (said.length === 1) {
    const own = verb === "deposit" ? "to" : verb === "withdraw" ? "from" : (said[0].slot ?? "to");
    d[own] = said[0].place.id;
  }
  if (verb === "deposit" && !d.from) d.from = BANK;
  if (verb === "withdraw" && !d.to) d.to = BANK;

  const sideOf = (p: Place): Side => (p.id === d.from ? "out" : "in");
  if (amounts.length >= 2 && twoAmounts(d, places)) {
    // The first figure goes with the place named first.
    const first = sideOf(said[0].place);
    d[first] = amounts[0].value;
    d[first === "out" ? "in" : "out"] = amounts[1].value;
    d.typed = first;
    return d;
  }
  if (amounts.length) {
    const { at, value } = amounts[0];
    // "2000 usd" and "save 67800": a currency follows its figure, a name leads it.
    const near = [...said].sort(
      (a, b) =>
        Math.abs(a.at - at) - Math.abs(b.at - at) ||
        Number(b.money && b.at > at) - Number(a.money && a.at > at)
    )[0];
    d.typed = near ? sideOf(near.place) : "out";
    d.out = value;
    d.in = value;
  }
  return settle(d, places);
}
