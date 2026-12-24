"""Replay option chains through the code that serves the options pages.

    python backend/scripts/chain_replay.py check             every scenario against its expected answer
    python backend/scripts/chain_replay.py check --days 5    + the last 5 saved sessions must make sense
    python backend/scripts/chain_replay.py accept NAME --why "..."   the new answer is right: expect it
    python backend/scripts/chain_replay.py pin SPY 2026-12-17 --name spy-opex --why "..." [--slot open]
    python backend/scripts/chain_replay.py export NAME --as new-name --symbol TXYZ   altered copy for the repo
    python backend/scripts/chain_replay.py list | status

Run `check` before and after a change to the options code (the files: chain_canary.CODE).
Exit 1 = a scenario answers differently, with what moved and by how much. A difference you
meant is accepted with a reason; one you did not mean is the bug.

It needs no market and no request: the chain, the clock, the rate and the dividends all
come from the file. So it proves the arithmetic on chains we have met — not that Yahoo
still answers. That is the live check (chain_canary.py): after an edit the honest report
is "passes the replay, waiting for the live check" until `status` says verified.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import random
import sys
from pathlib import Path
from typing import Any, Iterator

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

#: Absolute room per kind of number. The Rust kernels and their Python twins agree to less
#: than this; a changed model does not.
TOLERANCE = {"ivPct": 0.05, "atmIvPct": 0.05, "rmseIvPct": 0.05, "ivMid": 2e-5, "ivBid": 2e-5, "ivAsk": 2e-5,
             "worstGapW": 1e-6}
RELATIVE = 2e-5
#: Where a curve bottoms out is known less well than how low: near its lowest point it is flat.
FLAT_POINT, FLAT_RELATIVE = (".minimum.", ".maximum."), 1e-3
#: Not an answer: which engine ran, how long it took, wording. The fit's raw parameters are
#: left out too — two fits of one curve trade them against each other; the curve is compared.
SKIP = {"engine", "elapsedMs", "parameters", "freshness", "readAt", "note", "why"}


def run(doc: dict, saved: str) -> dict:
    """What the options routes answer for one saved chain."""
    from fastapi import HTTPException

    import chain_store
    from routers import options

    symbol, session = doc["symbol"], doc["session"]
    european = options.option_inputs.is_european(symbol)
    steps = options.american_iv_engine.DEFAULT_STEPS

    def call(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except HTTPException as exc:
            return {"refused": exc.status_code, "detail": str(exc.detail)}

    def part(answer: dict, keys: tuple) -> dict:
        return answer if "refused" in answer else {k: answer[k] for k in keys if k in answer}

    listed = chain_store.expirations(doc)
    per = {}
    for expiry in listed:
        chain = call(options.get_options_chain, symbol, expiry, saved)
        row = {"chain": part(chain, ("spot", "quotes", "ivMid", "atmStrike", "pcRatio", "callOI", "putOI", "asOf"))}
        if "refused" not in chain and not european:
            row["americanIv"] = part(call(options.american_iv, symbol, expiry, steps, saved),
                                     ("timeYears", "forward", "residualYield", "priced", "notes", "dividends"))
        per[expiry] = row
    # One expiry in full — the shape the page receives; the TypeScript tests read it too.
    shown = next((e for e in listed if chain_store.slice_for(doc, e) and e > session), listed[0])
    return {
        "symbol": symbol, "session": session, "shown": shown, "expiries": per,
        "chain": call(options.get_options_chain, symbol, shown, saved),
        "americanIv": None if european else call(options.american_iv, symbol, shown, steps, saved),
        "ivMinimum": call(options.iv_minimum, symbol, min_days=2, max_days=400, max_expiries=10,
                          range_pct=30, include=None, saved=saved),
        "surface": call(options.get_options_surface, symbol, saved),
        "gex": part(call(options.options_gex, symbol, max_dte=60, refresh=False, sign="convention",
                         cells=False, saved=saved),
                    ("available", "spot", "net", "gross", "zeroGamma", "callWall", "putWall", "ivFilled",
                     "skippedOi", "quotedShare")),
    }


def plain(value: Any) -> Any:
    """As JSON has it: what is compared is what a client receives."""
    return json.loads(json.dumps(value, default=lambda v: v.item() if hasattr(v, "item") else str(v)))


def differences(want: Any, got: Any, path: str = "") -> Iterator[tuple[str, Any, Any]]:
    key = path.rsplit(".", 1)[-1].split("[")[0]
    if isinstance(want, dict) and isinstance(got, dict):
        for k in sorted({*want, *got} - SKIP):
            at = f"{path}.{k}".lstrip(".")
            if (k in want) != (k in got):
                yield at, want.get(k, "(absent)"), got.get(k, "(absent)")
            else:
                yield from differences(want[k], got[k], at)
    elif isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            yield f"{path} (rows)", len(want), len(got)
            return
        for i, (a, b) in enumerate(zip(want, got)):
            yield from differences(a, b, f"{path}[{i}]")
    elif (isinstance(want, bool) or isinstance(got, bool)
          or not (isinstance(want, (int, float)) and isinstance(got, (int, float)))):
        if want != got:
            yield path, want, got
    elif abs(want - got) > max(TOLERANCE.get(key, 1e-9), max(abs(want), abs(got)) * (
            FLAT_RELATIVE if any(p in path for p in FLAT_POINT) else RELATIVE)):
        yield path, want, got


# ── expected answers ──────────────────────────────────────────────────────────

def expected_path(scenario: Path) -> Path:
    return scenario.with_name(scenario.name.replace(".json.gz", ".expected.json.gz"))


def load_expected(scenario: Path) -> dict | None:
    try:
        return json.loads(gzip.decompress(expected_path(scenario).read_bytes()))
    except (OSError, ValueError):
        return None


def write_expected(scenario: Path, answer: dict, why: str) -> None:
    body = json.dumps({"why": why, "answer": answer}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    target = expected_path(scenario)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(gzip.compress(body, mtime=0))
    os.replace(tmp, target)


def answer_of(name: str, path: Path) -> dict | None:
    import chain_store
    doc = chain_store.read_file(path)
    return None if doc is None else plain(run(doc, f"scenario:{name}"))


def check_scenario(name: str, path: Path) -> tuple[str, list]:
    answer, want = answer_of(name, path), load_expected(path)
    if answer is None:
        return "unreadable", []
    if want is None:
        return "no expected answer (accept it, or delete the file)", []
    diffs = list(differences(want["answer"], answer))
    return ("ok" if not diffs else "differs"), diffs


def check_session(symbol: str, session: str) -> list[str]:
    """A saved day has no expected answer; it must be readable and make sense."""
    import chain_canary
    import chain_store
    doc = chain_store.load(symbol, session)
    if not doc:
        return ["unreadable"]
    answer, found = run(doc, session), []
    for key in ("chain", "ivMinimum", "surface", "gex"):
        if "refused" in answer[key]:
            found.append(f"{key}: {answer[key]['detail']}")
    for expiry, row in answer["expiries"].items():
        t = (row.get("americanIv") or {}).get("timeYears")
        if t is not None and t <= 0:
            found.append(f"{expiry}: time to expiry {t}")
    if (doc.get("quotedShare") or 0) >= chain_store.GOOD_QUOTES and not (
            answer["ivMinimum"].get("fitted") or chain_canary.too_few_strikes(answer["ivMinimum"])):
        found.append("quotes are there and no expiry could be fitted")
    return found


# ── copies for the public repository ──────────────────────────────────────────

def altered(doc: dict, symbol: str, max_expiries: int = 6, band: float = 0.3, max_strikes: int = 60) -> dict:
    """A copy whose numbers are nobody's quotes: every price and strike times one factor, OI
    and volume redrawn, fewer expiries and strikes. A common factor leaves the IVs as they
    were, so the copy puts the same strain on the arithmetic."""
    rng = random.Random(f"ceres:{symbol}")
    f = round(rng.uniform(0.62, 1.48), 4)
    step = max(1, math.ceil(len(doc["slices"]) / max_expiries))
    out = {**doc, "symbol": symbol, "spot": round(doc["spot"] * f, 4), "device": "altered", "failed": [], "slices": []}
    for row in doc["slices"][::step][:max_expiries]:
        new = {"expiry": row["expiry"], "at": row["at"], "spot": round(row["spot"] * f, 4)}
        for key in ("calls", "puts"):
            s = row[key]
            keep = [i for i, k in enumerate(s["strike"]) if k and abs(k / row["spot"] - 1) <= band]
            keep = keep[:: max(1, math.ceil(len(keep) / max_strikes))]
            side: dict[str, Any] = {"root": symbol.strip("^")}
            for name, values in s.items():
                if name in ("root", "contract"):
                    continue
                picked = [values[i] for i in keep]
                if name in ("strike", "bid", "ask", "last", "change"):
                    picked = [None if v is None else round(v * f, 4) for v in picked]
                elif name in ("oi", "volume"):
                    picked = [None if v is None else int(v * rng.uniform(0.5, 1.5)) for v in picked]
                side[name] = picked
            new[key] = side
        out["slices"].append(new)
    if out.get("dividends"):
        out["dividends"] = {k: [{**d, "dividend": round(d["dividend"] * f, 6)} if d.get("dividend") else d
                                for d in rows] for k, rows in out["dividends"].items()}
    return out


# ── command line ──────────────────────────────────────────────────────────────

def _arguments() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("names", nargs="*")
    c.add_argument("--days", type=int, default=0, help="also replay this many saved sessions of every symbol")
    c.add_argument("--show", type=int, default=12, help="differences printed per scenario")
    a = sub.add_parser("accept")
    a.add_argument("names", nargs="+", help="scenario names, or ALL")
    a.add_argument("--why", required=True)
    p = sub.add_parser("pin")
    p.add_argument("symbol")
    p.add_argument("session")
    p.add_argument("--slot", default="last")
    p.add_argument("--name", required=True)
    p.add_argument("--why", required=True)
    e = sub.add_parser("export")
    e.add_argument("name")
    e.add_argument("--as", dest="target", required=True)
    e.add_argument("--symbol", required=True)
    sub.add_parser("list")
    sub.add_parser("status")
    return ap.parse_args()


def main() -> int:
    args = _arguments()
    sys.stdout.reconfigure(encoding="utf-8")        # a Windows console prints Thai notes as cp874
    os.environ["OPTIONS_CHAIN_STORE"] = "read"      # a replay never files a chain
    import chain_store

    if args.cmd == "status":
        import chain_canary
        print(json.dumps({"liveCheck": chain_canary.state(), "store": chain_store.status()}, indent=2))
        return 0
    known = dict(chain_store.scenarios())
    if args.cmd == "list":
        for name, path in known.items():
            doc = chain_store.read_file(path) or {}
            where = "repo" if path.parent == chain_store.REPO_SCENARIOS else "store"
            print(f"{name:24} {where:5} {doc.get('symbol', '?'):7} {doc.get('at', '?')}  {doc.get('why', '')}")
        return 0
    if args.cmd in ("pin", "export"):
        if args.cmd == "pin":
            name, why = args.name, args.why
            doc = chain_store.load(args.symbol, args.session, args.slot)
            path = chain_store.pin(doc, name, why) if doc else None
        else:
            name = args.target
            src = chain_store.read_file(known[args.name]) if args.name in known else None
            why = (src or {}).get("why", "")
            path = chain_store.pin(altered(src, args.symbol.upper()), name, why, chain_store.REPO_SCENARIOS) if src else None
        if path is None:
            print("Nothing saved under that name.")
            return 1
        write_expected(path, answer_of(name, path), why)
        print(f"{name}: kept. Its answer today is now the expected one — look at it once before trusting it.")
        return 0

    names = list(known) if not args.names or args.names == ["ALL"] else args.names
    if unknown := [n for n in names if n not in known]:
        print(f"Unknown: {', '.join(unknown)}")
        return 1
    if args.cmd == "accept":
        for name in names:
            write_expected(known[name], answer_of(name, known[name]), args.why)
            print(f"accepted {name}")
        return 0

    bad = 0
    for name in names:
        verdict, diffs = check_scenario(name, known[name])
        bad += verdict != "ok"
        tail = "" if verdict == "ok" else f" — {verdict}" + (f", {len(diffs)} values" if diffs else "")
        print(f"{'ok  ' if verdict == 'ok' else 'FAIL'} {name}{tail}")
        for path, want, got in diffs[: args.show]:
            print(f"       {path}: {want} → {got}")
    if args.days:
        for symbol in chain_store.targets():
            for session in list(chain_store.sessions(symbol))[: args.days]:
                found = check_session(symbol, session)
                bad += bool(found)
                print(f"{'FAIL' if found else 'ok  '} {symbol} {session}{' — ' + '; '.join(found[:3]) if found else ''}")
    print(f"\n{'All answers as expected' if not bad else f'{bad} to look at'}. "
          "Replay only: for the live check see `status` (it runs by itself after 10:15 ET).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
