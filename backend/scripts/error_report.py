"""
What went wrong, one block per problem, the most serious first (logs/errors.jsonl).

    python backend/scripts/error_report.py                  # last 24 h
    python backend/scripts/error_report.py --hours 168 --trace
    python backend/scripts/error_report.py --match stock    # the group or the message holds "stock"
    python backend/scripts/error_report.py --vendor         # also what vendors and the network did

Our own problems come first. What a vendor caused is one line of counts unless
--vendor: logs/upstream.jsonl (upstream_report.py) is the place for it.

Reading, counting and layout are the Rust kernel's (`bt_native.errlog.report`).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import error_log  # noqa: E402
import native_ext  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--match", default="")
    ap.add_argument("--vendor", action="store_true")
    ap.add_argument("--trace", action="store_true", help="our frames of each traceback (the file has all)")
    ap.add_argument("--file", type=Path, default=error_log.LOG_PATH)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        print(error_log.kernel().report(str(args.file), time.time(), args.hours, args.match,
                                        args.vendor, args.trace))
    except native_ext.NativeUnavailable as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
