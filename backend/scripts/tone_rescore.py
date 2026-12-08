"""Score the archived NEWS headlines with a tone model (news_archive.rescore).

    python backend/scripts/tone_rescore.py                 # active model, finished days not yet scored
    python backend/scripts/tone_rescore.py --list          # models, their ids, days scored
    python backend/scripts/tone_rescore.py --model lm-moves --day 2026-12-04 --today --force
    python backend/scripts/tone_rescore.py --compare lm-moves other-model --day 2026-12-05

Writes `scores/<model_id>/<day>.jsonl.gz` (and `models/<model_id>.json`) under the
Drive folder when it is mounted, else `backend/cache/news-tone/`. The backend scores
finished days for the active model by itself every hour; this is for a new model,
a day still in progress, or a comparison.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

import news_archive  # noqa: E402
import tone_models  # noqa: E402


def _list() -> None:
    base = news_archive._score_base()
    print(f"archive: {base}")
    print(f"raw days: {', '.join(news_archive.raw_days()) or '-'}")
    for name in tone_models.names():
        m = tone_models.get(name)
        mid = m.model_id()
        folder = base / "scores" / mid
        days = sorted(p.name.split(".")[0] for p in folder.iterdir()) if folder.is_dir() else []
        flag = " (active)" if m is tone_models.active() else ""
        print(f"{name}{flag}: {mid} ready={m.ready()} scored={len(days)} days"
              + (f" [{days[0]} .. {days[-1]}]" if days else ""))


def _compare(a: str, b: str, days: list[str]) -> None:
    ma, mb = tone_models.get(a), tone_models.get(b)
    for name, m in ((a, ma), (b, mb)):
        if not m.ready():
            sys.exit(f"{name} is not ready")
    pairs: Counter = Counter()
    for day in days or news_archive.raw_days():
        seen = set()
        for r in news_archive.read_day("raw", day):
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            pairs[(ma.score(r["title"]).label, mb.score(r["title"]).label)] += 1
    total = sum(pairs.values())
    same = sum(n for (x, y), n in pairs.items() if x == y)
    print(f"{total} headlines · same label {same} ({same / total:.1%})" if total else "no headlines")
    labels = tone_models.LABELS
    print(f"{a:>12} \\ {b}  " + "  ".join(f"{y:>5}" for y in labels))
    for x in labels:
        print(f"{x:>12}     " + "  ".join(f"{pairs[(x, y)]:>5}" for y in labels))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default=None, help="model name (default: the active one)")
    ap.add_argument("--day", action="append", default=[], help="UTC day, repeatable (default: all)")
    ap.add_argument("--today", action="store_true", help="also score days not over yet")
    ap.add_argument("--force", action="store_true", help="rewrite days already scored")
    ap.add_argument("--list", action="store_true", help="models and what they have scored")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), help="label agreement of two models")
    args = ap.parse_args()
    if args.list:
        return _list()
    if args.compare:
        return _compare(*args.compare, args.day)
    model = tone_models.get(args.model) if args.model else None
    res = news_archive.rescore(model, args.day or None, force=args.force, include_today=args.today)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if not res.get("ready"):
        sys.exit(1)


if __name__ == "__main__":
    main()
