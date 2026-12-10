"""Paper-style figures for the fact sheet, written as PGF so LaTeX sets their text.

Each figure is saved as `.pgf` and `\\input` by the document: tick numbers come
out in Times New Roman and Thai labels in Laksaman, at the document's own size,
because the document typesets them. Figures are drawn at the width they are
placed at (one column of the two-column page) — never scaled after.

Style is the journal one: a full frame, ticks inward on all four sides, thin
lines, no grid, legend without a frame. Colours are the validated pair of the
app (portfolio #257de0, benchmark #f47230); the benchmark is also dashed, so the
two lines differ in print and for colour-blind readers.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from .tex import FONT_PREAMBLE, TH_MONTH

BLUE, ORANGE, RED, GREY = "#257de0", "#f47230", "#ec4647", "#7f7f7f"
COL_W = 3.40          # inches — one column of the page (`\columnwidth`, see template)
TEXT_PT = 8


def _plt():
    import matplotlib
    matplotlib.use("pgf", force=True)
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "pgf.texsystem": "xelatex", "pgf.rcfonts": False, "pgf.preamble": FONT_PREAMBLE,
        "font.family": "serif", "font.size": TEXT_PT, "axes.labelsize": TEXT_PT,
        "legend.fontsize": TEXT_PT - 0.5, "xtick.labelsize": TEXT_PT - 0.5, "ytick.labelsize": TEXT_PT - 0.5,
        "axes.linewidth": 0.5, "axes.grid": False, "axes.spines.top": True, "axes.spines.right": True,
        "xtick.direction": "in", "ytick.direction": "in", "xtick.top": True, "ytick.right": True,
        "xtick.major.size": 3, "ytick.major.size": 3, "xtick.minor.size": 1.5, "ytick.minor.size": 1.5,
        "xtick.major.width": 0.5, "ytick.major.width": 0.5, "xtick.minor.width": 0.4, "ytick.minor.width": 0.4,
        "ytick.minor.visible": True, "lines.linewidth": 1.0, "legend.frameon": False,
        # fixed outer size: the figure is exactly one column wide, never widened by its labels
        "legend.handlelength": 1.8, "figure.constrained_layout.use": True,
        "figure.constrained_layout.h_pad": 0.02, "figure.constrained_layout.w_pad": 0.02,
        "hatch.linewidth": 0.4,
    })
    return plt


def _month_fmt(dates_are_numbers: bool = True):
    import matplotlib.dates as mdates
    from matplotlib.ticker import FuncFormatter

    def f(x, _):
        d = mdates.num2date(x) if dates_are_numbers else x
        return TH_MONTH[d.month - 1]
    return FuncFormatter(f)


def _thai_xlabels(ax, rotate: bool = False) -> None:
    """Thai month labels sit on one baseline (an upper vowel must not push a label down)."""
    if rotate:
        for t in ax.get_xticklabels():
            t.set_rotation(90)
            t.set_rotation_mode("anchor")
            t.set_ha("right")
            t.set_va("center")
        return
    ax.tick_params(axis="x", which="major", pad=TEXT_PT + 2.5)
    for t in ax.get_xticklabels():
        t.set_va("baseline")


def _pct_axis(ax, dp: int = 0):
    from matplotlib.ticker import FuncFormatter
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.{dp}f}".replace("-", "−")))


def growth(path: Path, dates: list[date], port: list[float], bench: list, est_until: str | None,
           bench_label: str) -> None:
    plt = _plt()
    import matplotlib.dates as mdates
    f, ax = plt.subplots(figsize=(COL_W, 1.95))
    if est_until and date.fromisoformat(est_until) > dates[0]:
        ax.axvspan(dates[0], min(date.fromisoformat(est_until), dates[-1]), color="#ececec", lw=0, zorder=0)
        ax.text(0.015, 0.04, "NAV สร้างย้อนหลัง", transform=ax.transAxes, color=GREY, fontsize=TEXT_PT - 1)
    if any(v is not None for v in bench):
        ax.plot(dates, [float("nan") if v is None else v for v in bench], color=ORANGE, ls=(0, (4, 1.5)),
                lw=0.9, label=bench_label, zorder=2)
    ax.plot(dates, port, color=BLUE, label="พอร์ต", zorder=3)
    ax.axhline(100, color="black", lw=0.4, zorder=1)
    ax.set_ylabel("ดัชนี (ฐาน 100)")
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=range(1, 13, 2) if len(dates) > 160 else range(1, 13)))
    ax.xaxis.set_major_formatter(_month_fmt())
    ax.set_xlim(dates[0], dates[-1])
    _thai_xlabels(ax)
    ax.legend(loc="upper left")
    f.savefig(path)
    plt.close(f)


def drawdown(path: Path, dates: list[date], dd: list[float], max_pct: float, trough: str) -> None:
    plt = _plt()
    import matplotlib.dates as mdates
    f, ax = plt.subplots(figsize=(COL_W, 1.3))
    ax.fill_between(dates, dd, 0, color=BLUE, alpha=0.18, lw=0)
    ax.plot(dates, dd, color=BLUE, lw=0.8)
    t = date.fromisoformat(trough)
    ax.annotate(f"{max_pct:.2f}%".replace("-", "−"), (t, max_pct), xytext=(-4, 0),
                textcoords="offset points", ha="right", va="center", fontsize=TEXT_PT - 0.5)
    ax.set_ylabel("ต่ำกว่าจุดสูงสุด (%)")
    _pct_axis(ax)
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=range(1, 13, 2) if len(dates) > 160 else range(1, 13)))
    ax.xaxis.set_major_formatter(_month_fmt())
    ax.set_xlim(dates[0], dates[-1])
    _thai_xlabels(ax)
    ax.set_ylim(min(dd) * 1.15 if min(dd) < 0 else -1, 0.5)
    f.savefig(path)
    plt.close(f)


def monthly(path: Path, months: list[dict], bench_label: str) -> None:
    plt = _plt()
    f, ax = plt.subplots(figsize=(COL_W, 1.75))
    x = list(range(len(months)))
    w = 0.38
    has_b = any(m.get("bench_pct") is not None for m in months)
    ax.bar([i - (w / 2 if has_b else 0) for i in x], [m["pct"] or 0 for m in months], w, color=BLUE,
           label="พอร์ต", lw=0)
    if has_b:
        ax.bar([i + w / 2 for i in x], [m.get("bench_pct") or 0 for m in months], w, color="white",
               edgecolor=ORANGE, hatch="//////", lw=0.5, label=bench_label)
    ax.axhline(0, color="black", lw=0.4)
    ax.set_xticks(x, [TH_MONTH[int(m["month"][5:]) - 1] for m in months])
    ax.tick_params(axis="x", which="both", top=False, length=0)
    ax.set_xlim(-0.6, len(months) - 0.4)
    _thai_xlabels(ax, rotate=True)
    ax.set_ylabel("ผลตอบแทน (%)")
    _pct_axis(ax)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, borderaxespad=0.2)
    f.savefig(path)
    plt.close(f)


def hbars(path: Path, items: list[tuple[str, float]], height: float) -> None:
    plt = _plt()
    f, ax = plt.subplots(figsize=(COL_W, height))
    labels = [k for k, _ in items][::-1]
    vals = [v for _, v in items][::-1]
    ys = list(range(len(vals)))
    ax.barh(ys, vals, color=BLUE, height=0.6, lw=0)
    for i, v in enumerate(vals):
        ax.text(v + max(vals) * 0.015, i, f"{v:.1f}".replace("-", "−"), va="center",
                fontsize=TEXT_PT - 0.5)
    ax.set_yticks(ys, labels)
    ax.tick_params(axis="y", which="both", length=0, right=False)
    ax.yaxis.set_minor_locator(plt.NullLocator())
    ax.set_xlim(min(0, min(vals) * 1.1), max(vals) * 1.18)
    ax.set_xlabel("% ของ NAV")
    f.savefig(path)
    plt.close(f)


def realized(path: Path, by_month: list[dict]) -> None:
    plt = _plt()
    f, ax = plt.subplots(figsize=(COL_W, 1.55))
    vals = [float(r.get("pnl") or 0) / 1000 for r in by_month]
    ax.bar(range(len(vals)), vals, 0.62, color=[BLUE if v >= 0 else RED for v in vals], lw=0)
    ax.axhline(0, color="black", lw=0.4)
    ax.set_xticks(range(len(vals)), [TH_MONTH[int(r["month"][5:7]) - 1] for r in by_month])
    ax.tick_params(axis="x", which="both", top=False, length=0)
    ax.set_xlim(-0.6, len(vals) - 0.4)
    _thai_xlabels(ax, rotate=True)
    ax.set_ylabel("พันบาท")
    _pct_axis(ax)
    f.savefig(path)
    plt.close(f)
