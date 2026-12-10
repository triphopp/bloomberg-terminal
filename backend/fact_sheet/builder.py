"""Build one fact sheet: gather → figures → charts → LaTeX → PDF.

Output goes OUTSIDE the repository (the sheet is the book's own numbers and the
repo is public): `FACT_SHEET_DIR`, else `<app data>/fact-sheets/`. A folder
inside the repo is refused. Each build keeps its working folder
(`<as_of>_<scope>/`: the .tex, the .pgf figures, `metrics.json`, the LaTeX log)
and a copy of the PDF at the top: `fact-sheet_<scope>_<as_of>.pdf`.

What the user has not decided yet (policy, risk level, benchmark, dividend
policy) is read from `<out>/profile.json` when present and printed as a
visible placeholder otherwise — the sheet never makes it up.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from . import charts, collect, metrics
from .tex import FONT_PREAMBLE, TEMPLATE, esc, fill, num, pct, ratio, rows, thdate

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BENCHMARK = "SPY"
PERIOD_LABEL = {"YTD": "ตั้งแต่ต้นปี", "3M": "3 เดือน", "6M": "6 เดือน", "1Y": "1 ปี",
                "3Y": "3 ปี (ต่อปี)", "5Y": "5 ปี (ต่อปี)", "10Y": "10 ปี (ต่อปี)", "SI": "ตั้งแต่เริ่มนับ"}
RESIDUAL = "เงินสด ออปชัน และอื่นๆ"


class FactSheetError(RuntimeError):
    pass


def _inside_repo(p: Path) -> bool:
    try:
        p.resolve().relative_to(REPO_ROOT)
        return True
    except ValueError:
        return False


def output_root(override: Optional[str] = None) -> Path:
    raw = (override or os.getenv("FACT_SHEET_DIR", "")).strip()
    if raw:
        root = Path(raw).expanduser()
    else:
        root = default_root()
    if _inside_repo(root):
        raise FactSheetError(f"{root} is inside the repository — a fact sheet holds the book's numbers; "
                             "pick a folder outside it (FACT_SHEET_DIR)")
    root.mkdir(parents=True, exist_ok=True)
    return root


def default_root() -> Path:
    """<SYNC_DIR>/fact-sheets when the portfolio syncs through a cloud folder (every machine sees
    the same sheets, and the monthly job finds the other machine's sheet and builds nothing), else
    ~/Documents/ceres/fact-sheets. Never the app-data folder: the Microsoft Store Python redirects
    writes there into its own package cache, where neither xelatex nor Explorer can see them."""
    try:
        from sync.config import sync_dir
        shared = sync_dir()
    except Exception:  # noqa: BLE001 — no sync config is a normal machine
        shared = None
    if shared is not None and shared.is_dir():
        return shared / "fact-sheets"
    return Path.home() / "Documents" / "ceres" / "fact-sheets"


def scope_slug(scope: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", scope.replace("fund:", "fund-")).strip("-") or "all"


def pdf_name(scope: str, as_of: str, version: int = 1) -> str:
    v = f"_v{version}" if version > 1 else ""
    return f"fact-sheet_{scope_slug(scope)}_{as_of}{v}.pdf"


def next_version(root: Path, scope: str, as_of: str) -> int:
    """A sheet once written is never overwritten: a rebuild of the same month is the next version."""
    v = 1
    while (root / pdf_name(scope, as_of, v)).exists():
        v += 1
    return v


def load_profile(root: Path) -> dict:
    p = root / "profile.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("fact sheet: %s is not valid JSON — ignored", p)
        return {}


def xelatex() -> Optional[str]:
    return shutil.which("xelatex")


# ── figures beyond the NAV index ─────────────────────────────────────────────

def allocation(hold: dict, nav_now: float) -> dict:
    by_asset: dict[str, float] = {}
    by_sector: dict[str, float] = {}
    by_sym: dict[str, tuple[float, str]] = {}
    usd = 0.0
    for r in hold["rows"]:
        by_asset[r["asset"]] = by_asset.get(r["asset"], 0.0) + r["value"]
        sec = r["sector"].strip() or "ไม่ระบุ"
        if sec.upper() == "OTHER":
            sec = "ไม่ระบุ"
        by_sector[sec] = by_sector.get(sec, 0.0) + r["value"]
        v, _ = by_sym.get(r["symbol"], (0.0, r["asset"]))
        by_sym[r["symbol"]] = (v + r["value"], r["asset"])
        if r["currency"] != "THB":
            usd += r["value"]
    held = sum(by_asset.values())
    residual = nav_now - held
    asset = sorted(((k, v / nav_now * 100) for k, v in by_asset.items()), key=lambda x: -x[1])
    asset.append((RESIDUAL, residual / nav_now * 100))
    sec = sorted(by_sector.items(), key=lambda x: -x[1])
    sec_items = [(k, v / nav_now * 100) for k, v in sec[:7]]
    rest = sum(v for _, v in sec[7:])
    if rest:
        sec_items.append(("กลุ่มอื่นรวมกัน", rest / nav_now * 100))
    top = sorted(by_sym.items(), key=lambda x: -x[1][0])[:5]
    return {
        "asset": asset, "sector": sec_items,
        "top5": [(s, a, v / nav_now * 100) for s, (v, a) in top],
        "usd_pct": usd / nav_now * 100, "residual_pct": residual / nav_now * 100,
    }


def _notes(raw: dict, m: dict, alloc: dict, profile: dict) -> list[str]:
    nav = raw["nav"]
    out = ["ตัวเลขทั้งหมดคำนวณจากข้อมูลในระบบ ceres (PORT / ANALYTICS) ยังไม่ได้กระทบยอดกับ statement ของโบรกเกอร์"]
    est = nav.get("estimated_until")
    if est and est >= (m["start"] or ""):
        out.append(f"NAV ถึง {thdate(est)} สร้างย้อนหลังจากรายการซื้อขายและราคาปิด "
                   "หลังจากนั้นเป็นค่าที่บันทึกจริงรายวัน")
    if not profile.get("benchmark"):
        out.append(f"ดัชนีชี้วัดชั่วคราวคือ {esc(raw['benchmark'])} (ราคา ไม่รวมเงินปันผล) แปลงเป็นบาท "
                   "ยังไม่ได้เลือกให้ตรงกับนโยบาย ค่า Beta / Alpha / Tracking Error จึงยังใช้ตีความไม่ได้")
    if m["years"] < 1:
        out.append("ประวัติยังไม่ถึง 1 ปี: ผลตอบแทน 1/3/5/10 ปีแสดงเป็น N/A และไม่แสดงผลตอบแทนต่อปี")
    if raw["turnover"]["fees_blank"]:
        out.append(f"ค่าธรรมเนียมว่าง {raw['turnover']['fees_blank']} รายการในปีนี้ "
                   "TER จึงต่ำกว่าค่าจริง")
    h = raw["holdings"]
    if h["missing"]:
        out.append("ไม่มีราคาปิดของ " + esc(", ".join(h["missing"])) + " ณ วันที่ข้อมูล จึงไม่ได้นับในสัดส่วนการลงทุน")
    if h["stale"]:
        out.append("ราคาปิดเก่ากว่า 7 วัน: " + esc(", ".join(h["stale"])))
    out.append(f"``{RESIDUAL}'' = NAV หักมูลค่าหุ้นและ ETF ที่ถืออยู่ "
               f"({pct(alloc['residual_pct'], sign=False)} ของ NAV) — ยังแยกเงินสดกับมูลค่าออปชัน ณ วันในอดีตไม่ได้")
    return out


# ── build ────────────────────────────────────────────────────────────────────

def build(as_of: Optional[date] = None, account_id: Optional[str] = None,
          benchmark: Optional[str] = None, out_dir: Optional[str] = None, demo: bool = True) -> dict:
    """Make the PDF. Returns {pdf, workdir, metrics}. Raises FactSheetError with the reason."""
    exe = xelatex()
    if not exe:
        raise FactSheetError("xelatex not found — install TeX Live / MiKTeX (scripts/setup.sh step 5)")
    root = output_root(out_dir)
    profile = load_profile(root)
    as_of = as_of or date.today()
    benchmark = (benchmark or profile.get("benchmark") or DEFAULT_BENCHMARK).upper()

    raw = collect.gather(account_id, as_of, benchmark)
    pts = raw["nav"]["points"]
    if len(pts) < 2:
        raise FactSheetError(f"no NAV history on or before {as_of} for this scope")
    end = pts[-1]["date"][:10]
    m = metrics.compute(pts, float(raw["rf"].get("rate") or 0.0))
    nav_now = float(pts[-1]["nav"])
    alloc = allocation(raw["holdings"], nav_now)
    avg_nav = sum(float(p["nav"]) for p in pts if p["date"][:4] == end[:4]) / max(
        1, sum(1 for p in pts if p["date"][:4] == end[:4]))
    tf = raw["turnover"]
    ptr = min(tf["buys"], tf["sells"]) / avg_nav * 100 if avg_nav else None
    ter = tf["fees"] / avg_nav * 100 if avg_nav else None
    cap_flow = sum(float(p.get("capital_flow") or 0) for p in pts)

    version = next_version(root, raw["scope"], end)
    work = root / (f"{end}_{scope_slug(raw['scope'])}" + (f"_v{version}" if version > 1 else ""))
    work.mkdir(parents=True, exist_ok=True)
    # xelatex runs in a temp folder: a folder a sandboxed Python writes to may be invisible to it
    with tempfile.TemporaryDirectory(prefix="ceres-factsheet-") as tmpd:
        return _render(Path(tmpd), work, root, raw, m, alloc, profile, benchmark, end, nav_now,
                       avg_nav, tf, ptr, ter, cap_flow, demo, exe, version)


def _render(tmp: Path, work: Path, root: Path, raw: dict, m: dict, alloc: dict, profile: dict,
            benchmark: str, end: str, nav_now: float, avg_nav: float, tf: dict, ptr, ter,
            cap_flow: float, demo: bool, exe: str, version: int = 1) -> dict:
    pts = raw["nav"]["points"]

    # figures
    dts = [date.fromisoformat(p["date"][:10]) for p in pts]
    pi = [float(p["port_index"]) for p in pts]
    bi = [p.get("bench_index") for p in pts]
    blabel = f"{benchmark} (บาท)"
    charts.growth(tmp / "growth.pgf", dts, pi, bi if m["has_bench"] else [None] * len(bi),
                  raw["nav"].get("estimated_until"), blabel)
    dd = m["drawdown"]
    charts.drawdown(tmp / "drawdown.pgf", dts, dd["series"], dd["max_pct"], dd["trough"])
    year_months = [x for x in m["monthly"] if x["month"].startswith(end[:4])]
    charts.monthly(tmp / "monthly.pgf", year_months, blabel)
    charts.hbars(tmp / "alloc_asset.pgf", alloc["asset"], 0.24 * len(alloc["asset"]) + 0.4)
    charts.hbars(tmp / "alloc_sector.pgf", alloc["sector"], 0.2 * len(alloc["sector"]) + 0.4)
    realized_rows = raw["realized"]["by_month"]
    charts.realized(tmp / "realized.pgf", realized_rows or [{"month": end[:7], "pnl": 0}])

    # text
    P, B = m["periods"], m["bench_periods"]
    per_rows = []
    for k in metrics.PERIODS:
        if k in ("10Y",) and P[k] is None:
            continue
        lab = PERIOD_LABEL[k]
        if k == "SI" and m["years"] > 1:
            lab += " (ต่อปี)"
        diff = P[k] - B[k] if P[k] is not None and B[k] is not None else None
        per_rows.append([lab, pct(P[k]), pct(B[k]), pct(diff)])
    cal_rows = []
    for c in m["calendar"]:
        lab = str(c["year"] + 543) + (f"$^*$ (ถึง {thdate(c['to'])})" if c["partial"] else "")
        diff = c["pct"] - c["bench_pct"] if c["pct"] is not None and c.get("bench_pct") is not None else None
        cal_rows.append([lab, pct(c["pct"]), pct(c.get("bench_pct")), pct(diff)])
    r = m["risk"]
    rec = (f"{dd['recovery_days']} วัน" if dd["recovery_days"] is not None
           else ("ยังไม่ฟื้น" if dd["max_pct"] < 0 else "—"))
    risk_rows = [
        ["ความผันผวน (SD ต่อปี)", pct(r["sd"], sign=False), pct(r["bench_sd"], sign=False)],
        ["Maximum Drawdown", pct(dd["max_pct"]), pct(m["bench_max_dd"])],
        ["\\quad ช่วงที่ลดลง", "\\multicolumn{2}{r}{" + f"{thdate(dd['peak'])} -- {thdate(dd['trough'])}" + "}"],
        ["Recovering Period", rec, ""],
        ["Sharpe Ratio", ratio(r["sharpe"]), ""],
        ["Beta", ratio(r["beta"]), ""],
        ["Alpha (ต่อปี)", pct(r["alpha"]), ""],
        ["Tracking Error", pct(r["te"], sign=False), ""],
        ["Information Ratio", ratio(r["ir"]), ""],
    ]
    pol = profile.get("policy")
    facts = [
        ["วันเริ่มนับผลงาน", thdate(m["start"])],
        ["มูลค่าทรัพย์สินสุทธิ", f"{num(nav_now)} บาท"],
        ["ดัชนีชี้วัด", f"{esc(blabel)}" + ("" if profile.get("benchmark") else r" \todo{ชั่วคราว}")],
        ["ระดับความเสี่ยง", esc(profile["risk_level"]) if profile.get("risk_level") else r"\todo{ยังไม่กำหนด}"],
        ["นโยบายเงินปันผล", esc(profile["dividend_policy"]) if profile.get("dividend_policy") else r"\todo{ยังไม่กำหนด}"],
        ["ทรัพย์สินสกุล USD", f"{pct(alloc['usd_pct'], sign=False)} ของ NAV"],
        ["การป้องกันความเสี่ยง FX", esc(profile["fx_hedge"]) if profile.get("fx_hedge") else "ไม่มี"],
        ["เงินทุนสุทธิที่นำเข้าในช่วงข้อมูล", f"{num(cap_flow)} บาท"],
        ["การประเมินมูลค่า", "ราคาปิดรายวัน"],
    ]
    top_rows = [[f"{i + 1}.", esc(s), esc(a), f"{v:.2f}"] for i, (s, a, v) in enumerate(alloc["top5"])]
    cost_rows = [
        ["Portfolio Turnover Ratio (PTR)", pct(ptr, sign=False)],
        ["\\quad ซื้อ", f"{num(tf['buys'], 0)} บาท"],
        ["\\quad ขาย", f"{num(tf['sells'], 0)} บาท"],
        ["\\quad NAV เฉลี่ย", f"{num(avg_nav, 0)} บาท"],
        ["ค่าธรรมเนียมซื้อขายที่บันทึก", f"{num(tf['fees'])} บาท"],
        ["Total Expense Ratio (TER)", pct(ter, sign=False) + (r" \todo{ไม่ครบ}" if tf["fees_blank"] else "")],
    ]
    ts = raw["realized"]["stats"] or {}
    trade_stats = ""
    if ts.get("closed"):
        trade_stats = (f"ปิดสถานะ {ts.get('closed', 0)} รายการ ชนะ {ratio(ts.get('win_rate'), 1)}\\% "
                       f"Payoff ratio {ratio(ts.get('payoff'))} กำไรรวม {num(ts.get('total_win'), 0)} บาท "
                       f"ขาดทุนรวม {num(ts.get('total_loss'), 0)} บาท")
    partial_month = "" if dts[-1].month == 12 and dts[-1].day >= 24 or end[8:] >= "28" else \
        f" (เดือนสุดท้ายถึง {thdate(end)})"
    est = raw["nav"].get("estimated_until")
    notes = _notes(raw, m, alloc, profile)
    values = {
        "FONTS": FONT_PREAMBLE,
        "SCOPE": esc(raw["scope_name"]),
        "AS_OF_TH": thdate(end),
        "DEMO": r" \quad\textperiodcentered\quad \textcolor{todo}{ฉบับทดลอง}" if demo else "",
        "POLICY": esc(pol) if pol else r"\todo{ยังไม่กำหนด --- นโยบายการลงทุน สัดส่วนเป้าหมาย และกลยุทธ์ จะใส่เมื่อตัดสินขั้นนโยบาย (profile.json)}",
        "FACTS": rows(facts),
        "START_TH": thdate(m["start"]),
        "EST_CAPTION": (f" (พื้นสีเทา = NAV ที่สร้างย้อนหลังถึง {thdate(est)})"
                        if est and est >= (m["start"] or "") else ""),
        "PERIODS": rows(per_rows),
        "CALENDAR": rows(cal_rows) + ("\n\\midrule\n\\multicolumn{4}{@{}l}{\\footnotesize $^*$ ไม่เต็มปี} \\\\"
                                      if any(c["partial"] for c in m["calendar"]) else ""),
        "YEAR_TH": str(int(end[:4]) + 543),
        "PARTIAL_MONTH": partial_month,
        "RISK": rows(risk_rows),
        "N_DAYS": str(r["n"]),
        "RF": pct(float(raw["rf"].get("rate") or 0) * 100, sign=False),
        "RF_SRC": esc(raw["rf"].get("source") or ""),
        "TOP5": rows(top_rows),
        "COSTS": rows(cost_rows),
        "TRADE_STATS": trade_stats,
        "NOTES": "\n".join(f"\\item {n}" for n in notes),
        "BUILT_TH": thdate(date.today().isoformat()),
    }
    tex = fill(TEMPLATE, values)
    (tmp / "factsheet.tex").write_bytes(tex.encode("utf-8"))
    summary = {"scope": raw["scope"], "scope_name": raw["scope_name"], "as_of": end, "benchmark": benchmark,
               "nav": nav_now, "metrics": {k: v for k, v in m.items() if k != "drawdown"},
               "max_drawdown": {k: v for k, v in dd.items() if k != "series"},
               "allocation": alloc, "turnover": tf, "ptr_pct": ptr, "ter_pct": ter, "avg_nav": avg_nav,
               "rf": raw["rf"], "notes": notes, "built_at": datetime.now().isoformat(timespec="seconds")}
    (tmp / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str),
                                       encoding="utf-8")
    try:
        _compile(exe, tmp)
    finally:
        for f in tmp.iterdir():
            if f.suffix in (".tex", ".pgf", ".json", ".log", ".pdf"):
                shutil.copyfile(f, work / f.name)
    pdf = root / pdf_name(raw["scope"], end, version)
    shutil.copyfile(tmp / "factsheet.pdf", pdf)
    logger.info("fact sheet built: %s", pdf)
    return {"pdf": str(pdf), "workdir": str(work), "as_of": end, "scope": raw["scope"], "version": version}


def _compile(exe: str, work: Path) -> None:
    for _ in range(2):  # second pass resolves \ref and LastPage
        try:
            res = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", "factsheet.tex"],
                                 cwd=work, capture_output=True, timeout=600)
        except subprocess.TimeoutExpired as e:
            raise FactSheetError("xelatex timed out after 600 s") from e
        if res.returncode != 0:
            log = (work / "factsheet.log")  # copied out by the caller's finally
            tail = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else ""
            err = [ln for ln in tail.splitlines() if ln.startswith("!")]
            raise FactSheetError("xelatex failed: " + (err[0] if err else f"exit {res.returncode}")
                                 + " — see factsheet.log in the sheet's folder")


def list_sheets(out_dir: Optional[str] = None) -> list[dict]:
    root = output_root(out_dir)
    out = []
    for p in sorted(root.glob("fact-sheet_*.pdf"), reverse=True):
        m = re.match(r"fact-sheet_(.+)_(\d{4}-\d{2}-\d{2})(?:_v(\d+))?\.pdf$", p.name)
        if m:
            out.append({"file": p.name, "scope": m.group(1), "as_of": m.group(2),
                        "version": int(m.group(3) or 1), "bytes": p.stat().st_size})
    return out
