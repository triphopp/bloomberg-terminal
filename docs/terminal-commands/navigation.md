# Navigation, Settings & Info Commands

พิมพ์ในช่องค้นหา (`/` หรือ `Ctrl+K`) แล้วกด `Enter`

---

## Navigation Commands

| Command | ไปที่ | ปุ่มลัด | คู่มือ |
|---------|------|---------|--------|
| `MKT` | Watchlist, กราฟ, STRUCTURE, MARKET MONITOR | `1` | [market](../guide/market.md) |
| `NEWS` | ข่าวรายหุ้น, ข่าวมหภาค, ผลสำรวจ, Polymarket | `2` | [news](../guide/news.md) |
| `BOND` | Yield, credit, การออกหุ้นกู้ | `3` `b` | [bonds](../guide/bonds.md) |
| `OPTIONS` · `options(NVDA)` | IV, expected move, gamma, chain | `4` `Shift+O` | [options](../guide/options.md) |
| `PORT` | พอร์ต, ผลตอบแทน, ความเสี่ยง, งานวิจัย | `5` `p` | [portfolio](../guide/portfolio.md) |
| `TAIL` | ระดับความเสี่ยงของตลาด | `6` `t` | [tail](../guide/tail.md) |
| `CAL` | ปฏิทินทุกอย่างที่มีวันที่ | `7` | [calendar](../guide/calendar.md) |
| `HMAP` · `heatmap(ตลาด, ช่วง)` | แผนที่ตลาดตาม sector | `h` | [market](../guide/market.md#hmap-the-whole-market-on-one-page) |

`OPT` กับ `HM` ไม่ใช่คำสั่ง เพราะเป็นชื่อย่อหุ้นจริง (Opthea, H&M)

### heatmap

```
HMAP                  → เปิดตลาดล่าสุดที่ดู
heatmap(TH)           → หุ้นไทย
heatmap(US, 52w)      → หุ้นสหรัฐ สีตามผลตอบแทน 52 สัปดาห์
```

ช่วงที่ใช้ได้: `1d` · `52w` (หรือ `1y`) · `50d` · `200d`

---

## Settings Commands

| Command | ผล |
|---------|----|
| `SETTINGS` | เปิดหน้าต่างตั้งค่า (เฟืองที่หัวจอ) |
| `STATUS` | แหล่งราคาและการ sync: สถานะ สลับแหล่ง sync ทันที ดูข้อขัดแย้ง |
| `ALERT ON` · `ALERT OFF` | แสดง / ซ่อนแถบราคาวิ่งด้านล่าง |
| `ALERT CLEAR` | ล้างรายการแจ้งเตือน regime |
| `YTD ON` · `YTD OFF` | คอลัมน์ %เปลี่ยนแปลง: ตั้งแต่ต้นปี / รายวัน |
| `AREA` · `CANDLE` | กราฟเป็นเส้นพื้นที่ / แท่งเทียน |

### เปลี่ยนหน่วยของกราฟ

`<สกุล>_scaling` แสดงกราฟของ MKT เป็นหน่วยอื่น ด้วยราคาย้อนหลังของสกุลนั้น

```
thb_scaling     → กราฟเป็นเงินบาท
btc_scaling     → กราฟเป็น BTC
```

กด `×` ข้างหน่วยบนกราฟเพื่อกลับสกุลเดิม

---

## Info Commands

| Command | ผล |
|---------|----|
| `HELP` | รายการคำสั่งทั้งหมด |
| `PING` | backend ตอบหรือไม่ และใช้กี่ ms |
| `REGIME` | ป้าย regime จาก correlation ของ sector สหรัฐ 3 เดือน ([วิธีคิด](../regime-detection/README.md)) |

```
PING    → PING  backend
          OK  42ms
```

---

## Symbol Lookup

พิมพ์ชื่อย่อหรือชื่อบริษัทที่ไม่ตรงคำสั่งใด แล้วเลือกจากรายการ → เปิด[หน้าวิเคราะห์บริษัท](../guide/equity.md)

```
AAPL       → Apple
tesla      → ค้นด้วยชื่อบริษัท
^SET.BK    → ดัชนี SET
BTC-USD    → Bitcoin
```

`Ctrl+P` ปักหมุดรายการที่เลือกเข้า watchlist

---

## บันทึกเงินจากช่องค้นหา

บรรทัดที่ขึ้นต้นด้วยคำว่าฝาก ถอน แลก หรือโอน เปิดฟอร์มบันทึกเงินที่กรอกไว้แล้ว (ฟอร์มเดียวกับปุ่ม `m`)

```
ฝาก 50000 <ชื่อบัญชี>
ถอน 20000 <ชื่อบัญชี> เมื่อวาน
แลก 2000 usd <ชื่อบัญชี> 67800
```

สิ่งที่บรรทัดไม่ได้บอกจะเว้นว่างไว้ ไม่เดาให้
