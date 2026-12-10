"""Build a fund fact sheet PDF (XeLaTeX) from the book's data.

    python backend/scripts/fact_sheet.py                       # last month-end, personal book
    python backend/scripts/fact_sheet.py --as-of latest        # up to the newest NAV point
    python backend/scripts/fact_sheet.py --as-of 2026-11-30 --account fund:<id>
    python backend/scripts/fact_sheet.py --list

Output: FACT_SHEET_DIR, else <app data>/fact-sheets/ (never inside the repo).
Policy text, risk level, benchmark: <out>/profile.json (keys: policy, risk_level,
benchmark, dividend_policy, fx_hedge) — what is missing prints as a placeholder.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(HERE / ".env")

from fact_sheet import FactSheetError, build, list_sheets  # noqa: E402
from fact_sheet.metrics import last_month_end  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--as-of", default="month-end",
                    help="YYYY-MM-DD, 'month-end' (last month's end, default) or 'latest'")
    ap.add_argument("--account", default=None, help="scope: empty/all = personal book, fund:<id>, or an account id")
    ap.add_argument("--benchmark", default=None, help="Yahoo symbol (default: profile.json, else SPY)")
    ap.add_argument("--out", default=None, help="output folder (outside the repository)")
    ap.add_argument("--final", action="store_true", help="drop the 'ฉบับทดลอง' mark")
    ap.add_argument("--list", action="store_true", help="list the sheets already built")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        if a.list:
            for s in list_sheets(a.out):
                print(f"{s['as_of']}  {s['scope']:<20} {s['file']}")
            return 0
        if a.as_of == "month-end":
            as_of = last_month_end(date.today())
        elif a.as_of == "latest":
            as_of = date.today()
        else:
            as_of = date.fromisoformat(a.as_of)
        res = build(as_of=as_of, account_id=a.account, benchmark=a.benchmark, out_dir=a.out, demo=not a.final)
    except (FactSheetError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(res["pdf"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
