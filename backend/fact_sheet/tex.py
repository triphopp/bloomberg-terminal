"""The fact sheet's LaTeX: fonts, number formats, and the page template.

Fonts (XeLaTeX): Latin text and every number in Times New Roman, Thai in
Laksaman (TLWG — ships with TeX Live / MiKTeX `fonts-tlwg`). `ucharclasses`
switches font by script, so a Thai sentence with figures in it needs no markup:
the digits fall back to Times on their own. The same preamble is given to
matplotlib's PGF backend so chart text measures and prints in these fonts.

The template is filled by `<<KEY>>` substitution, not a template engine: every
value is formatted and escaped here before it goes in.
"""
from __future__ import annotations

from datetime import date
from typing import Iterable, Optional

LATIN_FONT = "Times New Roman"
THAI_FONT = "Laksaman"
THAI_SCALE = 1.15     # Laksaman is set small for its body size; 1.15 matches its x-height to Times

FONT_PREAMBLE = "\n".join([
    r"\usepackage{fontspec}",
    rf"\setmainfont{{{LATIN_FONT}}}[Ligatures=TeX]",
    rf"\newfontfamily\thaifont{{{THAI_FONT}}}[Script=Thai,Scale={THAI_SCALE}]",
    r"\usepackage[Latin,Thai]{ucharclasses}",
    r"\setTransitionsFor{Thai}{\thaifont}{\rmfamily}",
    r'\XeTeXlinebreaklocale "th"',
    r"\XeTeXlinebreakskip = 0pt plus 0.5pt",
])

TH_MONTH = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
            "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
MINUS = "−"
_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def esc(s: object) -> str:
    return "".join(_ESC.get(ch, ch) for ch in str(s))


def thdate(iso: Optional[str]) -> str:
    if not iso:
        return "—"
    d = date.fromisoformat(str(iso)[:10])
    return f"{d.day} {TH_MONTH[d.month - 1]} {d.year + 543}"


def pct(v: Optional[float], dp: int = 2, sign: bool = True) -> str:
    if v is None:
        return r"\na{}"
    s = f"{v:+,.{dp}f}" if sign else f"{v:,.{dp}f}"
    return s.replace("-", MINUS) + r"\%"


def num(v: Optional[float], dp: int = 2) -> str:
    if v is None:
        return r"\na{}"
    return f"{v:,.{dp}f}".replace("-", MINUS)


def ratio(v: Optional[float], dp: int = 2) -> str:
    if v is None:
        return r"\na{}"
    if abs(v) < 0.5 * 10 ** -dp:
        v = 0.0          # never print "−0.00"
    return f"{v:.{dp}f}".replace("-", MINUS)


def rows(lines: Iterable[Iterable[str]]) -> str:
    return "\n".join(" & ".join(cells) + r" \\" for cells in lines)


def fill(template: str, values: dict[str, str]) -> str:
    out = template
    for k, v in values.items():
        out = out.replace(f"<<{k}>>", v)
    if "<<" in out and ">>" in out[out.index("<<"):]:
        missing = out[out.index("<<"): out.index(">>", out.index("<<")) + 2]
        raise ValueError(f"template value not filled: {missing}")
    return out


TEMPLATE = r"""\documentclass[10pt,twocolumn]{article}
\usepackage[a4paper,left=15mm,right=15mm,top=16mm,bottom=15mm,columnsep=6mm,headsep=4mm,footskip=9mm]{geometry}
<<FONTS>>
\usepackage{pgf,booktabs,tabularx,array,xcolor,float,caption,titlesec,fancyhdr,lastpage,enumitem,ragged2e}
\linespread{1.08}
\definecolor{todo}{HTML}{9A3412}
\definecolor{ink2}{HTML}{555555}
\captionsetup{font=small,labelfont=bf,labelsep=period,skip=3pt,justification=raggedright,singlelinecheck=true}
\raggedbottom
\captionsetup[table]{position=top}
\renewcommand{\figurename}{รูปที่}
\renewcommand{\tablename}{ตารางที่}
\titleformat{\section}{\normalfont\large\bfseries}{\thesection}{0.6em}{}
\titlespacing*{\section}{0pt}{6pt plus 2pt}{2pt}
\setlength{\parindent}{0pt}
\setlength{\parskip}{3pt}
\setlength{\floatsep}{6pt}
\setlength{\textfloatsep}{8pt}
\renewcommand{\arraystretch}{1.1}
\newcommand{\na}{\textcolor{ink2}{N/A}}
\newcommand{\todo}[1]{\textcolor{todo}{\textit{[#1]}}}
\newcolumntype{R}{>{\raggedleft\arraybackslash}X}
\setlist{nosep,leftmargin=1.2em}
\pagestyle{fancy}
\fancyhf{}
\renewcommand{\headrulewidth}{0.4pt}
\fancyhead[L]{\small ceres \textendash{} Fund Fact Sheet}
\fancyhead[R]{\small <<SCOPE>> \textbar{} ข้อมูล ณ <<AS_OF_TH>>}
\fancyfoot[C]{\parbox{\textwidth}{\centering
{\scriptsize\color{ink2} ผลการดำเนินงานในอดีตมิได้เป็นสิ่งยืนยันถึงผลการดำเนินงานในอนาคต
\textperiodcentered{} ไม่ใช่หนังสือชี้ชวนที่ยื่นต่อ ก.ล.ต. และไม่ใช่คำแนะนำการลงทุน
\textperiodcentered{} สร้างโดย ceres <<BUILT_TH>>}\\[1pt]
{\small หน้า \thepage{} จาก \pageref{LastPage}}}}
\begin{document}
\RaggedRight
\twocolumn[{
\begin{center}
{\LARGE\bfseries หนังสือชี้ชวนส่วนข้อมูลกองทุน (Fund Fact Sheet)}\\[4pt]
{\large <<SCOPE>>}\\[2pt]
{\normalsize ข้อมูล ณ วันที่ <<AS_OF_TH>> \quad\textperiodcentered\quad สกุลเงินฐาน THB<<DEMO>>}
\end{center}
\vspace{-2pt}
\begin{quote}\small
\textbf{นโยบายและกลยุทธ์การลงทุน.} <<POLICY>>
\end{quote}
\vspace{4pt}
}]

\section{ข้อมูลทั่วไป}
\begin{table}[H]\small
\caption{ข้อมูลกองทุน}
\begin{tabularx}{\columnwidth}{@{}lR@{}}
\toprule
<<FACTS>>
\bottomrule
\end{tabularx}
\end{table}

\section{ผลการดำเนินงาน}
ดัชนีผลตอบแทนแบบถ่วงน้ำหนักด้วยเวลา (TWR) ซึ่งหักเงินเข้า--ออกของแต่ละวันแล้ว เริ่มที่ 100 ณ <<START_TH>>
เทียบกับดัชนีชี้วัดที่แปลงเป็นเงินบาท (รูปที่~\ref{fig:growth} และตารางที่~\ref{tab:periods})

\begin{figure}[H]
\centering\input{growth.pgf}
\caption{มูลค่าของเงินลงทุน 100 บาท<<EST_CAPTION>>}\label{fig:growth}
\end{figure}

\begin{table}[H]\small
\caption{ผลตอบแทนย้อนหลัง (\%)}\label{tab:periods}
\begin{tabularx}{\columnwidth}{@{}lRRR@{}}
\toprule
ช่วงเวลา & พอร์ต & ดัชนีชี้วัด & ส่วนต่าง \\
\midrule
<<PERIODS>>
\bottomrule
\end{tabularx}\\[2pt]
{\footnotesize\color{ink2} ช่วงที่ยาวกว่า 1 ปีแสดงเป็นอัตราต่อปี; N/A = ประวัติยังไม่ครอบคลุมช่วงนั้น}
\end{table}

\begin{table}[H]\small
\caption{ผลตอบแทนรายปีปฏิทิน (\%)}
\begin{tabularx}{\columnwidth}{@{}lRRR@{}}
\toprule
ปี & พอร์ต & ดัชนีชี้วัด & ส่วนต่าง \\
\midrule
<<CALENDAR>>
\bottomrule
\end{tabularx}
\end{table}

\begin{figure}[H]
\centering\input{monthly.pgf}
\caption{ผลตอบแทนรายเดือนปี <<YEAR_TH>><<PARTIAL_MONTH>>}
\end{figure}

\section{ความเสี่ยง}
\begin{figure}[H]
\centering\input{drawdown.pgf}
\caption{ระดับที่ต่ำกว่าจุดสูงสุดเดิม (drawdown)}
\end{figure}

\begin{table}[H]\small
\caption{สถิติความเสี่ยง}
\begin{tabularx}{\columnwidth}{@{}lRR@{}}
\toprule
 & พอร์ต & ดัชนีชี้วัด \\
\midrule
<<RISK>>
\bottomrule
\end{tabularx}\\[2pt]
{\footnotesize\color{ink2} คำนวณจากผลตอบแทนรายวัน <<N_DAYS>> วัน คูณ $\sqrt{252}$ เป็นรายปี;
อัตราผลตอบแทนที่ไม่มีความเสี่ยง <<RF>> (<<RF_SRC>>)}
\end{table}

\section{การลงทุน}
\begin{figure}[H]
\centering\input{alloc_asset.pgf}
\caption{สัดส่วนตามประเภททรัพย์สิน}
\end{figure}

\begin{figure}[H]
\centering\input{alloc_sector.pgf}
\caption{สัดส่วนตามกลุ่มอุตสาหกรรม}
\end{figure}

\begin{table}[H]\small
\caption{5 อันดับทรัพย์สินที่ลงทุน}
\begin{tabularx}{\columnwidth}{@{}rXlR@{}}
\toprule
 & หลักทรัพย์ & ประเภท & \% NAV \\
\midrule
<<TOP5>>
\bottomrule
\end{tabularx}
\end{table}

\section{ค่าใช้จ่ายและการหมุนเวียน}
\begin{table}[H]\small
\caption{ปี <<YEAR_TH>> ถึงวันที่ข้อมูล}
\begin{tabularx}{\columnwidth}{@{}lR@{}}
\toprule
<<COSTS>>
\bottomrule
\end{tabularx}\\[2pt]
{\footnotesize\color{ink2} PTR = min(ซื้อ, ขาย) ÷ NAV เฉลี่ย นับเฉพาะหุ้นและ ETF;
TER = ค่าธรรมเนียมซื้อขายที่บันทึกไว้ ÷ NAV เฉลี่ย}
\end{table}

\section{กำไรขาดทุนที่รับรู้แล้ว}
\begin{figure}[H]
\centering\input{realized.pgf}
\caption{กำไรขาดทุนที่รับรู้แล้วรายเดือน ปี <<YEAR_TH>>}
\end{figure}
<<TRADE_STATS>>

\section{หมายเหตุเกี่ยวกับข้อมูล}
\begin{itemize}\small
<<NOTES>>
\end{itemize}
\end{document}
"""
