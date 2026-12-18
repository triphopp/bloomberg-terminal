"""Writes research-empirical-analysis/01_reversal_orderflow.ipynb (cells only)."""
import sys
from pathlib import Path

import nbformat as nbf

out = Path(sys.argv[1])
nb = nbf.v4.new_notebook()
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
C = []
md = lambda s: C.append(nbf.v4.new_markdown_cell(s.strip("\n")))  # noqa: E731
code = lambda s: C.append(nbf.v4.new_code_cell(s.strip("\n")))  # noqa: E731

md(r"""
# สัญญาณกลับตัว × Order Flow — พฤติกรรมของ flow เปลี่ยนไปอย่างไรรอบรูปแบบกลับตัวแต่ละแบบ

**คำถาม:** เมื่อราคาทำรูปแบบกลับตัว (จุดกลับตัว swing, double top/bottom, key reversal, climax, breakout ที่ล้มเหลว)
order flow ก่อนและหลังจุดนั้นหน้าตาเป็นอย่างไร — แรงซื้อ/ขายเชิงรุก (delta), sweep, สัดส่วนนอกตลาด (off-exchange),
volume — และแต่ละรูปแบบต่างกันอย่างไร

**ข้อมูล:** ทุก print ของ SIP (ทุกตลาด รวม TRF/ADF) ผ่าน Alpaca, เซ็นฝั่งด้วย NBBO quote rule (Lee–Ready ที่ midpoint,
tick rule ถ้าไม่มี quote) — ไฟล์ session ใน `backend/cache/sip_prints/` (`backend/sip_prints.py`) ย่อเป็นแท่ง 5 นาที

**การคำนวณ:** รูปแบบ, feature รายแท่ง, profile รอบ event และสถิติแบบ cluster ตาม session ทำใน Rust
(`bt_native.evstudy`, ผ่าน `backend/analytics/evstudy.py` — มี Python twin ที่ให้ผลตรงกันทุกบิต)
ไฟล์นี้แค่ดึงข้อมูลที่เก็บไว้ จัดตาราง และวาดรูป (`orderflow_reversals.py`)

> งานวิจัย ไม่ใช่สัญญาณซื้อขาย — ไม่มีต้นทุน ไม่มีจุดเข้า/ออก และเปรียบเทียบหลายสิบคู่ในไฟล์เดียว
""")

md(r"""
## นิยามรูปแบบ (กลไก ไม่ใช่สายตา)

ทุกรูปแบบมี **anchor** (แท่งที่เป็นจุดสุดขั้ว) และ **entry** (แท่งที่รู้ว่ารูปแบบเกิดแล้ว) ·
ทิศ (dir) = ทางที่ราคา "ควร" กลับ: −1 หลังยอด, +1 หลังก้น · ไม่มีอะไรข้าม session

| รูปแบบ | นิยาม | anchor → entry |
|---|---|---|
| **PIVOT** | แท่ง p สูง (ต่ำ) กว่า k=3 แท่งก่อนหน้าเคร่งครัด และไม่ต่ำกว่า k แท่งหลัง | p → p+3 |
| **DOUBLE** | pivot ที่ระดับห่างจาก pivot ชนิดเดียวกันก่อนหน้า (≤ 24 แท่ง) ไม่เกิน 0.25 × ช่วงแท่งเฉลี่ยของวัน และไม่มีแท่งระหว่างกลางแตะระดับนั้น | p2 → p2+3 |
| **KEY** | key reversal bar: ทำ high ใหม่ของ 12 แท่งล่าสุด แต่ปิดต่ำกว่าแท่งก่อน (กลับด้านสำหรับ low) | i → i |
| **CLIMAX** | ปิดทางเดียวกัน 3 แท่งติด, ระยะรวม ≥ 2.5 × \|Δclose\| เฉลี่ยของวัน, แท่งสุดท้ายของ run หรือแท่งนี้ volume ≥ 1.5 × เฉลี่ยของวันถึงตอนนั้น, แล้วแท่งนี้ปิดสวน | i → i |
| **FAILED** | ปิดทะลุ high/low ของ 12 แท่ง (1 ชม.) แล้วปิดกลับเข้ากรอบภายใน 3 แท่ง | แท่งที่ล้ม |

CLIMAX ตั้งเกณฑ์ไว้ที่ run 4 / 3× / 2× ก่อน แล้วได้แค่ 5 event ใน 43 session จึงคลายเป็น 3 / 2.5× / 1.5× เพื่อให้มีจำนวนพอ —
เปลี่ยนเพราะจำนวน ไม่ได้ดูผลตอบแทน แต่ควรถือว่าเกณฑ์นี้ถูกเลือกหลังเห็นข้อมูลแล้ว

**Feature รายแท่ง** (signed ด้วย dir เพื่อให้ "ไปทางกลับตัว" เป็นบวกทั้งยอดและก้น):
- `delta` = (buy − sell) ÷ (buy + sell) ของแท่ง — แรงเชิงรุกสุทธิ
- `cvd` = delta สะสมตั้งแต่เปิดตลาด ÷ volume เฉลี่ยต่อแท่ง (อ่านเทียบกับค่าที่ anchor)
- `sweep` = (sweep ซื้อ − sweep ขาย) ÷ volume — ความรีบ (intermarket sweep, condition F)
- `off` = สัดส่วน volume นอกตลาด (ไม่ signed)
- `rvol` = volume ÷ เฉลี่ยของวันถึงแท่งนั้น (ไม่ signed)
- `lmid` = ราคา NBBO mid ตอนปิดแท่ง (bp เทียบ anchor) — ใช้ mid ไม่ใช่ราคา print สุดท้าย เพราะ print เด้งระหว่าง bid/ask

**ทำความสะอาดก่อนหารูปแบบ:** SIP มี print นอกตลาดราคาหลุดโลกที่ไม่มี condition code บอก (เช่น LLY 2026-12-16 14:55
odd-lot บน TRF ที่ 1,439.75 ขณะตลาดอยู่ 1,334) — print เดียวสร้าง high ปลอมและ pivot ปลอม ·
ไส้แท่งที่ยาวเกิน 8 × ช่วงแท่ง median ของ session ถูกตัดกลับมาที่ตัวแท่ง (`clean_wicks`, ค่าดิบเก็บไว้ใน `high_raw`/`low_raw`)
""")

code(r"""
%matplotlib inline
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path

import orderflow_reversals as R
from analytics import evstudy as es

# ── ตั้งค่า ────────────────────────────────────────────────────────────────
SYMBOLS = ["IXG", "LLY", "COST", "NVDA", "AAPL", "SPY"]   # ตัวที่ยังไม่มีไฟล์จะได้ 0 session
INTERVAL = 5          # นาทีต่อแท่ง
N_DAYS = 20           # session ล่าสุดต่อตัว
PULL = False          # True = ดึง session ที่ขาดจาก Alpaca (ช้า และแชร์โควตากับ backend ที่รันอยู่)
PARAMS = es.Params(pivot_k=3, double_lookback=24, double_tol=0.25, key_lookback=12,
                   climax_run=3, climax_move=2.5, climax_rvol=1.5, break_lookback=12, fail_bars=3)
HORIZONS = (1, 3, 6, 12)
FIG = Path("output/figures"); FIG.mkdir(parents=True, exist_ok=True)
pd.set_option("display.precision", 2)

ds = R.build(SYMBOLS, INTERVAL, N_DAYS, PARAMS, HORIZONS, pull=PULL)
print(f"engine={ds.engine} · {len(ds.day):,} bars · {ds.n_sessions} sessions · {len(ds.ev['anchor']):,} events"
      f" · {ds.cleaned} wicks cut back (stray prints, see clean_wicks)")
""")

md("## 1. ข้อมูลที่ใช้")
code(r"""
cov = pd.DataFrame(ds.session, columns=["symbol", "day"]).groupby("symbol")["day"].agg(["count", "min", "max"])
cov.columns = ["sessions", "first", "last"]
cov["bars"] = pd.Series(ds.sym).map(dict(enumerate(ds.symbols))).value_counts()
cov
""")

md(r"""
## 2. จำนวน event และผลตอบแทนหลัง entry

ผลตอบแทน (bp) วัดจาก entry บน NBBO mid ไปทางที่รูปแบบบอก (บวก = กลับตัวจริง) · `t` ใช้ SE แบบ cluster ตาม session ·
`up` = สัดส่วน event ที่ผลตอบแทน > 0
""")
code(r"""
summary = pd.DataFrame(R.summary_table(ds)).set_index("pattern")
cols = ["events", "tops", "bottoms", "sessions"] + [f"{k}{h}" for h in HORIZONS for k in ("fwd", "t", "up")]
summary[cols]
""")

md(r"""
## 3. Order flow รอบแต่ละรูปแบบ (event-time profile)

แต่ละเส้น = ค่าเฉลี่ยของ event ทั้งหมดของรูปแบบนั้น ณ แต่ละแท่งเทียบกับ anchor (0 = แท่งสุดขั้ว), แถบจาง = ±1.96 SE (cluster ตาม session) ·
เส้นประเทา = แท่งสุ่ม (ไม่มีรูปแบบ, ทิศสุ่ม) ไว้เป็นฐานเทียบ

**วิธีอ่าน (ค่าถูก signed ด้วยทิศกลับตัว):** ก่อน 0 ค่าติดลบ = flow ไหลไปตามเทรนด์เดิม (เช่นซื้อดันขึ้นสู่ยอด) ·
หลัง 0 ค่าเป็นบวก = flow หันไปทางกลับตัว · เส้นที่กลับจากลบเป็นบวกเร็วและแรง = flow เปลี่ยนข้างชัด
""")
code(r"""
fig = R.plot_profiles(ds)
fig.savefig(FIG / "01_profiles.png", dpi=130)
plt.show()
""")

md(r"""
## 4. Delta แต่ละแท่ง — เทียบทุกรูปแบบในภาพเดียว

ส้ม = แรงเชิงรุกไปทางเทรนด์เดิม (สวนการกลับตัว) · ฟ้า = ไปทางกลับตัว · เทา = สมดุล · เส้นดำสองเส้นล้อมแท่ง anchor
""")
code(r"""
fig = R.plot_delta_heatmap(ds)
fig.savefig(FIG / "02_delta_heatmap.png", dpi=130)
plt.show()
""")

md(r"""
## 5. Flow เปลี่ยนไปเท่าไร: หลัง (+1…+6) ลบ ก่อน (−6…−1)

ต่อ event: เฉลี่ย feature 6 แท่งหลัง anchor ลบ 6 แท่งก่อน แล้วเฉลี่ยข้าม event (SE cluster ตาม session) · แท่งเทา = แท่งสุ่ม
""")
code(r"""
fig = R.plot_window_change(ds)
fig.savefig(FIG / "03_window_change.png", dpi=130)
plt.show()

rows = []
ra, rd = R.random_anchors(ds, 3000)
for f in ("delta", "sweep", "off", "rvol", "cvd"):
    for name in list(R.PATTERNS) + ["random"]:
        if name == "random":
            r = R.window_change(ds, f, ra, rd, ds.day[ra])
        else:
            m = R.pattern_mask(ds, name)
            r = R.window_change(ds, f, ds.ev["anchor"][m], ds.ev["dir"][m], ds.ev["day"][m])
        rows.append({"feature": f, "pattern": name, **r})
change = pd.DataFrame(rows).set_index(["feature", "pattern"])
change
""")

md(r"""
## 6. Flow แยกผล: กลับตัวจริงต่างกันไหม

- **Divergence เข้าสู่จุดสุดขั้ว** — ใน 6 แท่งก่อน anchor ถ้า cvd ไหล *สวน* เทรนด์เดิม (ราคาขึ้นทำยอดแต่ขายสุทธิ = แรงซื้อเชิงรุกไม่ยืนยัน)
  เรียกว่า diverged; ถ้า flow ดันไปตามเทรนด์ = confirmed
- **Delta ของแท่ง entry** — แท่งที่รู้ว่ารูปแบบเกิด flow ของมันหันไปทางกลับตัวแล้วหรือยัง

เทียบผลตอบแทน 6 แท่งหลัง entry ระหว่างสองฝั่ง (ทึบ = ฝั่งแรก, จาง = ฝั่งสอง)
""")
code(r"""
fig = R.plot_splits(ds, h=6)
fig.savefig(FIG / "04_splits.png", dpi=130)
plt.show()

rows = []
for name in R.PATTERNS:
    for label, fn in (("divergence", R.divergence_split), ("entry delta", R.flip_split)):
        r = fn(ds, name, h=6)
        rows.append({"pattern": name, "split": label, "n_1": r["n1"], "n_0": r["n0"], "mean_1": r["m1"],
                     "mean_0": r["m0"], "diff": r["diff"], "se": r["se"], "t": r["t"], "sessions": r["days"]})
splits = pd.DataFrame(rows).set_index(["pattern", "split"])
splits
""")

md(r"""
## 7. ตัวอย่างจริง — หนึ่งภาพต่อรูปแบบ

เลือก event **ล่าสุด** ที่มีหน้าต่าง ±20 แท่งครบใน session เดียวกัน (เลือกตามวันที่ ไม่ได้เลือกจากผลลัพธ์) ·
แท่งเทียน = OHLC จาก trade, เส้นเทา = NBBO mid · เส้นทึบ = anchor, เส้นจุด = entry ·
แผงล่าง: delta ต่อแท่ง (ฟ้าซื้อ/ส้มขาย), cvd, sweep imbalance (แท่ง) + สัดส่วนนอกตลาด (เส้นเทา)
""")
for name in ("PIVOT", "DOUBLE", "KEY", "CLIMAX", "FAILED"):
    code(rf"""
i = R.example_event(ds, "{name}")
if i is None:
    print("{name}: no event with a full window")
else:
    fig = R.plot_example(ds, i)
    fig.savefig(FIG / "05_example_{name.lower()}.png", dpi=130)
    plt.show()
""")

md(r"""
## 8. สรุปตัวเลขอัตโนมัติ (คำนวณจากตารางด้านบน)

ติดธงเฉพาะค่าที่ |t| ≥ 3 — ไฟล์นี้เปรียบเทียบ > 60 คู่ ที่ 5% จะมี "มีนัยสำคัญ" โดยบังเอิญหลายคู่
""")
code(r"""
flags = []
for (f, name), r in change.iterrows():
    if r["t"] is not None and np.isfinite(r["t"]) and abs(r["t"]) >= 3 and name != "random":
        flags.append(f"flow change  {name:7s} {f:6s} {r['pre']:+.3f} → {r['post']:+.3f}  (t {r['t']:+.1f}, n {int(r['n'])})")
for (name, split), r in splits.iterrows():
    if r["t"] is not None and np.isfinite(r["t"]) and abs(r["t"]) >= 3:
        flags.append(f"return split {name:7s} {split:12s} diff {r['diff']:+.1f} bp (t {r['t']:+.1f})")
for name, r in summary.iterrows():
    for h in HORIZONS:
        t = r[f"t{h}"]
        if t is not None and np.isfinite(t) and abs(t) >= 3:
            flags.append(f"return       {name:7s} {h:2d} bars  {r[f'fwd{h}']:+.1f} bp (t {t:+.1f})")
print("\n".join(flags) if flags else "nothing at |t| ≥ 3")
""")

md(r"""
## 9. ข้อสังเกต ณ 2026-12-18 (เขียนหลังรันครั้งแรก — ตัวเลขด้านบนอัปเดตเมื่อรันใหม่ ข้อความนี้ไม่อัปเดตตาม)

ข้อมูลรอบนี้: IXG 19 · LLY 19 · COST 5 · SPY 1 session (NVDA/AAPL ยังดึงไม่เสร็จ) — แท่ง 5 นาที ~3,300 แท่ง, ~1,100 event,
ตัดไส้ปลอม 38 แท่ง · IXG เป็น ETF สภาพคล่องต่ำ น้ำหนักจึงมาจาก IXG กับ LLY เกือบทั้งหมด

1. **FAILED — flow ไหลเข้าไปในจุดทะลุก่อนล้ม (คนติดกับ)** ใน 6 แท่งก่อนล้ม delta เอนไปทางที่ทะลุ (signed −0.09) และ sweep
   ไล่ไปทางเดียวกัน (−0.05) → หลังล้ม delta กลับมาใกล้ 0 (เปลี่ยน +0.07, t 2.8) · ทิศเดียวกันทั้ง 3 ตัว
   (LLY −0.05 t −5.2, IXG −0.14, COST −0.04) — สม่ำเสมอที่สุดในชุดนี้ ·
   ผลตอบแทนหลังล้ม: +1.4 bp แท่งแรก (t 2.1) แล้วจางหาย; ฝั่งที่ flow ตอน entry หันไปทางกลับตัวแล้วดีกว่า +5.8 bp ที่ 6 แท่ง (t 1.5)
2. **KEY — volume พุ่งที่แท่ง key แต่ราคาไม่กลับ** rvol 0.95 → 1.39 (t 4.5) และราคาหลัง entry ไปทาง *เดิม*
   −8.5 bp ที่ 12 แท่ง (t −3.5) — สองค่านี้เท่านั้นที่ผ่าน |t| ≥ 3 · บนแท่ง 5 นาที key reversal ดูเป็นแรงซื้อ/ขายไล่ราคามากกว่าจุดกลับ
3. **DOUBLE — แรงเชิงรุกสวนไปก่อนถึงยอด/ก้นที่สอง?** delta signed +0.06 (t 2.2) ทั้งก่อนและหลัง — แต่มาจาก IXG
   ตัวเดียว (+0.15 t 3.2) ส่วน LLY ทิศตรงข้าม (−0.02 t −2.1) และ COST −0.06 → ไม่สม่ำเสมอ ยังสรุปไม่ได้
4. **PIVOT** — flow รอบ swing ทั่วไปแทบไม่ต่างจากแท่งสุ่ม; หลังจุดกลับมี sweep และ volume เพิ่มเล็กน้อย (t 2.9, 2.5)
5. **CLIMAX** — 19 event น้อยเกินจะอ่าน (ตัดออกจากภาพเฉลี่ย) · สัดส่วนนอกตลาดลดลงหลัง climax (−0.10, t −2.6) น่าตามต่อ
6. **Off-exchange share แทบไม่เปลี่ยนรอบรูปแบบไหนเลย** (CLIMAX/KEY ลดเล็กน้อย) — dark pool ไม่ได้ "รู้ก่อน" ในข้อมูลชุดนี้

ทุกข้อเป็นสมมติฐานให้ทดสอบซ้ำบนหุ้นอื่น/ช่วงเวลาอื่น — ไฟล์นี้เปรียบเทียบหลายสิบคู่
(ลำดับถัดไป: NVDA/AAPL/SPY ครบ 20 session, แท่ง 15 นาที, แยกยอด/ก้น, แยกช่วงเวลาในวัน)
""")

md(r"""
## 10. ข้อจำกัด

- **ตัวอย่างเล็ก:** หุ้น/ETF ไม่กี่ตัว ~20 session ต่อตัว — แนวโน้มในภาพเป็นข้อสังเกตเบื้องต้น ต้องทดสอบซ้ำกับหุ้นอื่น/ช่วงอื่น
  (เพิ่มใน `SYMBOLS` แล้ว `PULL=True` ตอนที่ backend ไม่ได้ดึงอยู่)
- **รูปแบบซ้อนกัน:** DOUBLE ทุกตัวเป็น PIVOT ด้วย, KEY/FAILED มักเกิดที่ PIVOT — profile ของแต่ละแบบไม่เป็นอิสระต่อกัน
- **PIVOT/DOUBLE รู้ช้า 3 แท่ง:** profile วางที่ anchor (จุดสุดขั้ว) จึง "เห็น" 3 แท่งหลังก่อนรูปแบบจะยืนยัน —
  ส่วน +1…+3 ของสองแบบนี้มี selection โดยนิยาม (ราคาต้องไม่ทำจุดใหม่) ผลตอบแทนวัดจาก entry จึงไม่มี look-ahead
- **การเซ็นฝั่งเป็นการประมาณ:** quote rule บน timestamp ของ SIP; print นอกตลาดรายงานช้าได้ถึง 10 วินาที → ฝั่งของมันอ่อนที่สุด
- **ไม่มีต้นทุน spread/ค่าธรรมเนียม** และไม่ใช่กลยุทธ์ — เป็นการอธิบายพฤติกรรม flow
- รูป/ไฟล์ที่ execute แล้วมาจากข้อมูล SIP — อย่า commit ผลลัพธ์ (repo เป็น public); `output/` ถูก gitignore ไว้แล้ว
""")

nb.cells = C
nbf.write(nb, out)
print("wrote", out)
